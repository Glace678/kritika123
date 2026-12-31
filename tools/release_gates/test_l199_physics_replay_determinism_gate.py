#!/usr/bin/env python3
# 【模块职责】L199 物理回放确定性与跨 OS 启动器/权限/换行契约门禁的回归与故障注入测试套件。
# 【上游入口与下游输出】支持 unittest 与 pytest 无 GPU 极速执行，验证真仓 4 类缺陷与 3 类红灯注入。
# 【线程模型与不变量】所有负对照与注入夹具仅在 tempfile.TemporaryDirectory() 构造，绝不触碰工作区。
# 【安全修改指南（供人类与轻量 AI 阅读）】保持全套测试 < 5s，禁止弱化黄金哈希或红灯阻断断言。

from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

GATES_DIR = Path(__file__).resolve().parent
REPO_ROOT = GATES_DIR.parents[1]
if str(GATES_DIR) not in sys.path:
    sys.path.insert(0, str(GATES_DIR))

import physics_replay_determinism_gate as gate  # noqa: E402


def _write_clean_sandbox(root: Path) -> None:
    kt = root / "kritika_test"
    kt.mkdir(parents=True)
    cfg_hashes = {}
    for name in ("systemconfig.xml", "WorldList.xml", "PatchConfig.ini"):
        payload = f"<{name}/>\n".encode("utf-8")
        (kt / name).write_bytes(payload)
        cfg_hashes[name] = hashlib.sha256(payload).hexdigest()
    lin = root / "cross_platform_runtimes/linux"
    lin.mkdir(parents=True)
    (lin / "linux_play.py").write_text(f"FILES = {cfg_hashes!r}\n", encoding="utf-8")
    mac = root / "cross_platform_runtimes/macos"
    mac.mkdir(parents=True)
    (mac / "macos_host.py").write_text(
        'exe = game_root / "JFZR.exe"\n'
        'cmd = ["WhiskyCmd", "run", str(exe), "--config", "systemconfig.xml"]\n'
        'winearch = "win64" if macos_major >= 11 else "win32"\n',
        encoding="utf-8",
    )
    sh = mac / "kritika-macos-play.sh"
    sh.write_bytes(
        b"#!/usr/bin/env bash\nset -euo pipefail\numask 077\n"
        b'PLAN="$(python3 -I -B macos_host.py)"\n'
        b'# KRITIKA_DRY_RUN=0 guards runner_kind == "dry-run"\n'
    )
    sh.chmod(0o755)
    (root / ".gitattributes").write_text("*.py text eol=lf\n*.sh text eol=lf\n", encoding="utf-8")
    eng = root / "engine_physics_next"
    eng.mkdir(parents=True)
    (eng / "Makefile").write_text("STRICT = -ffp-contract=off -fno-fast-math -fno-associative-math\n", encoding="utf-8")
    phy = root / "zenith/physics"
    phy.mkdir(parents=True)
    (phy / "arena_stub.hpp").write_text("// deterministic ordered vector only\n", encoding="utf-8")


