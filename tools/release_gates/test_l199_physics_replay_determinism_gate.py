# 【模块职责】验证 L199 物理回放确定性与跨 OS 启动器/权限/换行契约门禁的正反例。
# 【上游入口与下游输出】通过 unittest 或 pytest 运行，在临时沙箱内执行故障注入与负对照断言。
# 【线程模型与不变量】所有负对照夹具均隔离在 TemporaryDirectory 内，严禁改动工作区文件或 Git 索引。
# 【安全修改指南（供人类与轻量 AI 阅读）】python3 -m unittest tools/release_gates/test_l199_physics_replay_determinism_gate.py -v。
from __future__ import annotations

import hashlib
import os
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


def _write_clean_sandbox(root: Path) -> None:
    (root / "engine_physics_next").mkdir(parents=True)
    (root / "zenith" / "physics").mkdir(parents=True)
    (root / "tools" / "zenith_physics_tests").mkdir(parents=True)
    (root / "kritika_test").mkdir(parents=True)
    (root / "cross_platform_runtimes" / "linux").mkdir(parents=True)
    (root / "cross_platform_runtimes" / "macos").mkdir(parents=True)

    (root / "engine_physics_next" / "Makefile").write_text(
        "CXXFLAGS = -O3 -std=c++20 -ffp-contract=off -fno-fast-math -fno-associative-math\n",
        encoding="utf-8",
    )
    (root / "zenith" / "physics" / "duel_packet.hpp").write_text(
        "constexpr unsigned header = 32;\nconstexpr unsigned marker = 0x31524c44;\n"
        "constexpr unsigned frame = 0x314c5544;\n",
        encoding="utf-8",
    )
    (root / "zenith" / "physics" / "arena_frame.hpp").write_text(
        "constexpr unsigned frameBytes = 304;\n", encoding="utf-8",
    )
    (root / "tools" / "zenith_physics_tests" / "PracticeRecordingOracle.java").write_text(
        "// ByteOrder.LITTLE_ENDIAN\n", encoding="utf-8",
    )
    cfg_hashes = {}
    for name in ("systemconfig.xml", "WorldList.xml", "PatchConfig.ini"):
        payload = f"<cfg name='{name}'/>\n".encode("utf-8")
        (root / "kritika_test" / name).write_bytes(payload)
        cfg_hashes[name] = hashlib.sha256(payload).hexdigest()
    (root / "cross_platform_runtimes" / "linux" / "linux_play.py").write_text(
        "FILES = {\n"
        f'    "systemconfig.xml": "{cfg_hashes["systemconfig.xml"]}",\n'
        f'    "WorldList.xml": "{cfg_hashes["WorldList.xml"]}",\n'
        f'    "PatchConfig.ini": "{cfg_hashes["PatchConfig.ini"]}",\n'
        "}\n",
        encoding="utf-8",
    )
    (root / "cross_platform_runtimes" / "macos" / "macos_host.py").write_text(
        'runner = ("whisky", "/Applications/Whisky.app/Contents/Resources/WhiskyCmd")\n'
        'arch_env = "win64" if macos_major >= 11 else "win32"\n'
        'exe_path = game_root / "JFZR.exe"\n'
        'cmd = [runner[1], "run", str(exe_path), "--config", "systemconfig.xml"]\n',
        encoding="utf-8",
    )
    sh_path = root / "cross_platform_runtimes" / "macos" / "kritika-macos-play.sh"
    sh_path.write_bytes(
        b"#!/usr/bin/env bash\numask 077\npython3 -I -B macos_host.py\n# check runner_kind\n"
    )
    os.chmod(sh_path, 0o755)
    (root / ".gitattributes").write_text("*.py text eol=lf\n*.sh text eol=lf\n", encoding="utf-8")


