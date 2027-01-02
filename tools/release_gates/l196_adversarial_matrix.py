#!/usr/bin/env python3
# 【模块职责】实现 L196 线协议 10 类对抗样本 100% 拒收矩阵、重放窗口与服务端接线只读审计。
# 【上游入口与下游输出】复用 S-box 引擎与黄金帧权威实现，供 L196 门禁入口汇总对抗拒收率。
# 【线程模型与不变量】每类对抗用例独立构造状态机，拒收路径 fail-closed 且不污染流计数器与缓冲。
# 【安全修改指南（供人类与轻量 AI 阅读）】严禁放宽任何对抗类异常码断言或绕过 0xAA55 拒绝。
"""L196 10-class wire-protocol adversarial rejection matrix and ReplayWindow."""

from __future__ import annotations

import lzma
import struct
import sys
from pathlib import Path
from typing import Any, Callable

_GATE_DIR = Path(__file__).resolve().parent
if str(_GATE_DIR) not in sys.path:
    sys.path.insert(0, str(_GATE_DIR))

import l196_golden_frames as gf  # noqa: E402
import l196_sbox_engine as sbox  # noqa: E402

HEADER_LEN = 6
MAX_FRAME_U16 = 65535
OP_HEARTBEAT = 567
OP_NATIVE_UPLINK = 0x2001
REGISTERED_OPCODES = frozenset({gf.OP_WHO_ARE_YOU, gf.OP_SCENE_PLAYER, OP_NATIVE_UPLINK, 0x3001})
STRUCTURED_MAGIC_OFFSETS = (8, 10, 12)
FNV_OFFSET_BASIS = 0xCBF29CE484222325
FNV_PRIME = 0x100000001B3
REPLAY_CAPACITY = 64
REPLAY_MIN_TRACKED = 4


class ProtocolGateError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class ReplayDetectedError(ProtocolGateError):
    pass


class FrameValidationError(ProtocolGateError):
    pass


class IntegrityRejectError(ProtocolGateError):
    pass


class ContainerSmugglingError(ProtocolGateError):
    pass


class StringDecodeError(ProtocolGateError):
    pass


class TrailingBytesError(ProtocolGateError):
    pass


class LzmaGuardError(ProtocolGateError):
    pass


def build_crc16_table() -> tuple[int, ...]:
    """Build CRC-16/IBM-3740 lookup table (poly 0x8005)."""
    table: list[int] = []
    for idx in range(256):
        val = idx << 8
        for _ in range(8):
            val = ((val << 1) ^ (0x8005 if (val & 0x8000) else 0)) & 0xFFFF
        table.append(val)
    return tuple(table)


SBOX_ENCODE, SBOX_DECODE = sbox.generate_sbox_tables()
CRC16_TABLE = build_crc16_table()


class ReplayWindow:
    """64-slot FNV-1a 64-bit replay detection window mirroring ReplayWindow.java."""

    def __init__(
        self, capacity: int = REPLAY_CAPACITY, min_tracked: int = REPLAY_MIN_TRACKED
    ) -> None:
        self.capacity = capacity
        self.min_tracked = min_tracked
        self.hashes = [0] * capacity
        self.meta = [0] * capacity
        self.cursor = 0
        self.count = 0
        self.rejected_count = 0

    @staticmethod
    def fingerprint(data: bytes | bytearray, offset: int, length: int) -> int:
        digest = FNV_OFFSET_BASIS
        for byte in data[offset : offset + length]:
            digest = ((digest ^ byte) * FNV_PRIME) & 0xFFFFFFFFFFFFFFFF
        return digest

    def check_and_record(
        self, start_row: int, data: bytes | bytearray, offset: int, length: int
    ) -> bool:
        if length < self.min_tracked:
            return True
        meta_key = (length << 8) | (start_row & 0xFF)
        digest = self.fingerprint(data, offset, length)
        for idx in range(self.count):
            if self.meta[idx] == meta_key and self.hashes[idx] == digest:
                self.rejected_count += 1
                return False
        self.hashes[self.cursor] = digest
        self.meta[self.cursor] = meta_key
        self.cursor = (self.cursor + 1) % self.capacity
        self.count = min(self.count + 1, self.capacity)
        return True


