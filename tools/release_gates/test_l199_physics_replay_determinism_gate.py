# 【模块职责】L199 发布门禁纯合成与端到端回归单元测试，验证 DLR1 规范化比对、墙钟红灯拦截及 1 字节篡改失败。
# 【上游入口与下游输出】直接导入 physics_replay_determinism_gate，构造合法/篡改 DLR1 切片并运行原生双录回归校验。
# 【线程模型与不变量】单线程隔离测试，所有临时文件均写入 tempfile 外部目录；不修改仓库源码或任何物理头文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】python3 -m unittest -v tools/release_gates/test_l199_physics_replay_determinism_gate.py。
from __future__ import annotations

import binascii
from pathlib import Path
import struct
import sys
import tempfile
import unittest

GATE_DIR = Path(__file__).resolve().parent
REPO_ROOT = GATE_DIR.parents[1]
if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

import physics_replay_determinism_gate as gate


def build_synthetic_dlr1(
    *,
    last: int = 15,
    count: int = 5,
    wallclock_ns: list[int] | None = None,
    step_overrides: dict[int, tuple[int, int, int]] | None = None,
    anchor_byte_override: tuple[int, int] | None = None,
) -> bytes:
    anchor = last - count
    history = min(gate.DLR1_PREFIX, anchor + 1)
    base = ((anchor + 1 - history) // gate.DLR1_STRIDE) * gate.DLR1_STRIDE
    warm = anchor + 1 - history - base
    total_records = warm + count
    total_bytes = (
        gate.DLR1_HEADER_SIZE
        + history * gate.DUL1_FRAME_BYTES
        + total_records * gate.DLR1_RECORD_SIZE
    )
    buf = bytearray(total_bytes)
    gate.DLR1_HEADER.pack_into(buf, 0, gate.DLR1_MARKER, total_bytes, last, count, base, history, warm, 0)
    for idx in range(history):
        frame_start = gate.DLR1_HEADER_SIZE + idx * gate.DUL1_FRAME_BYTES
        buf[frame_start : frame_start + 4] = b"DUL1"
        struct.pack_into("<Q", buf, frame_start + 4, base + idx)
        buf[frame_start + 12 : frame_start + gate.DUL1_FRAME_BYTES] = bytes(
            (idx + offset) & 0xFF for offset in range(gate.DUL1_FRAME_BYTES - 12)
        )
    if anchor_byte_override is not None:
        rel_offset, value = anchor_byte_override
        buf[gate.DLR1_HEADER_SIZE + rel_offset] = value & 0xFF
    rec_base = gate.DLR1_HEADER_SIZE + history * gate.DUL1_FRAME_BYTES
    overrides = step_overrides or {}
    clocks = wallclock_ns if wallclock_ns is not None else [0] * total_records
    if len(clocks) != total_records:
        raise ValueError(f"expected {total_records} wallclock entries, got {len(clocks)}")
    for idx in range(total_records):
        left_word, right_word, frame_crc = overrides.get(
            idx, (0x1000 + idx, 0x2000 + idx, binascii.crc32(f"frame-{idx}".encode()) & 0xFFFFFFFF)
        )
        gate.DLR1_RECORD.pack_into(
            buf, rec_base + idx * gate.DLR1_RECORD_SIZE, left_word, right_word, frame_crc, clocks[idx]
        )
    struct.pack_into("<I", buf, 28, gate.compute_dlr1_crc32(buf))
    return bytes(buf)


def _clean_static_scan() -> dict:
    return {
        "static_leak_detected": False,
        "recorder_file": "zenith/physics/duel_recorder.hpp",
        "packet_file": "zenith/physics/duel_packet.hpp",
        "evidence": {},
        "diagnostic_code": None,
    }


class TestPhysicsReplayDeterminismGate(unittest.TestCase):
    def test_wallclock_only_diff_passes_canonical_and_triggers_red_light(self) -> None:
        raw_a = build_synthetic_dlr1(wallclock_ns=[1100, 1200, 1300, 1400, 1500, 1600])
        raw_b = build_synthetic_dlr1(wallclock_ns=[9100, 9200, 9300, 9400, 9500, 9600])
        self.assertNotEqual(raw_a, raw_b)
        comparison = gate.compare_dlr1_recordings(raw_a, raw_b)
        self.assertTrue(comparison["deterministic_payload_match"])
        self.assertTrue(comparison["canonical_bytes_equal"])
        self.assertTrue(comparison["canonical_crc32_equal"])
        self.assertTrue(comparison["raw_bytes_differ"])
        self.assertTrue(comparison["raw_crc32_differ"])
        self.assertTrue(comparison["dynamic_wallclock_drift"])
        self.assertTrue(comparison["wallclock_pollution_detected"])
        report = gate.build_gate_report(comparison, _clean_static_scan())
        self.assertTrue(report["frame_determinism_passed"])
        self.assertTrue(report["raw_wallclock_pollution_red_light"])
        self.assertEqual(report["gate_status"], gate.RED_LIGHT_CODE)
        self.assertIn(gate.RED_LIGHT_CODE, report["diagnostics"])
        self.assertEqual(gate.compute_exit_code(report, fail_on_red_light=True), 1)
        self.assertEqual(gate.compute_exit_code(report, fail_on_red_light=False), 0)

    def test_identical_nonzero_wallclock_still_triggers_red_light(self) -> None:
        same_clocks = [420, 421, 422, 423, 424, 425]
        raw_a = build_synthetic_dlr1(wallclock_ns=same_clocks)
        raw_b = build_synthetic_dlr1(wallclock_ns=same_clocks)
        comparison = gate.compare_dlr1_recordings(raw_a, raw_b)
        self.assertTrue(comparison["deterministic_payload_match"])
        self.assertFalse(comparison["raw_bytes_differ"])
        self.assertFalse(comparison["dynamic_wallclock_drift"])
        self.assertTrue(comparison["nonzero_wallclock_detected"])
        self.assertTrue(comparison["wallclock_pollution_detected"])
        report = gate.build_gate_report(comparison, _clean_static_scan())
        self.assertTrue(report["frame_determinism_passed"])
        self.assertTrue(report["raw_wallclock_pollution_red_light"])
        self.assertIn(gate.RED_LIGHT_CODE, report["diagnostics"])

    def test_clean_zero_wallclock_control_passes_without_red_light(self) -> None:
        raw_a = build_synthetic_dlr1(wallclock_ns=[0] * 6)
        raw_b = build_synthetic_dlr1(wallclock_ns=[0] * 6)
        comparison = gate.compare_dlr1_recordings(raw_a, raw_b)
        self.assertTrue(comparison["deterministic_payload_match"])
        self.assertFalse(comparison["wallclock_pollution_detected"])
        report = gate.build_gate_report(comparison, _clean_static_scan())
        self.assertTrue(report["frame_determinism_passed"])
        self.assertFalse(report["raw_wallclock_pollution_red_light"])
        self.assertEqual(report["gate_status"], "PASS")
        self.assertEqual(report["diagnostics"], [])
        self.assertEqual(gate.compute_exit_code(report, fail_on_red_light=True), 0)

    def test_one_byte_tamper_in_step_deterministic_bytes_fails_immediately(self) -> None:
        baseline = build_synthetic_dlr1(wallclock_ns=[100, 200, 300, 400, 500, 600])
        tamper_cases = [
            ("left_input", {2: (0x1002 ^ 0x01, 0x2002, binascii.crc32(b"frame-2") & 0xFFFFFFFF)}),
            ("right_input", {2: (0x1002, 0x2002 ^ 0x01, binascii.crc32(b"frame-2") & 0xFFFFFFFF)}),
            ("frame_crc", {2: (0x1002, 0x2002, (binascii.crc32(b"frame-2") & 0xFFFFFFFF) ^ 0x01)}),
        ]
        for label, overrides in tamper_cases:
            with self.subTest(field=label):
                tampered = build_synthetic_dlr1(
                    wallclock_ns=[100, 200, 300, 400, 500, 600], step_overrides=overrides
                )
                comparison = gate.compare_dlr1_recordings(baseline, tampered)
                self.assertFalse(comparison["deterministic_payload_match"])
                self.assertFalse(comparison["canonical_bytes_equal"])
                self.assertIsNotNone(comparison["first_canonical_diff"])
                self.assertTrue(comparison["first_canonical_diff"]["region"].startswith("step_record[2]+"))
                report = gate.build_gate_report(comparison, _clean_static_scan())
                self.assertFalse(report["frame_determinism_passed"])
                self.assertEqual(report["gate_status"], "FAIL_DETERMINISM")
                self.assertEqual(gate.compute_exit_code(report, fail_on_red_light=False), 2)

    def test_one_byte_tamper_in_anchor_frame_fails_immediately(self) -> None:
        baseline = build_synthetic_dlr1(wallclock_ns=[0] * 6)
        tampered = build_synthetic_dlr1(wallclock_ns=[0] * 6, anchor_byte_override=(20, 0xFF))
        comparison = gate.compare_dlr1_recordings(baseline, tampered)
        self.assertFalse(comparison["deterministic_payload_match"])
        self.assertIsNotNone(comparison["first_canonical_diff"])
        self.assertEqual(comparison["first_canonical_diff"]["region"], "anchor_frame[0]+20")
        report = gate.build_gate_report(comparison, _clean_static_scan())
        self.assertFalse(report["frame_determinism_passed"])
        self.assertEqual(gate.compute_exit_code(report), 2)

    def test_corrupted_outer_crc_or_header_rejected(self) -> None:
        valid = bytearray(build_synthetic_dlr1(wallclock_ns=[10] * 6))
        valid[-1] ^= 0x01
        with self.assertRaises(ValueError):
            gate.parse_and_canonicalize_dlr1(bytes(valid))
        bad_magic = bytearray(build_synthetic_dlr1(wallclock_ns=[10] * 6))
        bad_magic[0:4] = b"DLR2"
        struct.pack_into("<I", bad_magic, 28, gate.compute_dlr1_crc32(bad_magic))
        with self.assertRaises(ValueError):
            gate.parse_and_canonicalize_dlr1(bytes(bad_magic))

    def test_static_scanner_detects_real_repo_and_clears_clean_headers(self) -> None:
        real_scan = gate.scan_wallclock_leak_sources(REPO_ROOT)
        self.assertTrue(real_scan["static_leak_detected"])
        self.assertEqual(real_scan["diagnostic_code"], gate.RED_LIGHT_CODE)
        self.assertTrue(real_scan["evidence"]["wallclock_sample_lines"])
        self.assertTrue(real_scan["evidence"]["checksum_full_payload_lines"])
        with tempfile.TemporaryDirectory(prefix="dlr1_clean_headers_") as tmp_dir:
            root = Path(tmp_dir)
            physics_dir = root / "zenith" / "physics"
            physics_dir.mkdir(parents=True)
            (physics_dir / "duel_recorder.hpp").write_text(
                "// deterministic recorder without wallclock\nstore(buffer.data(), word);\n",
                encoding="utf-8",
            )
            (physics_dir / "duel_packet.hpp").write_text(
                "// deterministic packet\nWord32 checksum(const Byte *src) const { return 0; }\n",
                encoding="utf-8",
            )
            clean_scan = gate.scan_wallclock_leak_sources(root)
            self.assertFalse(clean_scan["static_leak_detected"])
            self.assertIsNone(clean_scan["diagnostic_code"])

    def test_live_native_dual_recording_matches_golden_dul1_and_raises_red_light(self) -> None:
        report = gate.evaluate_gate(REPO_ROOT)
        self.assertTrue(report["frame_determinism_passed"])
        self.assertTrue(report["comparison"]["deterministic_payload_match"])
        self.assertEqual(
            report["playback"]["dul1_sha256"],
            gate.GOLDEN_DUL1_600_SHA256,
        )
        self.assertTrue(report["playback"]["golden_dul1_match"])
        self.assertTrue(report["raw_wallclock_pollution_red_light"])
        self.assertEqual(report["gate_status"], gate.RED_LIGHT_CODE)
        self.assertIn(gate.RED_LIGHT_CODE, report["diagnostics"])
        self.assertEqual(gate.compute_exit_code(report, fail_on_red_light=True), 1)


if __name__ == "__main__":
    unittest.main()
