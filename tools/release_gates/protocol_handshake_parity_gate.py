# 【模块职责】实现 L196 线协议 10 类对抗样本 100% 拒收门禁与总计分板 JSON 放行裁决。
# 【上游入口与下游输出】支持离线与双仓模式命令行调用，校验 S-box、黄金帧与 10 类对抗矩阵并写 JSON 报告。
# 【线程模型与不变量】所有参考状态机按单用例隔离构造，拒绝路径 fail-closed 且不污染流计数器与输入缓冲。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改协议规则后运行 test_l196_protocol_handshake_parity_gate.py 与可读性门禁。

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import lzma
from pathlib import Path
import struct
import subprocess
import sys

GATE_ID, DEFAULT_CLIENT_BASELINE = "L196_protocol_handshake_parity_gate", "170e164"
DEFAULT_SEED, REPLAY_DELTA, HEADER_LEN, MAX_FRAME_U16 = 0xF8F2F2F8, 185, 6, 65535
HASH_NETSTREAM, HASH_COMPRESSED, HASH_ADDITIONAL = 0x55E0, 0x73DE, 0xFCAA
KNOWN_STREAM_HASHES = frozenset({HASH_NETSTREAM, HASH_COMPRESSED, HASH_ADDITIONAL})
OP_HEARTBEAT, OP_WHO_ARE_YOU, OP_SCENE_SNAPSHOT, OP_NATIVE_UPLINK = 567, 0x945D, 0x1DD9, 0x2001
REGISTERED_OPCODES = frozenset({OP_WHO_ARE_YOU, OP_SCENE_SNAPSHOT, OP_NATIVE_UPLINK, 0x3001})
STRUCTURED_MAGIC_OFFSETS = (8, 10, 12)
FNV_OFFSET_BASIS, FNV_PRIME = 0xCBF29CE484222325, 0x100000001B3
REPLAY_CAPACITY, REPLAY_MIN_TRACKED = 64, 4
LZMA_MAX_DICT, LZMA_MAX_OUT, LZMA_MAX_RATIO, LZMA_MIN_RATIO_BYTES = 4194304, 4194304, 64, 4096
WHO_ARE_YOU_GST1_HEX = "01000000f8f2f2f8f8f2f2f8f2f8d97698983fbf36444600"
WHO_ARE_YOU_GST2_HEX = "02000000f8f2f2f8f8f2f2f8f2f8d97698983fbf36444600"


class ProtocolGateError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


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


def generate_sbox_tables() -> tuple[bytes, bytes]:
    enc, dec = bytearray(65536), bytearray(65536)
    for idx in range(256):
        row = ((idx * 73) & 0xFF) ^ 21
        cur = ((row * 73) & 0xFF) ^ 21
        base = row * 256
        for col in range(256):
            val = ((((col * 73) & 0xFF) ^ 21) + cur ^ 20) & 0xFF
            enc[base + col], dec[base + val] = val, col
    return bytes(enc), bytes(dec)


def build_crc16_table() -> tuple[int, ...]:
    table = []
    for idx in range(256):
        val = idx << 8
        for _ in range(8):
            val = ((val << 1) ^ (0x8005 if (val & 0x8000) else 0)) & 0xFFFF
        table.append(val)
    return tuple(table)


SBOX_ENCODE, SBOX_DECODE = generate_sbox_tables()
CRC16_TABLE = build_crc16_table()


def row_of(counter: int) -> int:
    k = counter & 0xFFFFFFFF
    b1, b2, b3 = (k >> 8) & 0xFF, (k >> 16) & 0xFF, (k >> 24) & 0xFF
    return (k + 4 + ((73 * b1) ^ 21) + ((73 * b2) ^ 21) + ((73 * b3) ^ 21)) & 0xFF