class CheckedSboxCryptor:
    """SboxStream wrapper with fail-closed ReplayWindow check before decryption."""

    def __init__(
        self, seed: int, decode: bool, replay_window: ReplayWindow | None = None
    ) -> None:
        table = SBOX_DECODE if decode else SBOX_ENCODE
        self.stream = sbox.SboxStream(table, seed)
        self.replay_window = replay_window

    @property
    def counter(self) -> int:
        return self.stream.counter

    @property
    def frame_count(self) -> int:
        return self.stream.frame_count

    def crypt(self, data: bytes) -> bytes:
        buf = bytearray(data)
        self.stream.transform_slice(buf, 0, len(buf))
        return bytes(buf)

    def decode_frame_checked_in_place(self, frame: bytearray, offset: int, length: int) -> None:
        if self.replay_window is None:
            self.replay_window = ReplayWindow()
        start_row = sbox.row_of(self.stream.counter)
        if not self.replay_window.check_and_record(start_row, frame, offset, length):
            raise ReplayDetectedError("REPLAY_DETECTED", f"row={start_row},len={length}")
        self.stream.transform_slice(frame, offset, length)


def validate_frame_header(
    frame: bytes, declared_override: int | None = None
) -> tuple[int, int, int]:
    """Validate 6-byte wire header length bounds, known stream hash, and completeness."""
    available = len(frame)
    if available < HEADER_LEN:
        raise FrameValidationError("NEED_MORE", f"available={available}")
    total_len, stream_hash, opcode = struct.unpack_from("<HHH", frame, 0)
    if declared_override is not None:
        total_len = declared_override
    if total_len < HEADER_LEN:
        raise FrameValidationError("LEN_TOO_SMALL", f"total_len={total_len}")
    if total_len > MAX_FRAME_U16:
        raise FrameValidationError("LEN_TOO_LARGE", f"total_len={total_len}")
    if stream_hash not in gf.KNOWN_STREAM_HASHES:
        raise FrameValidationError("UNKNOWN_STREAM", f"stream_hash=0x{stream_hash:04X}")
    if available < total_len:
        raise FrameValidationError("INCOMPLETE", f"available={available},declared={total_len}")
    return total_len, stream_hash, opcode


def compute_native_crc16(opcode: int, body_without_crc: bytes) -> int:
    """Compute CRC-16 checksum over native uplink header and payload."""
    header = struct.pack(
        "<HHH", HEADER_LEN + len(body_without_crc) + 2, gf.STREAM_NETSTREAM, opcode
    )
    crc = 0
    for byte in header + body_without_crc:
        crc = ((crc << 8) & 0xFFFF) ^ CRC16_TABLE[(crc >> 8) ^ byte]
    return crc


def evaluate_decrypted_frame(stream_hash: int, opcode: int, crypt_enabled: bool) -> str:
    """Validate decrypted stream hash and registered opcode."""
    if stream_hash not in gf.KNOWN_STREAM_HASHES:
        raise IntegrityRejectError("UNKNOWN_STREAM_HASH", f"0x{stream_hash:04X}")
    if stream_hash == gf.STREAM_COMPRESSED and opcode == OP_HEARTBEAT:
        return "HEARTBEAT_OK"
    if stream_hash == gf.STREAM_ADDITIONAL:
        return "ADDITIONAL_HEADER_OK"
    if opcode in REGISTERED_OPCODES:
        return "OK"
    code = "UNKNOWN_OPCODE_ENCRYPTED" if crypt_enabled else "UNKNOWN_OPCODE_PLAINTEXT"
    raise IntegrityRejectError(code, f"REJECT_CLOSE opcode=0x{opcode:04X}")


def evaluate_native_envelope(opcode: int, body: bytes) -> str:
    """Validate native uplink CRC-16 trailer and reject legacy 0xAA55 bypass."""
    if len(body) < 3:
        raise IntegrityRejectError("INVALID_NATIVE_LENGTH", f"len={len(body)}")
    expected = compute_native_crc16(opcode, body[:-2])
    if expected == ((body[-2] << 8) | body[-1]):
        return "NATIVE_ENVELOPE_OK"
    if body[-2:] == b"\xAA\x55":
        raise IntegrityRejectError("LEGACY_BYPASS_REJECTED", "0xAA55 trailer forbidden")
    raise IntegrityRejectError("INVALID_NATIVE_CHECKSUM", f"exp=0x{expected:04X}")


