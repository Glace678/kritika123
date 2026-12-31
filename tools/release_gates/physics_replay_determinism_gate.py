# 【模块职责】独立发布门禁：规范化校验 DLR1 录像载荷与 600 帧 DUL1 确定性，并红灯拦截墙钟混入 CRC32。
# 【上游入口与下游输出】读取原生物理库与 zenith/physics 源码，输出 JSON 诊断报告与退出码（0 通过、1 确定性失败、2 墙钟红灯）。
# 【线程模型与不变量】单进程只读源码并在临时目录编译原生库，绝不修改物理运行时源码；归零掩码仅作用于步进记录 +12..+19。
# 【安全修改指南（供人类与轻量 AI 阅读）】运行 python3 tools/release_gates/physics_replay_determinism_gate.py；同步维护 test_l199 单测。
from __future__ import annotations

import argparse
import binascii
import ctypes as ct
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import random
import re
import struct
import subprocess
import tempfile

DLR1_MAGIC = 0x31524C44
DLR1_HEADER_BYTES = 32
DUL1_FRAME_BYTES = 304
DLR1_RECORD_BYTES = 20
DLR1_STRIDE = 30
DLR1_PREFIX = 10
DLR1_MAX_TICKS = 600
DLR1_DAY_TICKS = 24 * 3600 * 60
DLR1_MAX_CAPACITY = DLR1_HEADER_BYTES + DUL1_FRAME_BYTES * DLR1_PREFIX + (DLR1_MAX_TICKS + DLR1_STRIDE - 1) * DLR1_RECORD_BYTES
STEP_WALLCLOCK_OFFSET = 12
STEP_WALLCLOCK_BYTES = 8

HEADER_STRUCT = struct.Struct("<8I")
STEP_STRUCT = struct.Struct("<IIIQ")
BACKENDS = ("scalar", "sse2", "avx2")
OWNERS = (2**56 + 631, 2**55 + 932)

GOLDEN_DUL1_600_SHA256 = "2e9f1190a26837a6b7f1aa2639a3fca8bc10058aaf570afdcd80261fb0c07784"
RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32 = "RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32"

CXX_BUILD_FLAGS = (
    "-std=c++20",
    "-O2",
    "-Wall",
    "-Wextra",
    "-Werror",
    "-ffp-contract=off",
    "-fno-fast-math",
    "-fno-associative-math",
    "-fPIC",
    "-shared",
)

EXIT_CLEAN_PASS = 0
EXIT_DETERMINISM_FAIL = 1
EXIT_WALLCLOCK_RED_LIGHT = 2


@dataclass(frozen=True)
class CanonicalizedDlr1:
    last: int
    count: int
    base: int
    history: int
    warm: int
    total_bytes: int
    raw_crc32: int
    raw_sha256: str
    canonical_crc32: int
    canonical_sha256: str
    canonical_bytes: bytes
    wallclock_ns: tuple[int, ...]
    nonzero_wallclock_records: int
    total_wallclock_ns: int


def compute_dlr1_crc32(raw: bytes | bytearray) -> int:
    if len(raw) < DLR1_HEADER_BYTES:
        raise ValueError("DLR1 buffer shorter than 32-byte header")
    head_crc = binascii.crc32(raw[:28])
    return binascii.crc32(raw[DLR1_HEADER_BYTES:], head_crc) & 0xFFFFFFFF