class TestL199PhysicsReplayDeterminismGate(unittest.TestCase):
    def test_real_repo_core_physics_and_replay_pass(self):
        report = gate.run_gate(REPO_ROOT, strict=False, repeats=10, workers=2)
        self.assertEqual(report["core_status"], "PASS")
        self.assertEqual(report["overall_status"], "PASS")
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(report["cross_os_status"], "FAIL")

        static_scan = report["physics_static_scan"]
        self.assertEqual(static_scan["status"], "PASS")
        self.assertGreaterEqual(static_scan["build_files_scanned"], 1)
        self.assertGreaterEqual(static_scan["source_files_scanned"], 1)

        replay = report["replay_determinism"]
        self.assertEqual(replay["status"], "PASS")
        self.assertTrue(replay["all_runs_identical"])
        self.assertEqual(replay["observed_sha256"], gate.GOLDEN_REPLAY_SHA256)
        clip = replay["clip_verification"]
        self.assertEqual(clip["dul1_magic"], "0x314c5544")
        self.assertEqual(clip["dul1_frame_bytes"], 304)
        self.assertEqual(clip["dlr1_magic"], "0x31524c44")
        self.assertEqual(clip["dlr1_header_bytes"], 32)
        self.assertEqual(clip["ticks"], 600)

    def test_real_repo_detects_all_four_cross_os_defects(self):
        report = gate.run_gate(REPO_ROOT, strict=False, repeats=2, workers=1)
        cross_os = report["cross_os_launcher_audit"]
        linux_findings = cross_os["linux_config_hashes"]["findings"]
        self.assertEqual(len(linux_findings), 1)
        self.assertEqual(linux_findings[0]["code"], "LINUX_CONFIG_HASH_DRIFT")
        self.assertEqual(linux_findings[0]["config_file"], "PatchConfig.ini")
        self.assertEqual(linux_findings[0]["line"], 24)
        self.assertTrue(linux_findings[0]["expected_sha256"].startswith("4000ac49"))
        self.assertTrue(linux_findings[0]["actual_sha256"].startswith("7875f603"))

        macos_codes = {f["code"] for f in cross_os["macos_launcher"]["findings"]}
        self.assertTrue({
            "MACOS_INVALID_EXE_PATH",
            "MACOS_WHISKY_MISSING_RUN_SUBCOMMAND",
            "MACOS_MISSING_CONFIG_ARG",
            "MACOS_WINEARCH_WIN32_ON_MODERN_MACOS",
            "MACOS_DRY_RUN_UNGUARDED",
            "MACOS_SHELL_MISSING_PYTHON_ISOLATION",
            "MACOS_SHELL_MISSING_UMASK_077",
        }.issubset(macos_codes))

        shell_audit = cross_os["shell_and_gitattributes"]
        self.assertEqual(shell_audit["sh_eol_status"], "PASS")
        self.assertEqual(shell_audit["sh_pure_lf"], 5)
        self.assertEqual(shell_audit["sh_total"], 5)
        non_exec_paths = {f["path"] for f in shell_audit["findings"] if f["code"] == "SHELL_NOT_EXECUTABLE"}
        self.assertEqual(non_exec_paths, {
            "cross_platform_runtimes/linux/kritika-linux-practice.sh",
            "cross_platform_runtimes/macos/kritika-macos-play.sh",
            "engine_physics_next/showcase.sh",
        })
        self.assertFalse(shell_audit["gitattributes_has_sh_lf"])
        self.assertIn("GITATTRIBUTES_MISSING_SH_LF", {f["code"] for f in shell_audit["findings"]})

    def test_real_repo_strict_mode_returns_nonzero_exit(self):
        rc = gate.main(["--repo", str(REPO_ROOT), "--strict", "--repeats", "2", "--workers", "1"])
        self.assertEqual(rc, 1)

    def test_clean_sandbox_passes_strict_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_clean_sandbox(root)
            report = gate.run_gate(root, strict=True, repeats=2, workers=1)
            self.assertEqual(report["overall_status"], "PASS")
            self.assertEqual(report["cross_os_status"], "PASS")
            self.assertEqual(report["exit_code"], 0)

    def test_fault_injection_fast_math_blocks_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_clean_sandbox(root)
            (root / "engine_physics_next" / "Makefile").write_text(
                "CXXFLAGS = -O3 -ffast-math\n", encoding="utf-8",
            )
            report = gate.run_gate(root, strict=True, repeats=1, workers=1)
            self.assertEqual(report["core_status"], "FAIL")
            self.assertEqual(report["exit_code"], 1)
            codes = {f["code"] for f in report["physics_static_scan"]["findings"]}
            self.assertIn("PHYSICS_FORBIDDEN_FAST_MATH", codes)

    def test_fault_injection_unordered_hashset_blocks_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_clean_sandbox(root)
            (root / "zenith" / "physics" / "bad_sim.hpp").write_text(
                "#include <unordered_set>\nstd::unordered_set<int> ids;\n// Java HashSet check\nHashSet<Integer> s;\n",
                encoding="utf-8",
            )
            report = gate.run_gate(root, strict=True, repeats=1, workers=1)
            self.assertEqual(report["core_status"], "FAIL")
            self.assertEqual(report["exit_code"], 1)
            codes = {f["code"] for f in report["physics_static_scan"]["findings"]}
            self.assertIn("PHYSICS_UNORDERED_CONTAINER", codes)

    def test_fault_injection_gt_1_ulp_drift_blocks_gate(self):
        result = gate.run_replay_determinism(repeats=2, workers=1, ulp_offset=2)
        self.assertEqual(result["status"], "FAIL")
        self.assertNotEqual(result["observed_sha256"], gate.GOLDEN_REPLAY_SHA256)
        codes = {f["code"] for f in result["findings"]}
        self.assertIn("PHYSICS_REPLAY_ULP_DRIFT", codes)

    def test_sandbox_cross_os_negative_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_clean_sandbox(root)
            (root / "kritika_test" / "PatchConfig.ini").write_bytes(b"drifted-content\n")
            sh_path = root / "cross_platform_runtimes" / "macos" / "kritika-macos-play.sh"
            sh_path.write_bytes(b"\xef\xbb\xbf#!/usr/bin/env bash\r\numask 077\r\npython3 -I -B macos_host.py\r\n# runner_kind\r\n")
            os.chmod(sh_path, 0o644)
            (root / ".gitattributes").write_text("*.py text eol=lf\n", encoding="utf-8")

            report = gate.run_gate(root, strict=True, repeats=1, workers=1)
            self.assertEqual(report["exit_code"], 1)
            cross = report["cross_os_launcher_audit"]
            linux_codes = {f["code"] for f in cross["linux_config_hashes"]["findings"]}
            shell_codes = {f["code"] for f in cross["shell_and_gitattributes"]["findings"]}
            self.assertIn("LINUX_CONFIG_HASH_DRIFT", linux_codes)
            self.assertTrue({
                "SHELL_NOT_EXECUTABLE",
                "SHELL_UTF8_BOM",
                "SHELL_CRLF_LINE_ENDINGS",
                "GITATTRIBUTES_MISSING_SH_LF",
            }.issubset(shell_codes))

    def test_dlr1_corruption_and_bad_magic_rejected(self):
        _, clip = gate.simulate_duel_600(ulp_offset=0)
        corrupted_crc = bytearray(clip)
        corrupted_crc[-1] ^= 0xFF
        with self.assertRaisesRegex(ValueError, "CRC32"):
            gate.verify_dlr1_clip(bytes(corrupted_crc))

        bad_magic = bytearray(clip)
        struct.pack_into("<I", bad_magic, 0, 0xDEADBEEF)
        with self.assertRaisesRegex(ValueError, "magic"):
            gate.verify_dlr1_clip(bytes(bad_magic))


if __name__ == "__main__":
    unittest.main()
