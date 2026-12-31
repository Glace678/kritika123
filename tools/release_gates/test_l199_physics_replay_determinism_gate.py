# 【模块职责】L199 独立发布门禁单测与回归套件：验证 DLR1 规范化、墙钟红灯拦截与 1 字节篡改失败。
# 【上游入口与下游输出】直接导入同目录 physics_replay_determinism_gate.py，运行纯合成用例与原生回放回归。
# 【线程模型与不变量】单进程纯内存合成测试与临时目录原生库回归；绝不修改仓内任何已有文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】执行 python3 -m unittest discover -s tools/release_gates -p 'test_l199_*.py' -v。
from __future__ import annotations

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
    last: int = 12,
    count: int = 4,
    wallclocks: list[int] | None = None,
    anchor_seed: int = 0x11,
) -> bytes:
    anchor = last - count
    history = min(gate.DLR1_PREFIX, anchor + 1)
    base = (anchor + 1 - history) // gate.DLR1_STRIDE * gate.DLR1_STRIDE
    warm = anchor + 1 - history - base
    total_steps = warm + count
    total_bytes = gate.DLR1_HEADER_BYTES + history * gate.DUL1_FRAME_BYTES + total_steps * gate.DLR1_RECORD_BYTES
    buf = bytearray(total_bytes)
    struct.pack_into("<7I", buf, 0, gate.DLR1_MAGIC, total_bytes, last, count, base, history, warm)
    anchor_len = history * gate.DUL1_FRAME_BYTES
    for idx in range(anchor_len):
        buf[gate.DLR1_HEADER_BYTES + idx] = (anchor_seed + idx * 7) & 0xFF
    steps_start = gate.DLR1_HEADER_BYTES + anchor_len
    clocks = wallclocks if wallclocks is not None else [0] * total_steps
    if len(clocks) != total_steps:
        raise ValueError("wallclocks length mismatch")
    for idx, elapsed_ns in enumerate(clocks):
        rec_off = steps_start + idx * gate.DLR1_RECORD_BYTES
        left_word = 0x00100001 + idx
        right_word = 0x00200002 + idx
        state_crc = (0xA5A50000 + idx * 13) & 0xFFFFFFFF
        gate.STEP_STRUCT.pack_into(buf, rec_off, left_word, right_word, state_crc, elapsed_ns)
    crc = gate.compute_dlr1_crc32(buf)
    struct.pack_into("<I", buf, 28, crc)
    return bytes(buf)


def reseal_dlr1(buf: bytearray) -> bytes:
    struct.pack_into("<I", buf, 28, gate.compute_dlr1_crc32(buf))
    return bytes(buf)


