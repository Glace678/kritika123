# 【模块职责】Loop L199 统一物理与录像确定性发布门禁的专属单元测试与故障注入回归套件。
# 【上游入口与下游输出】通过 unittest 或 pytest 运行，覆盖静态 39 项基线、600 帧 10 次回放、3 类红灯注入、主干探针、DLR1 与跨 OS 契约。
# 【线程模型与不变量】全程无 GPU、只读真实仓库、所有合成夹具隔离于 TemporaryDirectory，确保零工作树污染且总耗时 < 5 秒。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅增补不削弱断言；修改门禁后执行 python3 -m unittest -v tools/release_gates/test_l199_physics_replay_determinism_gate.py。
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = Path(__file__).resolve().parent / "physics_replay_determinism_gate.py"
SERVER_ROOT = REPO_ROOT.parent / "kritika_zero"


def _load_gate_module():
    spec = importlib.util.spec_from_file_location("l199_unified_gate", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["l199_unified_gate"] = mod
    spec.loader.exec_module(mod)
    return mod


gate = _load_gate_module()


def _build_synthetic_dlr1(wallclock_ns_values: list[int], tamper_step_byte: bool = False) -> bytes:
    history = 1
    warm = 0
    count = len(wallclock_ns_values)
    total_bytes = gate.DLR1_HEADER_BYTES + history * gate.FRAME_BYTES + (count + warm) * gate.DLR1_RECORD_BYTES
    buf = bytearray(total_bytes)
    struct.pack_into("<7I", buf, 0, gate.DLR1_MAGIC, total_bytes, count, count, 0, history, warm)
    # Anchor frame with DUL1 magic
    struct.pack_into("<I", buf, gate.DLR1_HEADER_BYTES, gate.DUL1_MAGIC)
    rec_start = gate.DLR1_HEADER_BYTES + history * gate.FRAME_BYTES
    for idx, ns in enumerate(wallclock_ns_values):
        off = rec_start + idx * gate.DLR1_RECORD_BYTES
        left_in = (idx + 1) ^ (1 if (tamper_step_byte and idx == 0) else 0)
        struct.pack_into("<3IQ", buf, off, left_in, idx + 2, 0xA5A50000 + idx, ns)
    crc = zlib.crc32(buf[gate.DLR1_HEADER_BYTES:], zlib.crc32(buf[:28])) & 0xFFFFFFFF
    struct.pack_into("<I", buf, 28, crc)
    return bytes(buf)


def _create_clean_sandbox(root: Path) -> None:
    (root / "engine_physics_next").mkdir(parents=True)
    (root / "zenith/physics").mkdir(parents=True)
    (root / "tools/zenith_physics_tests").mkdir(parents=True)
    (root / "cross_platform_runtimes/linux").mkdir(parents=True)
    (root / "cross_platform_runtimes/macos").mkdir(parents=True)
    (root / "kritika_test").mkdir(parents=True)
    (root / "engine_physics_next/Makefile").write_text(
        "STRICT=-ffp-contract=off -fno-fast-math -fno-associative-math\nall:\n\tg++ $(STRICT) a.cpp\n",
        encoding="utf-8",
    )
    (root / "zenith/physics/sweep.hpp").write_text("inline double sweepOk(double x) { return x; }\n", encoding="utf-8")
    (root / "engine_physics_next/kpu_authored_scene_v1.cpp").write_text(
        "#include <type_traits>\nnamespace { int ok() { return 0; } }\n", encoding="utf-8"
    )
    (root / "tools/zenith_physics_tests/arena_check.py").write_text(
        'JAVA = ("DuelFrame", "DuelMotion", "DuelTimeline", "PracticeStyle")\n', encoding="utf-8"
    )
    (root / "zenith/physics/duel_packet.hpp").write_text(
        "constexpr unsigned m1 = 0x31524c44; constexpr unsigned m2 = 0x314c5544; void store(int);\n",
        encoding="utf-8",
    )
    (root / "zenith/physics/duel_recorder.hpp").write_text("void appendDeterministic() {}\n", encoding="utf-8")
    cfg = b"patch=1\n"
    (root / "kritika_test/PatchConfig.ini").write_bytes(cfg)
    sha = hashlib.sha256(cfg).hexdigest()
    (root / "cross_platform_runtimes/linux/linux_play.py").write_text(
        f'FILES = {{"PatchConfig.ini": "{sha}"}}\n', encoding="utf-8"
    )
    (root / "cross_platform_runtimes/macos/macos_host.py").write_text(
        'CMD = ["WhiskyCmd", "run", "--config", "systemconfig.xml"]\n', encoding="utf-8"
    )
    sh = root / "cross_platform_runtimes/macos/kritika-macos-play.sh"
    sh.write_bytes(b"#!/usr/bin/env bash\n# runner_kind guarded\nexit 0\n")
    os.chmod(sh, 0o755)
    (root / ".gitattributes").write_text("*.sh text eol=lf\n", encoding="utf-8")


class TestL199UnifiedPhysicsReplayDeterminismGate(unittest.TestCase):
    def test_01_clean_sandbox_passes_ratchet_and_strict(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_clean_") as td:
            root = Path(td)
            _create_clean_sandbox(root)
            for mode in ("ratchet", "strict"):
                rep = gate.evaluate_gate(root, server_repo=None, mode=mode, runs=2, skip_replay=False)
                self.assertTrue(rep["ok"], msg=f"mode={mode} failed: {rep}")
                self.assertEqual(rep["verdict"], "PASS")
                self.assertEqual(rep["subchecks"]["static_audit"]["total_findings"], 0)
                self.assertEqual(rep["subchecks"]["replay_determinism"]["python_sha256"], gate.GOLDEN_600_SHA256)
                self.assertEqual(rep["subchecks"]["trunk_health_probe"]["issue_count"], 0)
                self.assertTrue(rep["subchecks"]["dlr1_wallclock_audit"]["ok"])
                self.assertEqual(rep["subchecks"]["cross_os_contracts"]["issue_count"], 0)

    def test_02_real_repo_baseline_39_and_subcheck_diagnostics(self) -> None:
        srv = SERVER_ROOT if SERVER_ROOT.is_dir() else None
        st_ratchet = gate.run_static_audit(REPO_ROOT, server_repo=srv, mode="ratchet")
        st_strict = gate.run_static_audit(REPO_ROOT, server_repo=srv, mode="strict")
        if srv is not None:
            self.assertEqual(st_ratchet["total_findings"], 39)
            self.assertEqual(st_ratchet["blocking_count"], 0)
            self.assertEqual(st_ratchet["baseline_warning_count"], 39)
            self.assertTrue(st_ratchet["ok"])
            self.assertEqual(st_strict["blocking_count"], 39)
            self.assertFalse(st_strict["ok"])
        else:
            self.assertEqual(st_ratchet["total_findings"], 25)
            self.assertEqual(st_ratchet["blocking_count"], 0)
        trunk = gate.run_trunk_health_probe(REPO_ROOT, {"compiled": False, "reason": "unit"})
        trunk_ids = {i["rule_id"] for i in trunk["issues"]}
        self.assertEqual(trunk_ids, {
            "TRUNK_SWEEP_HPP_BROKEN",
            "TRUNK_AUTHORED_SCENE_BROKEN",
            "TRUNK_JAVA_ORACLE_MISSING_PRACTICE_STYLE",
        })
        dlr1 = gate.run_dlr1_wallclock_audit(REPO_ROOT, native_lib=None)
        self.assertIn("RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32", dlr1["diagnostics"])
        cross_os = gate.run_cross_os_audit(REPO_ROOT)
        os_ids = {i["rule_id"] for i in cross_os["issues"]}
        self.assertIn("LINUX_CONFIG_HASH_DRIFT", os_ids)
        self.assertIn("MACOS_INVALID_EXE_PATH", os_ids)
        self.assertIn("SHELL_MISSING_EXEC_BIT", os_ids)
        self.assertIn("GITATTRIBUTES_MISSING_SH_LF", os_ids)
        self.assertTrue(cross_os["shell_scripts"]["eol_lf_no_bom_ok"])

    def test_03_600_frame_10_run_replay_hits_frozen_golden_sha256(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_replay_") as td:
            rep = gate.run_replay_verification(
                REPO_ROOT, server_repo=None, runs=10, step_ulp_offset=0,
                native_lib=None, work_dir=Path(td),
            )
            self.assertTrue(rep["ok"])
            py_info = rep["kernels"]["python_ieee754"]
            self.assertEqual(py_info["runs"], 10)
            self.assertEqual(py_info["unique_digests"], 1)
            self.assertEqual(py_info["max_ulp_vs_ref"], 0)
            self.assertEqual(py_info["sha256"], gate.GOLDEN_600_SHA256)

    def test_04_three_fault_injections_100_percent_red_light(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_inj_") as td:
            base = Path(td)
            # 1. -ffast-math injection
            r1 = base / "r1"
            _create_clean_sandbox(r1)
            (r1 / "engine_physics_next/Makefile").write_text("all:\n\tg++ -ffast-math -ffp-contract=off a.cpp\n", encoding="utf-8")
            rc1 = gate.main(["--repo", str(r1), "--mode", "ratchet", "--skip-replay"])
            self.assertEqual(rc1, 1)
            # 2. HashSet/HashMap unordered iteration injection
            r2 = base / "r2"
            _create_clean_sandbox(r2)
            (r2 / "tools/zenith_physics_tests/Drift.java").write_text(
                "import java.util.*; class Drift { void run(List<Integer> o) { "
                "Map<Integer,Integer> m = new HashMap<>(); for (var k : m.keySet()) { o.add(k); } } }\n",
                encoding="utf-8",
            )
            rc2 = gate.main(["--repo", str(r2), "--mode", "ratchet", "--skip-replay"])
            self.assertEqual(rc2, 1)
            # 3. > 1 ULP step drift injection (+2 ULP)
            r3 = base / "r3"
            _create_clean_sandbox(r3)
            rc3 = gate.main(["--repo", str(r3), "--mode", "ratchet", "--runs", "1", "--inject-ulp-offset", "2"])
            self.assertEqual(rc3, 1)

    def test_05_cli_self_test_injections_and_json_out(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_cli_") as td:
            out_json = Path(td) / "self_test.json"
            proc = subprocess.run(
                [sys.executable, str(GATE_PATH), "--self-test-injections", "--json-out", str(out_json)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["blocked_count"], 3)
            self.assertEqual(payload["total_injections"], 3)

    def test_06_dlr1_wallclock_canonicalization_and_tamper_detection(self) -> None:
        clip_a = _build_synthetic_dlr1([11111, 22222, 33333])
        clip_b = _build_synthetic_dlr1([99999, 88888, 77777])
        cmp_wc = gate.compare_dlr1_recordings(clip_a, clip_b)
        self.assertTrue(cmp_wc["canonical_equal"])
        self.assertFalse(cmp_wc["raw_equal"])
        self.assertTrue(cmp_wc["wallclock_red_light"])

        clean_a = _build_synthetic_dlr1([0, 0, 0])
        clean_b = _build_synthetic_dlr1([0, 0, 0])
        cmp_clean = gate.compare_dlr1_recordings(clean_a, clean_b)
        self.assertTrue(cmp_clean["canonical_equal"])
        self.assertTrue(cmp_clean["raw_equal"])
        self.assertFalse(cmp_clean["wallclock_red_light"])

        tampered = _build_synthetic_dlr1([0, 0, 0], tamper_step_byte=True)
        cmp_tamper = gate.compare_dlr1_recordings(clean_a, tampered)
        self.assertFalse(cmp_tamper["canonical_equal"])

        bad_crc = bytearray(clean_a)
        bad_crc[28] ^= 0xFF
        with self.assertRaises(ValueError):
            gate.canonicalize_dlr1(bytes(bad_crc))

    def test_07_cli_exit_code_2_on_invalid_args_or_missing_repo(self) -> None:
        rc_missing = gate.main(["--repo", "/tmp/nonexistent_l199_repo_xyz_999"])
        self.assertEqual(rc_missing, 2)
        rc_runs = gate.main(["--repo", str(REPO_ROOT), "--runs", "0"])
        self.assertEqual(rc_runs, 2)
        proc = subprocess.run(
            [sys.executable, str(GATE_PATH), "--unknown-flag-xyz"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