def _validate_dlr1_header(raw: bytes) -> tuple[int, int, int, int, int, int, int]:
    if not DLR1_HEADER_BYTES <= len(raw) <= DLR1_MAX_CAPACITY:
        raise ValueError(f"invalid DLR1 length: {len(raw)}")
    magic, declared_bytes, last, count, base, history, warm, raw_crc = HEADER_STRUCT.unpack_from(raw, 0)
    if magic != DLR1_MAGIC:
        raise ValueError(f"invalid DLR1 magic: 0x{magic:08x}")
    if last > DLR1_DAY_TICKS or count == 0 or count > DLR1_MAX_TICKS or count > last:
        raise ValueError(f"invalid DLR1 tick range: last={last}, count={count}")
    anchor = last - count
    exp_history = min(DLR1_PREFIX, anchor + 1)
    exp_base = (anchor + 1 - exp_history) // DLR1_STRIDE * DLR1_STRIDE
    exp_warm = anchor + 1 - exp_history - exp_base
    exp_bytes = DLR1_HEADER_BYTES + exp_history * DUL1_FRAME_BYTES + (count + exp_warm) * DLR1_RECORD_BYTES
    if (declared_bytes, base, history, warm) != (exp_bytes, exp_base, exp_history, exp_warm) or len(raw) != exp_bytes:
        raise ValueError("DLR1 header layout fields do not match duel_packet.hpp Layout::set")
    actual_crc = compute_dlr1_crc32(raw)
    if raw_crc != actual_crc:
        raise ValueError(f"invalid DLR1 raw CRC32: header=0x{raw_crc:08x}, computed=0x{actual_crc:08x}")
    return last, count, base, history, warm, exp_bytes, raw_crc


def parse_and_canonicalize_dlr1(raw: bytes) -> CanonicalizedDlr1:
    last, count, base, history, warm, total_bytes, raw_crc = _validate_dlr1_header(raw)
    steps_start = DLR1_HEADER_BYTES + history * DUL1_FRAME_BYTES
    total_steps = warm + count
    canonical = bytearray(raw)
    wallclocks: list[int] = []
    for idx in range(total_steps):
        rec_off = steps_start + idx * DLR1_RECORD_BYTES
        _, _, _, elapsed_ns = STEP_STRUCT.unpack_from(raw, rec_off)
        wallclocks.append(elapsed_ns)
        wc_off = rec_off + STEP_WALLCLOCK_OFFSET
        canonical[wc_off : wc_off + STEP_WALLCLOCK_BYTES] = b"\x00" * STEP_WALLCLOCK_BYTES
    canonical_crc = compute_dlr1_crc32(canonical)
    struct.pack_into("<I", canonical, 28, canonical_crc)
    canonical_bytes = bytes(canonical)
    nonzero = sum(1 for v in wallclocks if v != 0)
    return CanonicalizedDlr1(
        last=last,
        count=count,
        base=base,
        history=history,
        warm=warm,
        total_bytes=total_bytes,
        raw_crc32=raw_crc,
        raw_sha256=hashlib.sha256(raw).hexdigest(),
        canonical_crc32=canonical_crc,
        canonical_sha256=hashlib.sha256(canonical_bytes).hexdigest(),
        canonical_bytes=canonical_bytes,
        wallclock_ns=tuple(wallclocks),
        nonzero_wallclock_records=nonzero,
        total_wallclock_ns=sum(wallclocks),
    )


def _classify_offset(offset: int, history: int) -> str:
    if offset < DLR1_HEADER_BYTES:
        return "header"
    steps_start = DLR1_HEADER_BYTES + history * DUL1_FRAME_BYTES
    if offset < steps_start:
        return "anchor_states"
    rel = (offset - steps_start) % DLR1_RECORD_BYTES
    if rel < STEP_WALLCLOCK_OFFSET:
        return "step_record_deterministic_fields"
    return "step_record_wallclock_fields"


def _first_diff_offset(a: bytes, b: bytes) -> int:
    limit = min(len(a), len(b))
    for i in range(limit):
        if 28 <= i < DLR1_HEADER_BYTES:
            continue
        if a[i] != b[i]:
            return i
    for i in range(28, min(DLR1_HEADER_BYTES, limit)):
        if a[i] != b[i]:
            return i
    return limit