def safe_unwrap_container(frame: bytes, allowed_inner: frozenset[int]) -> tuple[int, bytes]:
    """Unwrap 0x73DE outer container only at structured offsets with exact inner length."""
    total_len, stream_hash, opcode = validate_frame_header(frame)
    invalid_outer = (
        len(frame) < 12
        or total_len != len(frame)
        or stream_hash != gf.STREAM_COMPRESSED
        or opcode == OP_HEARTBEAT
    )
    if invalid_outer:
        raise ContainerSmugglingError("CONTAINER_SMUGGLING_REJECTED", "invalid outer container")
    for offset in STRUCTURED_MAGIC_OFFSETS:
        if offset + 4 > len(frame):
            break
        if frame[offset : offset + 2] != b"\xE0\x55":
            continue
        inner_len = struct.unpack_from("<H", frame, offset - 2)[0]
        if inner_len < HEADER_LEN or inner_len != len(frame) - (offset - 2):
            raise ContainerSmugglingError("INVALID_CONTAINER_LENGTH", f"inner_len={inner_len}")
        inner_opcode = struct.unpack_from("<H", frame, offset + 2)[0]
        if inner_opcode not in REGISTERED_OPCODES or inner_opcode not in allowed_inner:
            raise ContainerSmugglingError(
                "INVALID_CONTAINER_INNER_OPCODE", f"0x{inner_opcode:04X}"
            )
        return inner_opcode, frame[offset + 4 :]
    raise ContainerSmugglingError("CONTAINER_SMUGGLING_REJECTED", "no valid structured 0x55E0")


def decode_wide_string_strict(buf: bytes, offset: int = 0) -> tuple[str, int]:
    """Decode length-prefixed UTF-16LE string requiring trailing NUL and forbidding embedded NUL."""
    if offset + 4 > len(buf):
        raise StringDecodeError("WIDE_STRING_TRUNCATED", "header out of bounds")
    code_units = struct.unpack_from("<H", buf, offset)[0]
    if code_units < 1:
        raise StringDecodeError("WIDE_STRING_ZERO_COUNT", "code_units must be >= 1")
    end = offset + 2 + code_units * 2
    if end > len(buf):
        raise StringDecodeError("WIDE_STRING_OUT_OF_BOUNDS", f"end={end},len={len(buf)}")
    if buf[end - 2 : end] != b"\x00\x00":
        raise StringDecodeError("WIDE_STRING_MISSING_NUL", "missing UTF-16LE NUL")
    raw = buf[offset + 2 : end - 2]
    for pos in range(0, len(raw), 2):
        if raw[pos : pos + 2] == b"\x00\x00":
            raise StringDecodeError("WIDE_STRING_EMBEDDED_NUL", f"at unit {pos // 2}")
    return raw.decode("utf-16-le"), end


def decode_narrow_string_strict(buf: bytes, offset: int = 0) -> tuple[str, int]:
    """Decode NUL-terminated UTF-8 string strictly rejecting missing NUL or invalid UTF-8."""
    nul_pos = buf.find(b"\x00", offset)
    if nul_pos < 0:
        raise StringDecodeError("NARROW_STRING_MISSING_NUL", "missing 0x00 terminator")
    try:
        return buf[offset:nul_pos].decode("utf-8"), nul_pos + 1
    except UnicodeDecodeError as exc:
        raise StringDecodeError("NARROW_STRING_INVALID_UTF8", str(exc)) from exc


def encode_lzma_props(lc: int, lp: int, pb: int, dict_size: int) -> bytes:
    """Pack raw 5-byte LZMA properties without dict_size cap (for adversarial probes)."""
    return struct.pack("<BI", (pb * 5 + lp) * 9 + lc, dict_size)


