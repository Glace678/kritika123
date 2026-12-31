# 【模块职责】独立发布门禁：解析并规范化校验 DLR1 录像载荷，核验 600 帧 DUL1 黄金哈希，并红灯拦截墙钟泄漏进 CRC32。
# 【上游入口与下游输出】读取仓库只读物理源码与本地编译原生库，输出结构化 JSON 诊断报告（区分帧确定性通过与墙钟污染红灯）。
# 【线程模型与不变量】单进程只读源码扫描与独立临时目录编译；不修改任何物理或录像源码，规范化仅掩码归零步进记录 +12..+19。
# 【安全修改指南（供人类与轻量 AI 阅读）】步进记录 +0..+11 与锚点帧区域绝不可被掩码；任意 1 字节确定性差异必须立即判定失败。
from __future__ import annotations

import argparse
import binascii
import ctypes as ct
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

DLR1_MARKER = b"DLR1"
DLR1_HEADER = struct.Struct("<4s7I")
DLR1_RECORD = struct.Struct("<IIIQ")
DLR1_HEADER_SIZE = DLR1_HEADER.size
DLR1_RECORD_SIZE = DLR1_RECORD.size
DUL1_FRAME_BYTES = 304
DLR1_MAX_TICKS = 600
DLR1_STRIDE = 30
DLR1_PREFIX = 10
DLR1_MAX_DAY = 24 * 3600 * 60
DLR1_LIMIT = DLR1_HEADER_SIZE + DUL1_FRAME_BYTES * DLR1_PREFIX + (DLR1_MAX_TICKS + DLR1_STRIDE - 1) * DLR1_RECORD_SIZE

GOLDEN_DUL1_600_SHA256 = "2e9f1190a26837a6b7f1aa2639a3fca8bc10058aaf570afdcd80261fb0c07784"
RED_LIGHT_CODE = "RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32"

COMPILE_FLAGS = [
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
]

RECORDER_WALLCLOCK_RE = re.compile(r"std::chrono::steady_clock|steady_clock::now|QueryPerformanceCounter")
RECORDER_OFFSET12_RE = re.compile(r"store\s*\(\s*buffer\.data\(\)\s*\+\s*12\s*,")
RECORDER_OFFSET16_RE = re.compile(r"store\s*\(\s*buffer\.data\(\)\s*\+\s*16\s*,")
PACKET_CHECKSUM_RE = re.compile(
    r"crc\s*\(\s*src\s*\+\s*header\s*,\s*bytes\s*-\s*header\s*,\s*crc\s*\(\s*src\s*,\s*header\s*-\s*4\s*\)\s*\)"
)
PACKET_SEAL_CRC_RE = re.compile(r"store\s*\(\s*dst\s*\+\s*28\s*,\s*checksum\s*\(\s*dst\s*\)\s*\)")


def compute_dlr1_crc32(raw: bytes | bytearray) -> int:
    if len(raw) < DLR1_HEADER_SIZE:
        raise ValueError("DLR1 buffer shorter than 32-byte header")
    head_crc = binascii.crc32(raw[:28], 0)
    return binascii.crc32(raw[32:], head_crc) & 0xFFFFFFFF