def compare_dlr1_recordings(raw_a: bytes, raw_b: bytes) -> dict:
    parsed_a = parse_and_canonicalize_dlr1(raw_a)
    parsed_b = parse_and_canonicalize_dlr1(raw_b)
    canonical_bytes_match = parsed_a.canonical_bytes == parsed_b.canonical_bytes
    canonical_crc_match = parsed_a.canonical_crc32 == parsed_b.canonical_crc32
    canonical_deterministic = canonical_bytes_match and canonical_crc_match
    mismatch_offset = None
    mismatch_region = None
    if not canonical_deterministic:
        mismatch_offset = _first_diff_offset(parsed_a.canonical_bytes, parsed_b.canonical_bytes)
        mismatch_region = _classify_offset(mismatch_offset, parsed_a.history)
    raw_bytes_differ = raw_a != raw_b
    raw_crc32_differ = parsed_a.raw_crc32 != parsed_b.raw_crc32
    has_nonzero_wallclock = parsed_a.nonzero_wallclock_records > 0 or parsed_b.nonzero_wallclock_records > 0
    wallclock_contaminated = canonical_deterministic and (raw_bytes_differ or raw_crc32_differ or has_nonzero_wallclock)
    diagnostics = [RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32] if wallclock_contaminated else []
    return {
        "frame_determinism_passed": canonical_deterministic,
        "canonical_bytes_match": canonical_bytes_match,
        "canonical_crc32_match": canonical_crc_match,
        "canonical_crc32_a": f"0x{parsed_a.canonical_crc32:08x}",
        "canonical_crc32_b": f"0x{parsed_b.canonical_crc32:08x}",
        "canonical_sha256_a": parsed_a.canonical_sha256,
        "canonical_sha256_b": parsed_b.canonical_sha256,
        "raw_bytes_differ": raw_bytes_differ,
        "raw_crc32_differ": raw_crc32_differ,
        "raw_crc32_a": f"0x{parsed_a.raw_crc32:08x}",
        "raw_crc32_b": f"0x{parsed_b.raw_crc32:08x}",
        "raw_sha256_a": parsed_a.raw_sha256,
        "raw_sha256_b": parsed_b.raw_sha256,
        "nonzero_wallclock_records_a": parsed_a.nonzero_wallclock_records,
        "nonzero_wallclock_records_b": parsed_b.nonzero_wallclock_records,
        "total_wallclock_ns_a": parsed_a.total_wallclock_ns,
        "total_wallclock_ns_b": parsed_b.total_wallclock_ns,
        "raw_byte_wallclock_contaminated": wallclock_contaminated,
        "mismatch_offset": mismatch_offset,
        "mismatch_region": mismatch_region,
        "diagnostics": diagnostics,
    }


def _find_matching_lines(text: str, pattern: str) -> list[int]:
    regex = re.compile(pattern)
    return [idx for idx, line in enumerate(text.splitlines(), 1) if regex.search(line)]


def audit_wallclock_sources(repo_root: Path) -> dict:
    recorder_path = repo_root / "zenith/physics/duel_recorder.hpp"
    packet_path = repo_root / "zenith/physics/duel_packet.hpp"
    recorder_text = recorder_path.read_text(encoding="utf-8")
    packet_text = packet_path.read_text(encoding="utf-8")
    clock_lines = _find_matching_lines(recorder_text, r"\b(?:steady_clock|QueryPerformanceCounter)\b")
    offset12_lines = _find_matching_lines(recorder_text, r"store\s*\(\s*buffer\.data\(\)\s*\+\s*(?:12|16)\s*,")
    checksum_lines = _find_matching_lines(packet_text, r"crc\s*\(\s*src\s*\+\s*header\s*,\s*bytes\s*-\s*header")
    seal_lines = _find_matching_lines(packet_text, r"store\s*\(\s*dst\s*\+\s*28\s*,\s*checksum\s*\(\s*dst\s*\)\s*\)")
    detected = bool(clock_lines and offset12_lines and checksum_lines and seal_lines)
    return {
        "wallclock_leak_detected": detected,
        "diagnostics": [RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32] if detected else [],
        "recorder_file": str(recorder_path),
        "packet_file": str(packet_path),
        "clock_source_lines": clock_lines,
        "wallclock_write_lines": offset12_lines,
        "checksum_full_payload_lines": checksum_lines,
        "seal_crc32_lines": seal_lines,
    }


def _pack_controls(x: int, z: int, buttons: int, rtt_ms: int, interp_ms: int) -> int:
    packed_x = 2 if x == -1 else x
    packed_z = 2 if z == -1 else z
    return packed_x | (packed_z << 2) | (buttons << 4) | (rtt_ms << 8) | (interp_ms << 19)