def decode_raw_lzma_guarded(
    payload: bytes, props: bytes, max_out: int = gf.LZMA_MAX_DECOMPRESS_BYTES
) -> bytes:
    """Decode Raw-LZMA payload with typed LzmaGuardError codes for dict, ratio, and trailing."""
    if len(props) != 5 or not payload:
        raise LzmaGuardError("LZMA_INVALID_PROPS", "empty payload or bad props len")
    prop_byte, dict_size = struct.unpack("<BI", props)
    if dict_size < 4096 or dict_size > gf.LZMA_MAX_DICTIONARY_BYTES:
        raise LzmaGuardError("LZMA_DICT_TOO_LARGE", f"dict_size={dict_size}")
    lc = prop_byte % 9
    rem = prop_byte // 9
    flt = [{"id": lzma.FILTER_LZMA1, "lc": lc, "lp": rem % 5, "pb": rem // 5, "dict_size": dict_size}]
    decomp = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=flt)
    out = decomp.decompress(payload, max_length=max_out + 1)
    if len(out) > max_out:
        raise LzmaGuardError("LZMA_OUTPUT_TOO_LARGE", f"out={len(out)}")
    if len(out) > gf.LZMA_MIN_RATIO_CHECK_BYTES and len(out) > len(payload) * gf.LZMA_MAX_EXPANSION_RATIO:
        raise LzmaGuardError("LZMA_EXPANSION_RATIO_EXCEEDED", f"out={len(out)},in={len(payload)}")
    if not decomp.eof or decomp.unused_data:
        raise LzmaGuardError(
            "LZMA_TRAILING_GARBAGE", f"eof={decomp.eof},unused={len(decomp.unused_data)}"
        )
    return out


def _expect_err(
    fn: Callable[[], Any], cls: type[ProtocolGateError], *codes: str
) -> tuple[str, str]:
    try:
        fn()
    except cls as exc:
        if exc.code not in codes:
            raise AssertionError(f"unexpected code {exc.code} not in {codes}") from exc
        return exc.code, type(exc).__name__
    raise AssertionError(f"expected {cls.__name__}{codes} but succeeded")


def _case_result(name: str, expected: str, actual: str, exc_type: str, ok: bool) -> dict[str, Any]:
    return {
        "name": name, "passed": bool(ok), "expected_error_code": expected,
        "actual_error_code": actual, "exception_type": exc_type, "invariants_ok": bool(ok),
    }


def _case_01_replay_185() -> dict[str, Any]:
    first = b"\x11\x22\x33\x44\x55\x66\x77\x88"
    filler = bytes((idx * 37) & 0xFF for idx in range(sbox.WRAPAROUND_PERIOD - len(first)))
    follow = b"\x0A\x0B\x0C\x0D\x0E\x0F\x10\x11"
    enc = CheckedSboxCryptor(sbox.DEFAULT_KEY_INIT, False)
    c1, c2, c3 = enc.crypt(first), enc.crypt(filler), enc.crypt(follow)
    dec = CheckedSboxCryptor(sbox.DEFAULT_KEY_INIT, True, ReplayWindow())
    b1, b2, b3, rbuf = bytearray(c1), bytearray(c2), bytearray(c3), bytearray(c1)
    dec.decode_frame_checked_in_place(b1, 0, len(b1))
    dec.decode_frame_checked_in_place(b2, 0, len(b2))
    c_before, f_before = dec.counter, dec.frame_count
    code, exc = _expect_err(
        lambda: dec.decode_frame_checked_in_place(rbuf, 0, len(rbuf)),
        ReplayDetectedError, "REPLAY_DETECTED",
    )
    c_after_reject, f_after_reject = dec.counter, dec.frame_count
    dec.decode_frame_checked_in_place(b3, 0, len(b3))
    ok = (
        c_before == ((sbox.DEFAULT_KEY_INIT + sbox.WRAPAROUND_PERIOD) & sbox.U32_MASK)
        and c_after_reject == c_before and f_after_reject == f_before and bytes(rbuf) == c1
        and dec.replay_window is not None and dec.replay_window.rejected_count == 1
        and bytes(b3) == follow and dec.frame_count == f_before + 1
    )
    return _case_result("01_replay_185_delta", "REPLAY_DETECTED", code, exc, ok)


def _case_02_out_of_order() -> dict[str, Any]:
    f1 = gf.build_who_are_you_frame(1)
    snap_body = gf.encode_schema(gf.schema_scene_player, gf.sample_scene_player_payload())
    f2 = gf.assemble_frame(gf.STREAM_NETSTREAM, gf.OP_SCENE_PLAYER, snap_body)
    enc = CheckedSboxCryptor(sbox.DEFAULT_KEY_INIT, False)
    enc.crypt(f1[4:])
    swapped = bytearray(f2[:4] + enc.crypt(f2[4:]))
    CheckedSboxCryptor(sbox.DEFAULT_KEY_INIT, True, ReplayWindow()).decode_frame_checked_in_place(
        swapped, 4, len(swapped) - 4
    )
    op = struct.unpack_from("<H", swapped, 4)[0]
    code, exc = _expect_err(
        lambda: evaluate_decrypted_frame(gf.STREAM_NETSTREAM, op, True),
        IntegrityRejectError, "UNKNOWN_OPCODE_ENCRYPTED",
    )
    return _case_result("02_out_of_order_frames", "UNKNOWN_OPCODE_ENCRYPTED", code, exc, True)


def _case_03_truncated() -> dict[str, Any]:
    c1, exc = _expect_err(
        lambda: validate_frame_header(b"\x1e\x00\xe0\x55"), FrameValidationError, "NEED_MORE"
    )
    frame = gf.build_who_are_you_frame(1)
    c2, _ = _expect_err(lambda: validate_frame_header(frame[:-3]), FrameValidationError, "INCOMPLETE")
    return _case_result("03_truncated_frame", "NEED_MORE+INCOMPLETE", f"{c1}+{c2}", exc, True)


def _case_04_one_bit_flip() -> dict[str, Any]:
    crc = compute_native_crc16(OP_NATIVE_UPLINK, b"NATIVE_PAYLOAD_OK")
    body = b"NATIVE_PAYLOAD_OK" + struct.pack(">H", crc)
    frame = gf.assemble_frame(gf.STREAM_NETSTREAM, OP_NATIVE_UPLINK, body)
    cipher = frame[:4] + CheckedSboxCryptor(sbox.DEFAULT_KEY_INIT, False).crypt(frame[4:])
    f_op, f_body = bytearray(cipher), bytearray(cipher)
    f_op[4] ^= 0x01
    f_body[8] ^= 0x01
    CheckedSboxCryptor(sbox.DEFAULT_KEY_INIT, True).decode_frame_checked_in_place(f_op, 4, len(f_op) - 4)
    CheckedSboxCryptor(sbox.DEFAULT_KEY_INIT, True).decode_frame_checked_in_place(f_body, 4, len(f_body) - 4)
    op_bad = struct.unpack_from("<H", f_op, 4)[0]
    c1, exc = _expect_err(
        lambda: evaluate_decrypted_frame(gf.STREAM_NETSTREAM, op_bad, True),
        IntegrityRejectError, "UNKNOWN_OPCODE_ENCRYPTED",
    )
    c2, _ = _expect_err(
        lambda: evaluate_native_envelope(OP_NATIVE_UPLINK, bytes(f_body[6:])),
        IntegrityRejectError, "INVALID_NATIVE_CHECKSUM",
    )
    exp_code = "UNKNOWN_OPCODE_ENCRYPTED+INVALID_NATIVE_CHECKSUM"
    return _case_result("04_ciphertext_1bit_flip", exp_code, f"{c1}+{c2}", exc, True)


def _case_05_invalid_length() -> dict[str, Any]:
    for bad_len in (0, 4, 5):
        raw = struct.pack("<HHH", bad_len, gf.STREAM_NETSTREAM, gf.OP_WHO_ARE_YOU)
        _expect_err(lambda r=raw: validate_frame_header(r), FrameValidationError, "LEN_TOO_SMALL")
    raw_ok = gf.assemble_frame(gf.STREAM_NETSTREAM, gf.OP_WHO_ARE_YOU, b"")
    c2, exc = _expect_err(
        lambda: validate_frame_header(raw_ok, 65536), FrameValidationError, "LEN_TOO_LARGE"
    )
    return _case_result(
        "05_invalid_length_declaration", "LEN_TOO_SMALL+LEN_TOO_LARGE", f"LEN_TOO_SMALL+{c2}", exc, True
    )


def _case_06_unknown_stream_hash() -> dict[str, Any]:
    raw = struct.pack("<HHH", 6, 0x1234, gf.OP_WHO_ARE_YOU)
    code, exc = _expect_err(lambda: validate_frame_header(raw), FrameValidationError, "UNKNOWN_STREAM")
    return _case_result("06_unknown_stream_hash", "UNKNOWN_STREAM", code, exc, True)


def _case_07_invalid_strings() -> dict[str, Any]:
    wide_cases = (
        (b"\x00\x00\x00\x00", "WIDE_STRING_ZERO_COUNT"),
        (struct.pack("<H", 2) + b"A\x00B\x00", "WIDE_STRING_MISSING_NUL"),
        (struct.pack("<H", 3) + b"A\x00\x00\x00\x00\x00", "WIDE_STRING_EMBEDDED_NUL"),
    )
    exc_name = "StringDecodeError"
    for data, expected in wide_cases:
        _, exc_name = _expect_err(lambda d=data: decode_wide_string_strict(d), StringDecodeError, expected)
    narrow_cases = (
        (b"NO_NUL", "NARROW_STRING_MISSING_NUL"),
        (b"\xff\xfe\x00", "NARROW_STRING_INVALID_UTF8"),
    )
    for data, expected in narrow_cases:
        _expect_err(lambda d=data: decode_narrow_string_strict(d), StringDecodeError, expected)
    tag = "WIDE_AND_NARROW_STRING_REJECTED"
    return _case_result("07_invalid_string_termination", tag, tag, exc_name, True)


def _parse_trailing_guarded(fn: Callable[[bytes], Any], payload: bytes) -> None:
    try:
        fn(payload)
    except gf.ProtocolParityError as exc:
        raise TrailingBytesError("TRAILING_BYTES_DETECTED", str(exc)) from exc


def _case_08_trailing_bytes() -> dict[str, Any]:
    who_bad = gf.build_who_are_you_frame(1) + b"\x99"
    snap_bad = gf.encode_schema(gf.schema_scene_player, gf.sample_scene_player_payload()) + b"\xAA"
    c1, exc = _expect_err(
        lambda: _parse_trailing_guarded(gf.parse_who_are_you_frame, who_bad),
        TrailingBytesError, "TRAILING_BYTES_DETECTED",
    )
    c2, _ = _expect_err(
        lambda: _parse_trailing_guarded(lambda b: gf.decode_schema(gf.schema_scene_player, b), snap_bad),
        TrailingBytesError, "TRAILING_BYTES_DETECTED",
    )
    return _case_result("08_trailing_bytes", "TRAILING_BYTES_DETECTED", c1, exc, c1 == c2)


def _case_09_container_smuggling() -> dict[str, Any]:
    inner = gf.assemble_frame(gf.STREAM_NETSTREAM, gf.OP_WHO_ARE_YOU, b"\x01\x02")
    smug = gf.assemble_frame(gf.STREAM_COMPRESSED, 0x3001, b"\x00" * 6 + inner)
    bad_inner = struct.pack("<HHH", 99, gf.STREAM_NETSTREAM, gf.OP_WHO_ARE_YOU) + b"\x01\x02"
    bad = gf.assemble_frame(gf.STREAM_COMPRESSED, 0x3001, bad_inner)
    c1, exc = _expect_err(
        lambda: safe_unwrap_container(smug, REGISTERED_OPCODES),
        ContainerSmugglingError, "CONTAINER_SMUGGLING_REJECTED",
    )
    c2, _ = _expect_err(
        lambda: safe_unwrap_container(bad, REGISTERED_OPCODES),
        ContainerSmugglingError, "INVALID_CONTAINER_LENGTH",
    )
    c3, _ = _expect_err(
        lambda: evaluate_native_envelope(OP_NATIVE_UPLINK, b"DATA\xAA\x55"),
        IntegrityRejectError, "LEGACY_BYPASS_REJECTED",
    )
    exp_code = "CONTAINER_SMUGGLING+LEGACY_BYPASS_REJECTED"
    return _case_result("09_container_0x73de_smuggling", exp_code, f"{c1}+{c2}+{c3}", exc, True)


def _case_10_raw_lzma_bomb() -> dict[str, Any]:
    big_dict = encode_lzma_props(3, 0, 2, gf.LZMA_MAX_DICTIONARY_BYTES + 4096)
    c1, exc = _expect_err(
        lambda: decode_raw_lzma_guarded(b"\x00" * 16, big_dict), LzmaGuardError, "LZMA_DICT_TOO_LARGE"
    )
    props = encode_lzma_props(3, 0, 2, 65536)
    flt = [{"id": lzma.FILTER_LZMA1, "lc": 3, "lp": 0, "pb": 2, "dict_size": 65536}]
    bomb = lzma.compress(b"\x00" * 32768, format=lzma.FORMAT_RAW, filters=flt)
    norm = lzma.compress(b"KRITIKA_LZMA_OK" * 4, format=lzma.FORMAT_RAW, filters=flt)
    c2, _ = _expect_err(
        lambda: decode_raw_lzma_guarded(bomb, props), LzmaGuardError, "LZMA_EXPANSION_RATIO_EXCEEDED"
    )
    c3, _ = _expect_err(
        lambda: decode_raw_lzma_guarded(norm + b"\xFF", props), LzmaGuardError, "LZMA_TRAILING_GARBAGE"
    )
    return _case_result(
        "10_raw_lzma_bomb_and_trailing", "LZMA_DICT+RATIO+TRAILING_REJECTED",
        f"{c1}+{c2}+{c3}", exc, True,
    )


ADVERSARIAL_CASES: tuple[Callable[[], dict[str, Any]], ...] = (
    _case_01_replay_185,
    _case_02_out_of_order,
    _case_03_truncated,
    _case_04_one_bit_flip,
    _case_05_invalid_length,
    _case_06_unknown_stream_hash,
    _case_07_invalid_strings,
    _case_08_trailing_bytes,
    _case_09_container_smuggling,
    _case_10_raw_lzma_bomb,
)


def audit_server_replay_wiring(server_repo: Path) -> dict[str, Any]:
    """Read-only audit of ReplayWindow constants and ConnectionHandler decrypt call site."""
    handler = server_repo / "server-source/src/main/java/org/jfzr/net/ConnectionHandler.java"
    replay = server_repo / "server-source/src/main/java/org/jfzr/crypto/ReplayWindow.java"
    if not handler.is_file() or not replay.is_file():
        return {"passed": False, "error": f"missing server sources under {server_repo}"}
    snippet = "\n".join(handler.read_text(encoding="utf-8").splitlines()[328:331]).strip()
    replay_src = replay.read_text(encoding="utf-8")
    ok = (
        "DEFAULT_CAPACITY = 64" in replay_src
        and "0xcbf29ce484222325L" in replay_src
        and "0x100000001b3L" in replay_src
    )
    return {
        "passed": ok,
        "connection_handler_l329_l331": snippet,
        "uses_decode_frame_checked_in_place": "decodeFrameCheckedInPlace" in snippet,
        "uses_raw_decode_in_place": "decodeInPlace" in snippet,
        "replay_window_constants_match": ok,
    }


def run_adversarial_pillar(
    cases: tuple[Callable[[], dict[str, Any]], ...] | None = None,
) -> dict[str, Any]:
    """Execute all 10 adversarial rejection classes and compute rejection metrics."""
    active_cases = ADVERSARIAL_CASES if cases is None else cases
    matrix = [case_fn() for case_fn in active_cases]
    passed_adv = sum(1 for item in matrix if item["passed"])
    total_adv = len(matrix)
    rate = (passed_adv / total_adv) if total_adv else 0.0
    return {
        "passed": total_adv > 0 and passed_adv == total_adv,
        "adversarial_classes_passed": passed_adv,
        "adversarial_classes_total": total_adv,
        "adversarial_rejection_rate": rate,
        "cases": matrix,
    }