class ReplayWindow:
    def __init__(self, capacity: int = REPLAY_CAPACITY, min_tracked: int = REPLAY_MIN_TRACKED) -> None:
        self.capacity, self.min_tracked = capacity, min_tracked
        self.hashes, self.meta = [0] * capacity, [0] * capacity
        self.cursor = self.count = self.rejected_count = 0

    @staticmethod
    def fingerprint(data: bytes | bytearray, offset: int, length: int) -> int:
        digest = FNV_OFFSET_BASIS
        for byte in data[offset : offset + length]:
            digest = ((digest ^ byte) * FNV_PRIME) & 0xFFFFFFFFFFFFFFFF
        return digest

    def check_and_record(self, start_row: int, data: bytes | bytearray, offset: int, length: int) -> bool:
        if length < self.min_tracked:
            return True
        meta_key = (length << 8) | (start_row & 0xFF)
        digest = self.fingerprint(data, offset, length)
        for idx in range(self.count):
            if self.meta[idx] == meta_key and self.hashes[idx] == digest:
                self.rejected_count += 1
                return False
        self.hashes[self.cursor], self.meta[self.cursor] = digest, meta_key
        self.cursor = (self.cursor + 1) % self.capacity
        self.count = min(self.count + 1, self.capacity)
        return True


class SboxCryptor:
    def __init__(self, seed: int, decode: bool, replay_window: ReplayWindow | None = None) -> None:
        self.table = SBOX_DECODE if decode else SBOX_ENCODE
        self.counter, self.frame_count, self.replay_window = seed & 0xFFFFFFFF, 0, replay_window

    def _transform_in_place(self, buf: bytearray, offset: int, length: int) -> None:
        k, table = self.counter, self.table
        for pos in range(offset, offset + length):
            buf[pos] = table[(row_of(k) << 8) | buf[pos]]
            k = (k + 1) & 0xFFFFFFFF
        self.counter, self.frame_count = k, self.frame_count + 1

    def crypt(self, data: bytes) -> bytes:
        buf = bytearray(data)
        self._transform_in_place(buf, 0, len(buf))
        return bytes(buf)

    def decode_frame_checked_in_place(self, frame: bytearray, offset: int, length: int) -> None:
        if self.replay_window is None:
            self.replay_window = ReplayWindow()
        start_row = row_of(self.counter)
        if not self.replay_window.check_and_record(start_row, frame, offset, length):
            raise ReplayDetectedError("REPLAY_DETECTED", f"row={start_row},len={length}")
        self._transform_in_place(frame, offset, length)


def validate_frame_header(frame: bytes, declared_override: int | None = None) -> tuple[int, int, int]:
    available = len(frame)
    if available < HEADER_LEN:
        raise FrameValidationError("NEED_MORE", f"available={available}")
    total_len, stream_hash, opcode = struct.unpack_from("<HHH", frame, 0)
    total_len = total_len if declared_override is None else declared_override
    if total_len < HEADER_LEN:
        raise FrameValidationError("LEN_TOO_SMALL", f"total_len={total_len}")
    if total_len > MAX_FRAME_U16:
        raise FrameValidationError("LEN_TOO_LARGE", f"total_len={total_len}")
    if stream_hash not in KNOWN_STREAM_HASHES:
        raise FrameValidationError("UNKNOWN_STREAM", f"stream_hash=0x{stream_hash:04X}")
    if available < total_len:
        raise FrameValidationError("INCOMPLETE", f"available={available},declared={total_len}")
    return total_len, stream_hash, opcode


def assemble_frame(stream_hash: int, opcode: int, body: bytes) -> bytes:
    return struct.pack("<HHH", HEADER_LEN + len(body), stream_hash, opcode) + body


def compute_native_crc16(opcode: int, body_without_crc: bytes) -> int:
    header = struct.pack("<HHH", HEADER_LEN + len(body_without_crc) + 2, HASH_NETSTREAM, opcode)
    crc = 0
    for byte in header + body_without_crc:
        crc = ((crc << 8) & 0xFFFF) ^ CRC16_TABLE[(crc >> 8) ^ byte]
    return crc