class TestSyntheticDlr1DeterminismGate(unittest.TestCase):
    def test_wallclock_only_drift_passes_canonical_and_triggers_red_light(self) -> None:
        clip_a = build_synthetic_dlr1(last=12, count=4, wallclocks=[1200, 1300, 1400, 1500])
        clip_b = build_synthetic_dlr1(last=12, count=4, wallclocks=[9900, 8800, 7700, 6600])
        res = gate.compare_dlr1_recordings(clip_a, clip_b)
        self.assertTrue(res["frame_determinism_passed"])
        self.assertTrue(res["canonical_bytes_match"])
        self.assertTrue(res["canonical_crc32_match"])
        self.assertEqual(res["canonical_sha256_a"], res["canonical_sha256_b"])
        self.assertTrue(res["raw_bytes_differ"])
        self.assertTrue(res["raw_crc32_differ"])
        self.assertTrue(res["raw_byte_wallclock_contaminated"])
        self.assertIn(gate.RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32, res["diagnostics"])

    def test_identical_nonzero_wallclock_still_triggers_red_light(self) -> None:
        clip_a = build_synthetic_dlr1(last=12, count=4, wallclocks=[420, 420, 420, 420])
        clip_b = build_synthetic_dlr1(last=12, count=4, wallclocks=[420, 420, 420, 420])
        res = gate.compare_dlr1_recordings(clip_a, clip_b)
        self.assertTrue(res["frame_determinism_passed"])
        self.assertFalse(res["raw_bytes_differ"])
        self.assertFalse(res["raw_crc32_differ"])
        self.assertTrue(res["raw_byte_wallclock_contaminated"])
        self.assertIn(gate.RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32, res["diagnostics"])

    def test_zeroed_wallclock_passes_cleanly_without_red_light(self) -> None:
        clip_a = build_synthetic_dlr1(last=12, count=4, wallclocks=[0, 0, 0, 0])
        clip_b = build_synthetic_dlr1(last=12, count=4, wallclocks=[0, 0, 0, 0])
        res = gate.compare_dlr1_recordings(clip_a, clip_b)
        self.assertTrue(res["frame_determinism_passed"])
        self.assertFalse(res["raw_byte_wallclock_contaminated"])
        self.assertEqual(res["diagnostics"], [])

    def test_one_byte_tamper_in_step_deterministic_fields_fails_immediately(self) -> None:
        base_clip = build_synthetic_dlr1(last=12, count=4, wallclocks=[100, 200, 300, 400])
        parsed = gate.parse_and_canonicalize_dlr1(base_clip)
        steps_start = gate.DLR1_HEADER_BYTES + parsed.history * gate.DUL1_FRAME_BYTES
        for rel_offset in (0, 3, 4, 7, 8, 11):
            tampered = bytearray(base_clip)
            tampered[steps_start + rel_offset] ^= 0x01
            res = gate.compare_dlr1_recordings(base_clip, reseal_dlr1(tampered))
            self.assertFalse(res["frame_determinism_passed"], f"tamper at +{rel_offset} must fail")
            self.assertEqual(res["mismatch_region"], "step_record_deterministic_fields")
            self.assertEqual(res["mismatch_offset"], steps_start + rel_offset)

    def test_one_byte_tamper_in_anchor_states_fails_immediately(self) -> None:
        base_clip = build_synthetic_dlr1(last=12, count=4, wallclocks=[100, 200, 300, 400])
        tampered = bytearray(base_clip)
        tamper_pos = gate.DLR1_HEADER_BYTES + 17
        tampered[tamper_pos] ^= 0x80
        res = gate.compare_dlr1_recordings(base_clip, reseal_dlr1(tampered))
        self.assertFalse(res["frame_determinism_passed"])
        self.assertEqual(res["mismatch_region"], "anchor_states")
        self.assertEqual(res["mismatch_offset"], tamper_pos)

    def test_invalid_raw_crc32_and_malformed_header_rejected(self) -> None:
        valid = build_synthetic_dlr1(last=12, count=4, wallclocks=[1, 2, 3, 4])
        bad_crc = bytearray(valid)
        bad_crc[-1] ^= 0x01
        with self.assertRaises(ValueError):
            gate.parse_and_canonicalize_dlr1(bytes(bad_crc))
        bad_magic = bytearray(valid)
        struct.pack_into("<I", bad_magic, 0, 0x32524C44)
        with self.assertRaises(ValueError):
            gate.parse_and_canonicalize_dlr1(reseal_dlr1(bad_magic))
        with self.assertRaises(ValueError):
            gate.parse_and_canonicalize_dlr1(valid[:-1])


class TestStaticAuditAndLiveRegression(unittest.TestCase):
    def test_static_audit_detects_real_repo_wallclock_leak(self) -> None:
        audit = gate.audit_wallclock_sources(REPO_ROOT)
        self.assertTrue(audit["wallclock_leak_detected"])
        self.assertIn(gate.RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32, audit["diagnostics"])
        self.assertTrue(audit["clock_source_lines"])
        self.assertTrue(audit["wallclock_write_lines"])
        self.assertTrue(audit["checksum_full_payload_lines"])
        self.assertTrue(audit["seal_crc32_lines"])

    def test_static_audit_clean_mock_sources_no_red_light(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            phys = root / "zenith/physics"
            phys.mkdir(parents=True)
            (phys / "duel_recorder.hpp").write_text("// deterministic recorder without wallclock\n", encoding="utf-8")
            (phys / "duel_packet.hpp").write_text("// canonical checksum\n", encoding="utf-8")
            audit = gate.audit_wallclock_sources(root)
            self.assertFalse(audit["wallclock_leak_detected"])
            self.assertEqual(audit["diagnostics"], [])

    def test_live_gate_600_frame_determinism_and_wallclock_red_light(self) -> None:
        report = gate.run_live_gate(REPO_ROOT)
        self.assertTrue(report["frame_determinism_passed"])
        self.assertTrue(report["dynamic_comparison"]["canonical_bytes_match"])
        self.assertTrue(report["dynamic_comparison"]["canonical_crc32_match"])
        self.assertTrue(report["replay_verification"]["dul1_golden_match"])
        for digest in report["replay_verification"]["decoded_dul1_sha256_by_backend"].values():
            self.assertEqual(digest, gate.GOLDEN_DUL1_600_SHA256)
        self.assertTrue(report["raw_byte_wallclock_contaminated"])
        self.assertIn(gate.RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32, report["diagnostics"])

    def test_cli_exit_codes_for_red_light_and_allow_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            rc_strict = gate.main(["--repo-root", str(REPO_ROOT), "--output", str(out_dir)])
            self.assertEqual(rc_strict, gate.EXIT_WALLCLOCK_RED_LIGHT)
            self.assertTrue((out_dir / "dlr1_replay_determinism_report.json").is_file())
            rc_allow = gate.main(["--repo-root", str(REPO_ROOT), "--allow-wallclock-red-light"])
            self.assertEqual(rc_allow, gate.EXIT_CLEAN_PASS)


if __name__ == "__main__":
    unittest.main()