def build_golden_1280_trace() -> list[tuple[int, int]]:
    rng = random.Random(632615)
    frames: list[tuple[int, int]] = []
    for tick in range(1, 1001):
        direction = 1 if tick < 120 else rng.randint(-1, 1)
        left = 1 if tick in (17, 28, 39, 50, 61, 72, 94, 105, 116) else 0
        right = 8 if tick == 74 else 0
        if tick == 94:
            right = 2
        elif tick == 116:
            right = 4
        z = rng.randint(-1, 1) if tick % 4 == 0 else 0
        a = _pack_controls(direction, z, left, 220, 50)
        b = _pack_controls(-direction, 0, right, 160, 30)
        if 120 <= tick <= 350:
            a = _pack_controls(-1, 1, 1 if tick % 31 == 0 else 0, 2000, 100)
            b = _pack_controls(1, -1, 2 if tick % 52 == 0 else 0, 34, 10)
        elif tick > 350:
            a = _pack_controls(1, -1, 1 if tick % 59 == 0 else 0, 80, 15)
            b = _pack_controls(-1, 1, 4 if tick % 71 == 0 else 0, 200, 35)
        frames.append((a, b))
    for tick in range(1001, 1281):
        a = _pack_controls(1, -1, 1 if tick % 59 == 0 else 0, 80, 15)
        b = _pack_controls(-1, 1, 4 if tick % 71 == 0 else 0, 200, 35)
        frames.append((a, b))
    return frames


def build_native_physics_library(repo_root: Path, work_dir: Path) -> Path:
    engine = repo_root / "engine_physics_next"
    lib_path = work_dir / "libkritika_physics_dlr1_gate.so"
    cmd = [
        "g++",
        *CXX_BUILD_FLAGS,
        str(engine / "zenith_bridge.cpp"),
        str(engine / "zenith_arena.cpp"),
        "-o",
        str(lib_path),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"failed to compile native physics library: {proc.stderr[-1500:]}")
    return lib_path


def _bind_duel_api(library_path: Path) -> ct.CDLL:
    native = ct.CDLL(str(library_path.resolve(strict=True)))
    byte_ptr = ct.POINTER(ct.c_uint8)
    native.kpu_duel_backends.argtypes = []
    native.kpu_duel_backends.restype = ct.c_uint32
    native.kpu_duel_create.argtypes = [ct.c_uint64, ct.c_uint64, ct.c_uint32]
    native.kpu_duel_create.restype = ct.c_void_p
    native.kpu_duel_step.argtypes = [ct.c_void_p, ct.c_uint32, ct.c_uint32]
    native.kpu_duel_step.restype = ct.c_int
    native.kpu_duel_release.argtypes = [ct.c_void_p]
    native.kpu_duel_release.restype = None
    native.kpu_duel_record.argtypes = [ct.c_void_p]
    native.kpu_duel_record.restype = ct.c_int
    native.kpu_duel_clip.argtypes = [ct.c_void_p, ct.c_uint32, byte_ptr, ct.c_uint32]
    native.kpu_duel_clip.restype = ct.c_uint32
    native.kpu_duel_play.argtypes = [byte_ptr, ct.c_uint32, ct.c_uint32, byte_ptr, ct.c_uint32]
    native.kpu_duel_play.restype = ct.c_uint32
    return native


def _record_600_clip(native: ct.CDLL, frames: list[tuple[int, int]], mode: int = 0) -> bytes:
    room = native.kpu_duel_create(OWNERS[0], OWNERS[1], mode)
    if not room:
        raise RuntimeError("kpu_duel_create failed")
    try:
        if native.kpu_duel_record(room) != 1:
            raise RuntimeError("kpu_duel_record failed")
        for left_word, right_word in frames:
            if native.kpu_duel_step(room, left_word, right_word) != 1:
                raise RuntimeError("kpu_duel_step failed")
        buf = (ct.c_uint8 * DLR1_MAX_CAPACITY)()
        written = native.kpu_duel_clip(room, DLR1_MAX_TICKS, buf, DLR1_MAX_CAPACITY)
        if written == 0:
            raise RuntimeError("kpu_duel_clip returned 0")
        return bytes(buf[:written])
    finally:
        native.kpu_duel_release(room)