def evaluate_decrypted_frame(stream_hash: int, opcode: int, crypt_enabled: bool) -> str:
    if stream_hash not in KNOWN_STREAM_HASHES:
        raise IntegrityRejectError("UNKNOWN_STREAM_HASH", f"0x{stream_hash:04X}")
    if stream_hash == HASH_COMPRESSED and opcode == OP_HEARTBEAT:
        return "HEARTBEAT_OK"
    if stream_hash == HASH_ADDITIONAL:
        return "ADDITIONAL_HEADER_OK"
    if opcode in REGISTERED_OPCODES:
        return "OK"
    code = "UNKNOWN_OPCODE_ENCRYPTED" if crypt_enabled else "UNKNOWN_OPCODE_PLAINTEXT"
    raise IntegrityRejectError(code, f"REJECT_CLOSE opcode=0x{opcode:04X}")


def evaluate_native_envelope(opcode: int, body: bytes) -> str:
    if len(body) < 3:
        raise IntegrityRejectError("INVALID_NATIVE_LENGTH", f"len={len(body)}")
    expected = compute_native_crc16(opcode, body[:-2])
    if expected == ((body[-2] << 8) | body[-1]):
        return "NATIVE_ENVELOPE_OK"
    if body[-2:] == b"\xAA\x55":
        raise IntegrityRejectError("LEGACY_BYPASS_REJECTED", "0xAA55 trailer forbidden")
    raise IntegrityRejectError("INVALID_NATIVE_CHECKSUM", f"exp=0x{expected:04X}")


def safe_unwrap_container(frame: bytes, allowed_inner: frozenset[int]) -> tuple[int, bytes]:
    total_len, stream_hash, opcode = validate_frame_header(frame)
    if len(frame) < 12 or total_len != len(frame) or stream_hash != HASH_COMPRESSED or opcode == OP_HEARTBEAT:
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
            raise ContainerSmugglingError("INVALID_CONTAINER_INNER_OPCODE", f"0x{inner_opcode:04X}")
        return inner_opcode, frame[offset + 4 :]
    raise ContainerSmugglingError("CONTAINER_SMUGGLING_REJECTED", "no valid structured 0x55E0")


def decode_wide_string_strict(buf: bytes, offset: int = 0) -> tuple[str, int]:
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
    nul_pos = buf.find(b"\x00", offset)
    if nul_pos < 0:
        raise StringDecodeError("NARROW_STRING_MISSING_NUL", "missing 0x00 terminator")
    try:
        return buf[offset:nul_pos].decode("utf-8"), nul_pos + 1
    except UnicodeDecodeError as exc:
        raise StringDecodeError("NARROW_STRING_INVALID_UTF8", str(exc)) from exc


def build_who_are_you_body(gst: int = 1) -> bytes:
    return struct.pack("<IIIHQH", gst, DEFAULT_SEED, DEFAULT_SEED, 0xF8F2, 4915326323185448665, 70)


def parse_who_are_you_body(body: bytes) -> dict[str, int]:
    if len(body) < 24:
        raise FrameValidationError("INCOMPLETE", f"who_are_you len={len(body)}")
    if len(body) > 24:
        raise TrailingBytesError("TRAILING_BYTES_DETECTED", f"trailing={len(body) - 24}")
    gst, enc_k, dec_k, tag, srv_time, tail = struct.unpack("<IIIHQH", body)
    if tag != 0xF8F2 or tail != 70 or gst not in (1, 2):
        raise IntegrityRejectError("INVALID_WHO_ARE_YOU", f"gst={gst},tag=0x{tag:04X},tail={tail}")
    return {"gst": gst, "enc_key": enc_k, "dec_key": dec_k, "server_time": srv_time, "trailing": 0}