class TestL199PhysicsReplayAndCrossOSGate(unittest.TestCase):
    def test_live_repo_detects_four_cross_os_defects_and_passes_core(self) -> None:
        report = gate.run_gate(REPO_ROOT, repeats=10)
        self.assertEqual(report["core_status"], "PASS")
        self.assertEqual(report["cross_os_status"], "FAIL")

        l199_static = report["l199_static"]
        self.assertEqual(l199_static["status"], "PASS")
        self.assertGreaterEqual(l199_static["build_files_scanned"], 7)
        self.assertGreaterEqual(l199_static["source_files_scanned"], 100)

        replay = report["l199_replay"]
        self.assertEqual(replay["status"], "PASS")
        self.assertEqual(replay["repeats"], 10)
        self.assertEqual(replay["sha256"], gate.GOLDEN_REPLAY_600_SHA256)

        endian = report["binary_endianness"]
        self.assertEqual(endian["status"], "PASS")
        self.assertEqual(endian["dul1_magic"], "0x314c5544")
        self.assertEqual(endian["dul1_bytes"], 304)
        self.assertEqual(endian["dlr1_magic"], "0x31524c44")
        self.assertEqual(endian["dlr1_header_bytes"], 32)
        self.assertTrue(endian["crc32_ok"])

        linux = report["linux_launcher_hashes"]
        self.assertEqual(linux["status"], "FAIL")
        self.assertEqual([f["code"] for f in linux["findings"]], ["LINUX_PINNED_HASH_DRIFT"])
        self.assertEqual(linux["findings"][0]["line"], 24)
        self.assertTrue(linux["findings"][0]["expected"].startswith("4000ac49"))
        self.assertTrue(linux["findings"][0]["actual"].startswith("7875f603"))

        mac_codes = {f["code"] for f in report["macos_launcher"]["findings"]}
        self.assertTrue({
            "MACOS_INVALID_EXE_PATH",
            "MACOS_WHISKY_MISSING_RUN_OR_CONFIG",
            "MACOS_WINEARCH_WIN32_ON_MODERN",
            "MACOS_DRY_RUN_UNGUARDED",
            "MACOS_SHELL_HARDENING_GAP",
        }.issubset(mac_codes))

        sh = report["shell_scripts_and_gitattributes"]
        self.assertEqual(sh["status"], "FAIL")
        self.assertEqual(sh["eol_status"], "PASS")
        self.assertEqual(sh["scripts_checked"], 5)
        self.assertEqual(len(sh["mode_findings"]), 3)
        self.assertEqual([f["code"] for f in sh["gitattributes_findings"]], ["GITATTRIBUTES_MISSING_SH_LF"])

    def test_fault_injection_fast_math_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_clean_sandbox(root)
            (root / "engine_physics_next/Makefile").write_text("CXXFLAGS = -O3 -ffast-math\n", encoding="utf-8")
            result = gate.audit_physics_static_determinism(root)
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("PHYSICS_FORBIDDEN_FAST_MATH", [f["code"] for f in result["findings"]])

    def test_fault_injection_unordered_hashset_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_clean_sandbox(root)
            (root / "zenith/physics/bad_order.hpp").write_text(
                "std::unordered_set<int> ids; HashSet<int> actors;\n", encoding="utf-8"
            )
            result = gate.audit_physics_static_determinism(root)
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("PHYSICS_UNORDERED_HASH_ITERATION", [f["code"] for f in result["findings"]])

    def test_fault_injection_gt_one_ulp_offset_blocked(self) -> None:
        result, _ = gate.audit_replay_determinism(repeats=2, ulp_offset=2)
        self.assertEqual(result["status"], "FAIL")
        self.assertNotEqual(result["sha256"], gate.GOLDEN_REPLAY_600_SHA256)
        self.assertIn("PHYSICS_ULP_DRIFT", [f["code"] for f in result["findings"]])

    def test_clean_cross_os_sandbox_passes_strict_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_clean_sandbox(root)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = gate.main(["--repo", str(root), "--repeats", "2", "--strict"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["core_status"], "PASS")
            self.assertEqual(payload["cross_os_status"], "PASS")

    def test_synthetic_crlf_bom_mode_and_hash_drift_detected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_clean_sandbox(root)
            sh = root / "cross_platform_runtimes/macos/kritika-macos-play.sh"
            sh.write_bytes(b"\xef\xbb\xbf#!/usr/bin/env bash\r\necho hi\r\n")
            sh.chmod(0o644)
            (root / ".gitattributes").write_text("*.py text eol=lf\n", encoding="utf-8")
            (root / "kritika_test/PatchConfig.ini").write_bytes(b"mutated\n")
            sh_res = gate.audit_shell_scripts_and_gitattributes(root)
            sh_codes = {f["code"] for f in sh_res["findings"]}
            self.assertTrue({
                "SHELL_MISSING_EXEC_BIT",
                "SHELL_CRLF_DETECTED",
                "SHELL_UTF8_BOM_DETECTED",
                "GITATTRIBUTES_MISSING_SH_LF",
            }.issubset(sh_codes))
            lin_res = gate.audit_linux_launcher_hashes(root)
            self.assertEqual(lin_res["status"], "FAIL")
            self.assertIn("LINUX_PINNED_HASH_DRIFT", [f["code"] for f in lin_res["findings"]])

    def test_cli_exit_codes_for_audit_and_strict_modes(self) -> None:
        buf_audit, buf_strict = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf_audit):
            rc_audit = gate.main(["--repo", str(REPO_ROOT), "--repeats", "2"])
        with contextlib.redirect_stdout(buf_strict):
            rc_strict = gate.main(["--repo", str(REPO_ROOT), "--repeats", "2", "--strict"])
        self.assertEqual(rc_audit, 0)
        self.assertEqual(rc_strict, 1)
        self.assertEqual(json.loads(buf_strict.getvalue())["cross_os_status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