def _replay_600_dul1(native: ct.CDLL, raw_clip: bytes, mode: int) -> bytes:
    src = (ct.c_uint8 * len(raw_clip)).from_buffer_copy(raw_clip)
    expected = DLR1_MAX_TICKS * DUL1_FRAME_BYTES
    dst = (ct.c_uint8 * expected)()
    written = native.kpu_duel_play(src, len(raw_clip), mode, dst, expected)
    if written != expected:
        raise RuntimeError(f"kpu_duel_play failed for mode={mode}: wrote {written}, expected {expected}")
    return bytes(dst)


def _verify_replay_backends(native: ct.CDLL, clip_a: bytes, clip_b: bytes) -> dict:
    mask = int(native.kpu_duel_backends())
    available = [idx for idx in range(len(BACKENDS)) if mask & (1 << idx)]
    if 0 not in available:
        raise RuntimeError("scalar replay backend unavailable")
    backend_hashes: dict[str, str] = {}
    all_match_golden = True
    for mode in available:
        dul_a = _replay_600_dul1(native, clip_a, mode)
        dul_b = _replay_600_dul1(native, clip_b, mode)
        sha_a = hashlib.sha256(dul_a).hexdigest()
        sha_b = hashlib.sha256(dul_b).hexdigest()
        backend_hashes[BACKENDS[mode]] = sha_a
        if dul_a != dul_b or sha_a != GOLDEN_DUL1_600_SHA256:
            all_match_golden = False
    return {
        "available_backends": [BACKENDS[idx] for idx in available],
        "decoded_dul1_sha256_by_backend": backend_hashes,
        "golden_dul1_600_sha256": GOLDEN_DUL1_600_SHA256,
        "dul1_golden_match": all_match_golden,
    }


def run_live_gate(repo_root: Path, library_path: Path | None = None) -> dict:
    static_audit = audit_wallclock_sources(repo_root)
    frames = build_golden_1280_trace()
    with tempfile.TemporaryDirectory(prefix="dlr1_gate_") as tmp:
        lib = library_path if library_path is not None else build_native_physics_library(repo_root, Path(tmp))
        native = _bind_duel_api(lib)
        clip_a = _record_600_clip(native, frames, mode=0)
        clip_b = _record_600_clip(native, frames, mode=0)
        dynamic_cmp = compare_dlr1_recordings(clip_a, clip_b)
        replay_check = _verify_replay_backends(native, clip_a, clip_b)
    frame_determinism_passed = bool(dynamic_cmp["frame_determinism_passed"] and replay_check["dul1_golden_match"])
    wallclock_contaminated = bool(
        dynamic_cmp["raw_byte_wallclock_contaminated"] or static_audit["wallclock_leak_detected"]
    )
    diagnostics = [RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32] if wallclock_contaminated else []
    return {
        "schema": "dlr1-replay-determinism-wallclock-gate-v1",
        "frame_determinism_passed": frame_determinism_passed,
        "raw_byte_wallclock_contaminated": wallclock_contaminated,
        "diagnostics": diagnostics,
        "dynamic_comparison": dynamic_cmp,
        "replay_verification": replay_check,
        "static_audit": static_audit,
    }


def main(argv: list[str] | None = None) -> int:
    default_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description="DLR1 canonical determinism & wallclock leak release gate")
    parser.add_argument("--repo-root", type=Path, default=default_root)
    parser.add_argument("--library", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--allow-wallclock-red-light", action="store_true")
    args = parser.parse_args(argv)
    report = run_live_gate(args.repo_root.resolve(), args.library)
    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output is not None:
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "dlr1_replay_determinism_report.json").write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    if not report["frame_determinism_passed"]:
        return EXIT_DETERMINISM_FAIL
    if report["raw_byte_wallclock_contaminated"] and not args.allow_wallclock_red_light:
        return EXIT_WALLCLOCK_RED_LIGHT
    return EXIT_CLEAN_PASS


if __name__ == "__main__":
    raise SystemExit(main())