def build_snapshot_1dd9_body(serial: int = 1001, actor_id: str = "Warrior", team: str = "BLUE") -> bytes:
    wide = actor_id.encode("utf-16-le") + b"\x00\x00"
    header = struct.pack("<IH", serial, len(wide) // 2) + wide + team.encode("utf-8") + b"\x00"
    return header + struct.pack("<qqiiI", 5000, 5000, 1200, 1200, 3)


def parse_snapshot_1dd9_body(body: bytes) -> dict[str, object]:
    if len(body) < 8:
        raise FrameValidationError("INCOMPLETE", f"snapshot len={len(body)}")
    serial = struct.unpack_from("<I", body, 0)[0]
    actor_id, pos = decode_wide_string_strict(body, 4)
    team, pos = decode_narrow_string_strict(body, pos)
    if pos + 28 > len(body):
        raise FrameValidationError("INCOMPLETE", "snapshot stats truncated")
    hp, _, mp, _, vip = struct.unpack_from("<qqiiI", body, pos)
    if pos + 28 != len(body):
        raise TrailingBytesError("TRAILING_BYTES_DETECTED", f"trailing={len(body) - pos - 28}")
    return {"serial": serial, "actor_id": actor_id, "team": team, "hp": hp, "mp": mp, "vip": vip, "trailing": 0}


def encode_lzma_props(lc: int, lp: int, pb: int, dict_size: int) -> bytes:
    return struct.pack("<BI", (pb * 5 + lp) * 9 + lc, dict_size)


def decode_raw_lzma_guarded(payload: bytes, props: bytes, max_out: int = LZMA_MAX_OUT) -> bytes:
    if len(props) != 5 or not payload:
        raise LzmaGuardError("LZMA_INVALID_PROPS", "empty payload or bad props len")
    prop_byte, dict_size = struct.unpack("<BI", props)
    if dict_size < 4096 or dict_size > LZMA_MAX_DICT:
        raise LzmaGuardError("LZMA_DICT_TOO_LARGE", f"dict_size={dict_size}")
    lc, rem = prop_byte % 9, prop_byte // 9
    flt = [{"id": lzma.FILTER_LZMA1, "lc": lc, "lp": rem % 5, "pb": rem // 5, "dict_size": dict_size}]
    decomp = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=flt)
    out = decomp.decompress(payload, max_length=max_out + 1)
    if len(out) > max_out:
        raise LzmaGuardError("LZMA_OUTPUT_TOO_LARGE", f"out={len(out)}")
    if len(out) > LZMA_MIN_RATIO_BYTES and len(out) > len(payload) * LZMA_MAX_RATIO:
        raise LzmaGuardError("LZMA_EXPANSION_RATIO_EXCEEDED", f"out={len(out)},in={len(payload)}")
    if not decomp.eof or decomp.unused_data:
        raise LzmaGuardError("LZMA_TRAILING_GARBAGE", f"eof={decomp.eof},unused={len(decomp.unused_data)}")
    return out


def _err(fn, cls: type[ProtocolGateError], *codes: str) -> tuple[str, str]:
    try:
        fn()
    except cls as exc:
        if exc.code not in codes:
            raise AssertionError(f"unexpected code {exc.code} not in {codes}") from exc
        return exc.code, type(exc).__name__
    raise AssertionError(f"expected {cls.__name__}{codes} but succeeded")


def _res(name: str, expected: str, actual: str, exc_type: str, ok: bool) -> dict[str, object]:
    return {
        "name": name, "passed": bool(ok), "expected_error_code": expected,
        "actual_error_code": actual, "exception_type": exc_type, "invariants_ok": bool(ok),
    }


def _case_01_replay_185() -> dict[str, object]:
    first = b"\x11\x22\x33\x44\x55\x66\x77\x88"
    filler = bytes((idx * 37) & 0xFF for idx in range(REPLAY_DELTA - len(first)))
    follow = b"\x0A\x0B\x0C\x0D\x0E\x0F\x10\x11"
    enc = SboxCryptor(DEFAULT_SEED, False)
    c1, c2, c3 = enc.crypt(first), enc.crypt(filler), enc.crypt(follow)
    dec = SboxCryptor(DEFAULT_SEED, True, ReplayWindow())
    b1, b2, b3, rbuf = bytearray(c1), bytearray(c2), bytearray(c3), bytearray(c1)
    dec.decode_frame_checked_in_place(b1, 0, len(b1))
    dec.decode_frame_checked_in_place(b2, 0, len(b2))
    c_before, f_before = dec.counter, dec.frame_count
    code, exc = _err(
        lambda: dec.decode_frame_checked_in_place(rbuf, 0, len(rbuf)), ReplayDetectedError, "REPLAY_DETECTED"
    )
    dec.decode_frame_checked_in_place(b3, 0, len(b3))
    ok = (
        c_before == ((DEFAULT_SEED + REPLAY_DELTA) & 0xFFFFFFFF)
        and bytes(rbuf) == c1 and dec.replay_window.rejected_count == 1
        and bytes(b3) == follow and dec.frame_count == f_before + 1
    )
    return _res("01_replay_185_delta", "REPLAY_DETECTED", code, exc, ok)


def _case_02_out_of_order() -> dict[str, object]:
    f1 = assemble_frame(HASH_NETSTREAM, OP_WHO_ARE_YOU, build_who_are_you_body(1))
    f2 = assemble_frame(HASH_NETSTREAM, OP_SCENE_SNAPSHOT, build_snapshot_1dd9_body())
    enc = SboxCryptor(DEFAULT_SEED, False)
    enc.crypt(f1[4:])
    swapped = bytearray(f2[:4] + enc.crypt(f2[4:]))
    SboxCryptor(DEFAULT_SEED, True, ReplayWindow()).decode_frame_checked_in_place(swapped, 4, len(swapped) - 4)
    op = struct.unpack_from("<H", swapped, 4)[0]
    code, exc = _err(
        lambda: evaluate_decrypted_frame(HASH_NETSTREAM, op, True),
        IntegrityRejectError, "UNKNOWN_OPCODE_ENCRYPTED",
    )
    return _res("02_out_of_order_frames", "UNKNOWN_OPCODE_ENCRYPTED", code, exc, True)


def _case_03_truncated() -> dict[str, object]:
    c1, exc = _err(lambda: validate_frame_header(b"\x1e\x00\xe0\x55"), FrameValidationError, "NEED_MORE")
    frame = assemble_frame(HASH_NETSTREAM, OP_WHO_ARE_YOU, build_who_are_you_body(1))
    c2, _ = _err(lambda: validate_frame_header(frame[:-3]), FrameValidationError, "INCOMPLETE")
    return _res("03_truncated_frame", "NEED_MORE+INCOMPLETE", f"{c1}+{c2}", exc, True)


def _case_04_one_bit_flip() -> dict[str, object]:
    body = b"NATIVE_PAYLOAD_OK" + struct.pack(">H", compute_native_crc16(OP_NATIVE_UPLINK, b"NATIVE_PAYLOAD_OK"))
    frame = assemble_frame(HASH_NETSTREAM, OP_NATIVE_UPLINK, body)
    cipher = frame[:4] + SboxCryptor(DEFAULT_SEED, False).crypt(frame[4:])
    f_op, f_body = bytearray(cipher), bytearray(cipher)
    f_op[4] ^= 0x01
    f_body[8] ^= 0x01
    SboxCryptor(DEFAULT_SEED, True).decode_frame_checked_in_place(f_op, 4, len(f_op) - 4)
    SboxCryptor(DEFAULT_SEED, True).decode_frame_checked_in_place(f_body, 4, len(f_body) - 4)
    op_bad = struct.unpack_from("<H", f_op, 4)[0]
    c1, exc = _err(
        lambda: evaluate_decrypted_frame(HASH_NETSTREAM, op_bad, True),
        IntegrityRejectError, "UNKNOWN_OPCODE_ENCRYPTED",
    )
    c2, _ = _err(
        lambda: evaluate_native_envelope(OP_NATIVE_UPLINK, bytes(f_body[6:])),
        IntegrityRejectError, "INVALID_NATIVE_CHECKSUM",
    )
    exp_code = "UNKNOWN_OPCODE_ENCRYPTED+INVALID_NATIVE_CHECKSUM"
    return _res("04_ciphertext_1bit_flip", exp_code, f"{c1}+{c2}", exc, True)


def _case_05_invalid_length() -> dict[str, object]:
    for bad_len in (0, 4, 5):
        raw = struct.pack("<HHH", bad_len, HASH_NETSTREAM, OP_WHO_ARE_YOU)
        _err(lambda r=raw: validate_frame_header(r), FrameValidationError, "LEN_TOO_SMALL")
    raw_ok = assemble_frame(HASH_NETSTREAM, OP_WHO_ARE_YOU, b"")
    c2, exc = _err(lambda: validate_frame_header(raw_ok, 65536), FrameValidationError, "LEN_TOO_LARGE")
    return _res("05_invalid_length_declaration", "LEN_TOO_SMALL+LEN_TOO_LARGE", f"LEN_TOO_SMALL+{c2}", exc, True)


def _case_06_unknown_stream_hash() -> dict[str, object]:
    raw = struct.pack("<HHH", 6, 0x1234, OP_WHO_ARE_YOU)
    code, exc = _err(lambda: validate_frame_header(raw), FrameValidationError, "UNKNOWN_STREAM")
    return _res("06_unknown_stream_hash", "UNKNOWN_STREAM", code, exc, True)


def _case_07_invalid_strings() -> dict[str, object]:
    wide_cases = (
        (b"\x00\x00\x00\x00", "WIDE_STRING_ZERO_COUNT"),
        (struct.pack("<H", 2) + b"A\x00B\x00", "WIDE_STRING_MISSING_NUL"),
        (struct.pack("<H", 3) + b"A\x00\x00\x00\x00\x00", "WIDE_STRING_EMBEDDED_NUL"),
    )
    for data, expected in wide_cases:
        _, exc = _err(lambda d=data: decode_wide_string_strict(d), StringDecodeError, expected)
    narrow_cases = ((b"NO_NUL", "NARROW_STRING_MISSING_NUL"), (b"\xff\xfe\x00", "NARROW_STRING_INVALID_UTF8"))
    for data, expected in narrow_cases:
        _err(lambda d=data: decode_narrow_string_strict(d), StringDecodeError, expected)
    tag = "WIDE_AND_NARROW_STRING_REJECTED"
    return _res("07_invalid_string_termination", tag, tag, exc, True)


def _case_08_trailing_bytes() -> dict[str, object]:
    w_bad, s_bad = build_who_are_you_body(1) + b"\x99", build_snapshot_1dd9_body() + b"\xAA"
    c1, exc = _err(lambda: parse_who_are_you_body(w_bad), TrailingBytesError, "TRAILING_BYTES_DETECTED")
    c2, _ = _err(lambda: parse_snapshot_1dd9_body(s_bad), TrailingBytesError, "TRAILING_BYTES_DETECTED")
    return _res("08_trailing_bytes", "TRAILING_BYTES_DETECTED", c1, exc, c1 == c2)


def _case_09_container_smuggling() -> dict[str, object]:
    inner = assemble_frame(HASH_NETSTREAM, OP_WHO_ARE_YOU, b"\x01\x02")
    smug = assemble_frame(HASH_COMPRESSED, 0x3001, b"\x00" * 6 + inner)
    bad_inner = struct.pack("<HHH", 99, HASH_NETSTREAM, OP_WHO_ARE_YOU) + b"\x01\x02"
    bad = assemble_frame(HASH_COMPRESSED, 0x3001, bad_inner)
    c1, exc = _err(
        lambda: safe_unwrap_container(smug, REGISTERED_OPCODES),
        ContainerSmugglingError, "CONTAINER_SMUGGLING_REJECTED",
    )
    c2, _ = _err(
        lambda: safe_unwrap_container(bad, REGISTERED_OPCODES),
        ContainerSmugglingError, "INVALID_CONTAINER_LENGTH",
    )
    c3, _ = _err(
        lambda: evaluate_native_envelope(OP_NATIVE_UPLINK, b"DATA\xAA\x55"),
        IntegrityRejectError, "LEGACY_BYPASS_REJECTED",
    )
    exp_code = "CONTAINER_SMUGGLING+LEGACY_BYPASS_REJECTED"
    return _res("09_container_0x73de_smuggling", exp_code, f"{c1}+{c2}+{c3}", exc, True)


def _case_10_raw_lzma_bomb() -> dict[str, object]:
    big_dict = encode_lzma_props(3, 0, 2, LZMA_MAX_DICT + 4096)
    c1, exc = _err(lambda: decode_raw_lzma_guarded(b"\x00" * 16, big_dict), LzmaGuardError, "LZMA_DICT_TOO_LARGE")
    props = encode_lzma_props(3, 0, 2, 65536)
    flt = [{"id": lzma.FILTER_LZMA1, "lc": 3, "lp": 0, "pb": 2, "dict_size": 65536}]
    bomb = lzma.compress(b"\x00" * 32768, format=lzma.FORMAT_RAW, filters=flt)
    norm = lzma.compress(b"KRITIKA_LZMA_OK" * 4, format=lzma.FORMAT_RAW, filters=flt)
    c2, _ = _err(lambda: decode_raw_lzma_guarded(bomb, props), LzmaGuardError, "LZMA_EXPANSION_RATIO_EXCEEDED")
    c3, _ = _err(lambda: decode_raw_lzma_guarded(norm + b"\xFF", props), LzmaGuardError, "LZMA_TRAILING_GARBAGE")
    return _res("10_raw_lzma_bomb_and_trailing", "LZMA_DICT+RATIO+TRAILING_REJECTED", f"{c1}+{c2}+{c3}", exc, True)


ADVERSARIAL_CASES = (
    _case_01_replay_185, _case_02_out_of_order, _case_03_truncated, _case_04_one_bit_flip, _case_05_invalid_length,
    _case_06_unknown_stream_hash, _case_07_invalid_strings, _case_08_trailing_bytes, _case_09_container_smuggling,
    _case_10_raw_lzma_bomb,
)


def verify_sbox_parity() -> dict[str, object]:
    same_row = all(row_of(DEFAULT_SEED + idx) == row_of(DEFAULT_SEED + REPLAY_DELTA + idx) for idx in range(8))
    bijection_ok = all(len(set(SBOX_ENCODE[r * 256 : (r + 1) * 256])) == 256 for r in range(256))
    sample = bytes((idx * 19 + 7) & 0xFF for idx in range(512))
    rt_ok = SboxCryptor(DEFAULT_SEED, True).crypt(SboxCryptor(DEFAULT_SEED, False).crypt(sample)) == sample
    ok = same_row and bijection_ok and rt_ok
    return {
        "passed": ok, "match_rate": 1.0 if ok else 0.0, "replay_delta_185_same_row": same_row,
        "bijection_ok": bijection_ok, "roundtrip_ok": rt_ok,
    }


def verify_golden_frames() -> tuple[dict[str, object], dict[str, object]]:
    b1, b2, snap = build_who_are_you_body(1), build_who_are_you_body(2), build_snapshot_1dd9_body()
    p1, p2, ps = parse_who_are_you_body(b1), parse_who_are_you_body(b2), parse_snapshot_1dd9_body(snap)
    hex_ok = b1.hex() == WHO_ARE_YOU_GST1_HEX and b2.hex() == WHO_ARE_YOU_GST2_HEX
    trailing_total = int(p1["trailing"]) + int(p2["trailing"]) + int(ps["trailing"])
    return (
        {"passed": hex_ok and trailing_total == 0, "who_are_you_hex_ok": hex_ok, "snapshot_1dd9_ok": True},
        {"passed": trailing_total == 0, "trailing_bytes_total": trailing_total},
    )


def audit_server_repo(server_repo: Path) -> dict[str, object]:
    handler = server_repo / "server-source/src/main/java/org/jfzr/net/ConnectionHandler.java"
    replay = server_repo / "server-source/src/main/java/org/jfzr/crypto/ReplayWindow.java"
    if not handler.is_file() or not replay.is_file():
        return {"passed": False, "error": f"missing server sources under {server_repo}"}
    snippet = "\n".join(handler.read_text(encoding="utf-8").splitlines()[328:331]).strip()
    replay_src = replay.read_text(encoding="utf-8")
    ok = (
        "DEFAULT_CAPACITY = 64" in replay_src
        and "0xcbf29ce484222325L" in replay_src and "0x100000001b3L" in replay_src
    )
    return {
        "passed": ok, "connection_handler_l329_l331": snippet,
        "uses_decode_frame_checked_in_place": "decodeFrameCheckedInPlace" in snippet,
        "uses_raw_decode_in_place": "decodeInPlace" in snippet, "replay_window_constants_match": ok,
    }


def detect_client_commit() -> str:
    root = Path(__file__).resolve().parents[2]
    res = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    return res.stdout.strip() if res.returncode == 0 and res.stdout.strip() else DEFAULT_CLIENT_BASELINE


def run_gate(mode: str = "offline", server_repo: Path | None = None, cases=None) -> dict[str, object]:
    sbox = verify_sbox_parity()
    golden, trailing = verify_golden_frames()
    matrix = [case_fn() for case_fn in (ADVERSARIAL_CASES if cases is None else cases)]
    passed_adv, total_adv = sum(1 for item in matrix if item["passed"]), len(matrix)
    dual = audit_server_repo(server_repo) if mode == "dual" and server_repo is not None else None
    all_ok = (
        bool(sbox["passed"]) and bool(golden["passed"]) and bool(trailing["passed"])
        and total_adv > 0 and passed_adv == total_adv and (dual is None or bool(dual["passed"]))
    )
    checks = [
        {"name": "sbox_parity", "passed": sbox["passed"]},
        {"name": "golden_frames", "passed": golden["passed"]},
        {"name": "zero_trailing_bytes", "passed": trailing["passed"]},
    ] + matrix
    if dual is not None:
        checks.append({"name": "dual_server_audit", "passed": dual["passed"], "details": dual})
    baseline = {
        "client_repo": "Glace678/kritika123", "client_commit": detect_client_commit(),
        "server_repo": str(server_repo) if server_repo else None, "server_audit": dual,
    }
    metrics = {
        "sbox_vector_match_rate": sbox["match_rate"], "trailing_bytes_total": trailing["trailing_bytes_total"],
        "adversarial_rejection_rate": (passed_adv / total_adv) if total_adv else 0.0,
        "adversarial_classes_passed": passed_adv, "adversarial_classes_total": total_adv,
    }
    return {
        "gate_id": GATE_ID, "mode": mode, "verdict": "PASS" if all_ok else "FAIL",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(), "baseline": baseline, "metrics": metrics,
        "sbox_parity": sbox, "golden_frames": golden, "zero_trailing_bytes": trailing,
        "adversarial_matrix": matrix, "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L196 wire-protocol adversarial rejection gate")
    parser.add_argument("--mode", choices=("offline", "dual"), default="offline")
    parser.add_argument("--server-repo", type=Path, default=None)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.mode == "dual" and args.server_repo is None:
        parser.error("--server-repo is required when --mode dual")
    report = run_gate(mode=args.mode, server_repo=args.server_repo)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    m = report["metrics"]
    summary = (
        f"[{report['gate_id']}] mode={report['mode']} verdict={report['verdict']} "
        f"adversarial={m['adversarial_classes_passed']}/{m['adversarial_classes_total']} "
        f"trailing={m['trailing_bytes_total']}"
    )
    print(summary)
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