def validate_dlr1_layout(raw: bytes) -> dict:
    if not DLR1_HEADER_SIZE <= len(raw) <= DLR1_LIMIT:
        raise ValueError(f"invalid DLR1 byte length: {len(raw)}")
    marker, size, last, count, base, history, warm, raw_crc32 = DLR1_HEADER.unpack_from(raw, 0)
    if marker != DLR1_MARKER:
        raise ValueError(f"invalid DLR1 marker: {marker!r}")
    if size != len(raw):
        raise ValueError(f"DLR1 size mismatch: header={size}, actual={len(raw)}")
    if not 1 <= count <= DLR1_MAX_TICKS or not count <= last <= DLR1_MAX_DAY:
        raise ValueError(f"invalid DLR1 tick window: last={last}, count={count}")
    anchor = last - count
    expected_history = min(DLR1_PREFIX, anchor + 1)
    expected_base = ((anchor + 1 - expected_history) // DLR1_STRIDE) * DLR1_STRIDE
    expected_warm = anchor + 1 - expected_history - expected_base
    expected_bytes = DLR1_HEADER_SIZE + expected_history * DUL1_FRAME_BYTES + (count + expected_warm) * DLR1_RECORD_SIZE
    if (history, base, warm, size) != (expected_history, expected_base, expected_warm, expected_bytes):
        raise ValueError("DLR1 header layout violates duel_packet::Layout::set invariants")
    actual_crc32 = compute_dlr1_crc32(raw)
    if raw_crc32 != actual_crc32:
        raise ValueError(f"DLR1 raw CRC32 mismatch: header=0x{raw_crc32:08x}, computed=0x{actual_crc32:08x}")
    return {
        "bytes": size,
        "last": last,
        "count": count,
        "first": last - count + 1,
        "base": base,
        "history": history,
        "warm": warm,
        "step_records": warm + count,
        "anchor_offset": DLR1_HEADER_SIZE,
        "records_offset": DLR1_HEADER_SIZE + history * DUL1_FRAME_BYTES,
        "raw_crc32": raw_crc32,
    }


def parse_and_canonicalize_dlr1(raw: bytes) -> dict:
    layout = validate_dlr1_layout(raw)
    canonical = bytearray(raw)
    records_offset = layout["records_offset"]
    total_records = layout["step_records"]
    wallclock_values: list[int] = []
    wallclock_raw = bytearray()
    for idx in range(total_records):
        rec_start = records_offset + idx * DLR1_RECORD_SIZE
        wall_start = rec_start + 12
        wall_end = rec_start + 20
        elapsed_ns = struct.unpack_from("<Q", raw, wall_start)[0]
        wallclock_values.append(elapsed_ns)
        wallclock_raw.extend(raw[wall_start:wall_end])
        canonical[wall_start:wall_end] = b"\x00" * 8
    canonical_crc32 = compute_dlr1_crc32(canonical)
    struct.pack_into("<I", canonical, 28, canonical_crc32)
    canonical_bytes = bytes(canonical)
    nonzero_records = sum(1 for v in wallclock_values if v != 0)
    return {
        "layout": layout,
        "raw_crc32": layout["raw_crc32"],
        "raw_crc32_hex": f"0x{layout['raw_crc32']:08x}",
        "raw_sha256": hashlib.sha256(raw).hexdigest(),
        "canonical_crc32": canonical_crc32,
        "canonical_crc32_hex": f"0x{canonical_crc32:08x}",
        "canonical_sha256": hashlib.sha256(canonical_bytes).hexdigest(),
        "canonical_bytes": canonical_bytes,
        "wallclock_record_count": total_records,
        "nonzero_wallclock_records": nonzero_records,
        "total_elapsed_ns": sum(wallclock_values),
        "wallclock_bytes_sha256": hashlib.sha256(bytes(wallclock_raw)).hexdigest(),
    }


def locate_first_diff(bytes_a: bytes, bytes_b: bytes, layout: dict) -> dict | None:
    limit = min(len(bytes_a), len(bytes_b))
    scan_order = (*range(0, min(28, limit)), *range(32, limit), *range(28, min(32, limit)))
    diff_offset = next((i for i in scan_order if bytes_a[i] != bytes_b[i]), None)
    if diff_offset is None and len(bytes_a) == len(bytes_b):
        return None
    if diff_offset is None:
        return {"offset": limit, "region": "length_mismatch"}
    records_offset = layout["records_offset"]
    if diff_offset < DLR1_HEADER_SIZE:
        region = f"header+{diff_offset}"
    elif diff_offset < records_offset:
        frame_idx = (diff_offset - DLR1_HEADER_SIZE) // DUL1_FRAME_BYTES
        frame_off = (diff_offset - DLR1_HEADER_SIZE) % DUL1_FRAME_BYTES
        region = f"anchor_frame[{frame_idx}]+{frame_off}"
    else:
        rec_idx = (diff_offset - records_offset) // DLR1_RECORD_SIZE
        rec_off = (diff_offset - records_offset) % DLR1_RECORD_SIZE
        region = f"step_record[{rec_idx}]+{rec_off}"
    return {
        "offset": diff_offset,
        "region": region,
        "byte_a": bytes_a[diff_offset],
        "byte_b": bytes_b[diff_offset],
    }


def compare_dlr1_recordings(raw_a: bytes, raw_b: bytes) -> dict:
    parsed_a = parse_and_canonicalize_dlr1(raw_a)
    parsed_b = parse_and_canonicalize_dlr1(raw_b)
    canon_a = parsed_a["canonical_bytes"]
    canon_b = parsed_b["canonical_bytes"]
    canonical_bytes_equal = canon_a == canon_b
    canonical_sha256_equal = parsed_a["canonical_sha256"] == parsed_b["canonical_sha256"]
    canonical_crc32_equal = parsed_a["canonical_crc32"] == parsed_b["canonical_crc32"]
    deterministic_match = canonical_bytes_equal and canonical_sha256_equal and canonical_crc32_equal
    first_diff = None if deterministic_match else locate_first_diff(canon_a, canon_b, parsed_a["layout"])
    raw_bytes_differ = raw_a != raw_b
    raw_crc32_differ = parsed_a["raw_crc32"] != parsed_b["raw_crc32"]
    nonzero_wallclock = (
        parsed_a["nonzero_wallclock_records"] > 0 or parsed_b["nonzero_wallclock_records"] > 0
    )
    dynamic_wallclock_drift = deterministic_match and (raw_bytes_differ or raw_crc32_differ)
    wallclock_pollution = dynamic_wallclock_drift or nonzero_wallclock
    return {
        "deterministic_payload_match": deterministic_match,
        "canonical_bytes_equal": canonical_bytes_equal,
        "canonical_sha256_equal": canonical_sha256_equal,
        "canonical_crc32_equal": canonical_crc32_equal,
        "first_canonical_diff": first_diff,
        "raw_bytes_differ": raw_bytes_differ,
        "raw_crc32_differ": raw_crc32_differ,
        "dynamic_wallclock_drift": dynamic_wallclock_drift,
        "nonzero_wallclock_detected": nonzero_wallclock,
        "wallclock_pollution_detected": wallclock_pollution,
        "recording_a": _public_summary(parsed_a),
        "recording_b": _public_summary(parsed_b),
    }


def _public_summary(parsed: dict) -> dict:
    return {k: v for k, v in parsed.items() if k != "canonical_bytes"}


def _matching_lines(text: str, pattern: re.Pattern[str]) -> list[int]:
    return [idx for idx, line in enumerate(text.splitlines(), 1) if pattern.search(line)]


def scan_wallclock_leak_sources(repo_root: Path) -> dict:
    recorder_path = repo_root / "zenith" / "physics" / "duel_recorder.hpp"
    packet_path = repo_root / "zenith" / "physics" / "duel_packet.hpp"
    recorder_text = recorder_path.read_text(encoding="utf-8")
    packet_text = packet_path.read_text(encoding="utf-8")
    wallclock_lines = _matching_lines(recorder_text, RECORDER_WALLCLOCK_RE)
    offset12_lines = _matching_lines(recorder_text, RECORDER_OFFSET12_RE)
    offset16_lines = _matching_lines(recorder_text, RECORDER_OFFSET16_RE)
    checksum_lines = _matching_lines(packet_text, PACKET_CHECKSUM_RE)
    seal_crc_lines = _matching_lines(packet_text, PACKET_SEAL_CRC_RE)
    recorder_writes_wallclock = bool(wallclock_lines and offset12_lines and offset16_lines)
    packet_covers_full_payload = bool(checksum_lines and seal_crc_lines)
    static_leak = recorder_writes_wallclock and packet_covers_full_payload
    return {
        "static_leak_detected": static_leak,
        "recorder_file": str(recorder_path.relative_to(repo_root)),
        "packet_file": str(packet_path.relative_to(repo_root)),
        "evidence": {
            "wallclock_sample_lines": wallclock_lines,
            "step_offset12_write_lines": offset12_lines,
            "step_offset16_write_lines": offset16_lines,
            "checksum_full_payload_lines": checksum_lines,
            "seal_crc32_lines": seal_crc_lines,
        },
        "diagnostic_code": RED_LIGHT_CODE if static_leak else None,
    }


def compile_physics_library(repo_root: Path, work_dir: Path) -> Path:
    engine_dir = repo_root / "engine_physics_next"
    so_path = work_dir / "libkritika_physics_gate.so"
    cmd = [
        "g++",
        *COMPILE_FLAGS,
        str(engine_dir / "zenith_bridge.cpp"),
        str(engine_dir / "zenith_arena.cpp"),
        "-o",
        str(so_path),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"failed to compile physics shared library: {proc.stderr[-2000:]}")
    return so_path


def _ensure_repo_tool_paths(repo_root: Path) -> None:
    for rel in ("tools", "tools/zenith_physics_tests"):
        path_str = str(repo_root / rel)
        if path_str not in sys.path:
            sys.path.insert(0, path_str)


def build_golden_600_input_frames(repo_root: Path) -> tuple[list[int], list[list[int]]]:
    _ensure_repo_tool_paths(repo_root)
    from arena_inputs import OWNERS, full_trace
    from zenith_physics_duel import controls

    frames = list(full_trace())
    for tick in range(1001, 1281):
        left_word = controls(1, -1, int(tick % 59 == 0), 80, 15)
        right_word = controls(-1, 1, 4 if tick % 71 == 0 else 0, 200, 35)
        frames.append([left_word, right_word])
    return list(OWNERS), frames


def _record_single_dlr1(native: ct.CDLL, owners: list[int], frames: list[list[int]], clip_ticks: int) -> bytes:
    from zenith_physics_replay import Byte, LIMIT, arm

    room = native.kpu_duel_create(*owners, 0)
    if not room:
        raise RuntimeError("kpu_duel_create returned null room")
    try:
        arm(native, room)
        for tick, pair in enumerate(frames, 1):
            if native.kpu_duel_step(room, pair[0], pair[1]) != 1:
                raise RuntimeError(f"kpu_duel_step rejected tick {tick}")
        storage = (Byte * LIMIT)()
        written = native.kpu_duel_clip(room, clip_ticks, storage, LIMIT)
        if not written:
            raise RuntimeError("kpu_duel_clip returned 0 bytes")
        return bytes(storage[:written])
    finally:
        native.kpu_duel_release(room)


def _decode_dlr1_across_backends(native: ct.CDLL, raw_a: bytes, raw_b: bytes) -> dict:
    from zenith_physics_duel import BACKENDS
    from zenith_physics_replay import play

    mask = int(native.kpu_duel_backends())
    backend_hashes: dict[str, str] = {}
    all_match_a_b = True
    for mode_idx, mode_name in enumerate(BACKENDS):
        if not (mask & (1 << mode_idx)):
            continue
        _, snaps_a = play(native, raw_a, mode_idx)
        _, snaps_b = play(native, raw_b, mode_idx)
        if snaps_a != snaps_b:
            all_match_a_b = False
        backend_hashes[mode_name] = hashlib.sha256(snaps_a).hexdigest()
    unique_hashes = set(backend_hashes.values())
    return {
        "backend_mask": mask,
        "backends_checked": list(backend_hashes.keys()),
        "dul1_sha256_by_backend": backend_hashes,
        "cross_recording_dul1_equal": all_match_a_b,
        "cross_backend_dul1_equal": len(unique_hashes) == 1,
        "dul1_sha256": next(iter(unique_hashes)) if len(unique_hashes) == 1 else None,
    }


def record_twice_and_verify(
    repo_root: Path,
    library_path: Path,
    expected_dul1_sha256: str = GOLDEN_DUL1_600_SHA256,
) -> dict:
    _ensure_repo_tool_paths(repo_root)
    from zenith_physics_duel import configure
    from zenith_physics_replay import setup

    native = ct.CDLL(str(library_path.resolve(strict=True)))
    configure(native)
    setup(native)
    owners, frames = build_golden_600_input_frames(repo_root)
    raw_a = _record_single_dlr1(native, owners, frames, DLR1_MAX_TICKS)
    raw_b = _record_single_dlr1(native, owners, frames, DLR1_MAX_TICKS)
    comparison = compare_dlr1_recordings(raw_a, raw_b)
    playback = _decode_dlr1_across_backends(native, raw_a, raw_b)
    golden_match = (
        playback["cross_recording_dul1_equal"]
        and playback["cross_backend_dul1_equal"]
        and playback["dul1_sha256"] == expected_dul1_sha256
    )
    playback["expected_golden_dul1_sha256"] = expected_dul1_sha256
    playback["golden_dul1_match"] = golden_match
    return {"comparison": comparison, "playback": playback}


def build_gate_report(comparison: dict, static_scan: dict, playback: dict | None = None) -> dict:
    golden_ok = True if playback is None else bool(playback["golden_dul1_match"])
    frame_determinism_passed = bool(comparison["deterministic_payload_match"]) and golden_ok
    red_light = bool(comparison["wallclock_pollution_detected"]) or bool(static_scan["static_leak_detected"])
    diagnostics: list[str] = []
    if not frame_determinism_passed:
        diagnostics.append("FAIL_DLR1_DETERMINISM_MISMATCH")
    if red_light:
        diagnostics.append(RED_LIGHT_CODE)
    if not frame_determinism_passed:
        gate_status = "FAIL_DETERMINISM"
    elif red_light:
        gate_status = RED_LIGHT_CODE
    else:
        gate_status = "PASS"
    return {
        "gate": "physics_replay_determinism_gate",
        "gate_status": gate_status,
        "frame_determinism_passed": frame_determinism_passed,
        "raw_wallclock_pollution_red_light": red_light,
        "diagnostics": diagnostics,
        "red_light_breakdown": {
            "static_leak_detected": bool(static_scan["static_leak_detected"]),
            "dynamic_wallclock_drift": bool(comparison["dynamic_wallclock_drift"]),
            "nonzero_wallclock_detected": bool(comparison["nonzero_wallclock_detected"]),
        },
        "comparison": comparison,
        "static_scan": static_scan,
        "playback": playback,
    }


def evaluate_gate(repo_root: Path, library_path: Path | None = None) -> dict:
    static_scan = scan_wallclock_leak_sources(repo_root)
    if library_path is not None:
        dynamic = record_twice_and_verify(repo_root, library_path)
    else:
        with tempfile.TemporaryDirectory(prefix="dlr1_gate_build_") as temp_dir:
            built_lib = compile_physics_library(repo_root, Path(temp_dir))
            dynamic = record_twice_and_verify(repo_root, built_lib)
    return build_gate_report(dynamic["comparison"], static_scan, dynamic["playback"])


def compute_exit_code(report: dict, fail_on_red_light: bool = True) -> int:
    if not report["frame_determinism_passed"]:
        return 2
    if report["raw_wallclock_pollution_red_light"] and fail_on_red_light:
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="DLR1 canonical replay determinism & wallclock CRC32 leak release gate."
    )
    default_root = Path(__file__).resolve().parents[2]
    parser.add_argument("--repo-root", type=Path, default=default_root)
    parser.add_argument("--library", type=Path, default=None, help="Optional prebuilt physics .so path.")
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON report output path.")
    parser.add_argument(
        "--allow-red-light",
        action="store_true",
        help="Return 0 when frame determinism passes even if RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32 is active.",
    )
    args = parser.parse_args(argv)
    report = evaluate_gate(args.repo_root.resolve(), args.library.resolve() if args.library else None)
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output is not None:
        output_path = args.output.resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return compute_exit_code(report, fail_on_red_light=not args.allow_red_light)


if __name__ == "__main__":
    raise SystemExit(main())
