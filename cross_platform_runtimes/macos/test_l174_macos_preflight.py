"""【模块职责】验证 macOS 启动器前置依赖自检、WoW64 架构策略、白名单环境隔离与脚本退出码门禁。
【上游入口与下游输出】通过 pytest 或 unittest 调用 macos_host.py 与 kritika-macos-play.sh，验证缺件诊断与子进程环境。
【线程模型与不变量】所有测试在临时目录与猴子补丁隔离下运行，不访问真实系统路径或安装外部依赖。
【安全修改指南（供人类与轻量 AI 阅读）】新增或调整前置检查项时同步更新对应缺件与修复指引断言。
"""
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

MACOS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(MACOS_DIR))
import macos_host


def _make_executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _make_game_root(base: Path, nested: bool = False) -> Path:
    game_root = base / "Kritika"
    exe_path = game_root / "bin32" / "JFZR.exe" if nested else game_root / "JFZR.exe"
    exe_path.parent.mkdir(parents=True, exist_ok=True)
    exe_path.write_bytes(b"MZ")
    return game_root


class MacosPreflightAndWhitelistTest(unittest.TestCase):
    def _run_aborted_plan(self, plan: dict) -> tuple[int, str]:
        stderr_buf = io.StringIO()
        with (
            mock.patch.object(macos_host.subprocess, "run") as mock_run,
            redirect_stderr(stderr_buf),
        ):
            code = macos_host.execute_launch_plan(plan)
        mock_run.assert_not_called()
        return code, stderr_buf.getvalue()

    def test_missing_wine_returns_exit_2_with_remediation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game_root = _make_game_root(root)
            rosetta = root / "libRosettaRuntime"
            rosetta.write_bytes(b"ok")
            moltenvk = root / "MoltenVK_icd.json"
            moltenvk.write_text("{}", encoding="utf-8")

            with (
                mock.patch.object(macos_host, "detect_runner", return_value=("dry-run", "wine")),
                mock.patch.object(macos_host, "ROSETTA_RUNTIME_PATH", rosetta),
                mock.patch.object(macos_host, "MOLTENVK_CANDIDATE_PATHS", (moltenvk,)),
            ):
                plan = macos_host.build_launch_plan("arm64", 15, game_root, root / "prefix")

            self.assertFalse(plan["preflight"]["ok"])
            code, stderr = self._run_aborted_plan(plan)
            self.assertEqual(code, 2)
            self.assertIn("brew install --cask wine-stable", stderr)
            self.assertIn("Wine runtime", stderr)

    def test_missing_rosetta2_returns_exit_2_with_remediation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game_root = _make_game_root(root)
            runner = _make_executable(root / "bin" / "wine64")
            moltenvk = root / "MoltenVK_icd.json"
            moltenvk.write_text("{}", encoding="utf-8")

            with (
                mock.patch.object(macos_host, "ROSETTA_RUNTIME_PATH", root / "missing-rosetta"),
                mock.patch.object(macos_host.shutil, "which", return_value=None),
                mock.patch.object(macos_host, "MOLTENVK_CANDIDATE_PATHS", (moltenvk,)),
            ):
                plan = macos_host.build_launch_plan(
                    "arm64", 15, game_root, root / "prefix", runner_override=str(runner)
                )

            self.assertFalse(plan["preflight"]["ok"])
            code, stderr = self._run_aborted_plan(plan)
            self.assertEqual(code, 2)
            self.assertIn("softwareupdate --install-rosetta", stderr)
            self.assertIn("Rosetta 2", stderr)

    def test_missing_moltenvk_returns_exit_2_with_remediation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game_root = _make_game_root(root)
            runner = _make_executable(root / "bin" / "wine64")
            rosetta = root / "libRosettaRuntime"
            rosetta.write_bytes(b"ok")

            with (
                mock.patch.object(macos_host, "ROSETTA_RUNTIME_PATH", rosetta),
                mock.patch.object(macos_host, "MOLTENVK_CANDIDATE_PATHS", (root / "missing-mvk.json",)),
            ):
                plan = macos_host.build_launch_plan(
                    "arm64", 15, game_root, root / "prefix", runner_override=str(runner)
                )

            self.assertFalse(plan["preflight"]["ok"])
            code, stderr = self._run_aborted_plan(plan)
            self.assertEqual(code, 2)
            self.assertIn("brew install molten-vk", stderr)
            self.assertIn("MoltenVK", stderr)

    def test_missing_jfzr_exe_returns_exit_2_and_reports_checked_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty_game_root = root / "EmptyKritika"
            empty_game_root.mkdir()
            runner = _make_executable(root / "bin" / "wine64")
            rosetta = root / "libRosettaRuntime"
            rosetta.write_bytes(b"ok")
            moltenvk = root / "MoltenVK_icd.json"
            moltenvk.write_text("{}", encoding="utf-8")

            with (
                mock.patch.object(macos_host, "ROSETTA_RUNTIME_PATH", rosetta),
                mock.patch.object(macos_host, "MOLTENVK_CANDIDATE_PATHS", (moltenvk,)),
            ):
                plan = macos_host.build_launch_plan(
                    "arm64", 15, empty_game_root, root / "prefix", runner_override=str(runner)
                )

            self.assertFalse(plan["preflight"]["ok"])
            code, stderr = self._run_aborted_plan(plan)
            self.assertEqual(code, 2)
            self.assertIn(str(empty_game_root / "JFZR.exe"), stderr)
            self.assertIn(str(empty_game_root / "bin32" / "JFZR.exe"), stderr)

    def test_game_executable_resolution_and_wow64_arch_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            flat_game = _make_game_root(root / "flat", nested=False)
            nested_game = _make_game_root(root / "nested", nested=True)
            runner = _make_executable(root / "bin" / "wine64")
            rosetta = root / "libRosettaRuntime"
            rosetta.write_bytes(b"ok")
            moltenvk = root / "MoltenVK_icd.json"
            moltenvk.write_text("{}", encoding="utf-8")

            with (
                mock.patch.object(macos_host, "ROSETTA_RUNTIME_PATH", rosetta),
                mock.patch.object(macos_host, "MOLTENVK_CANDIDATE_PATHS", (moltenvk,)),
            ):
                arm_plan = macos_host.build_launch_plan(
                    "arm64", 15, flat_game, root / "p1", runner_override=str(runner)
                )
                intel_modern = macos_host.build_launch_plan(
                    "x86_64", 14, nested_game, root / "p2", runner_override=str(runner)
                )
                intel_legacy = macos_host.build_launch_plan(
                    "x86_64", 10, nested_game, root / "p3", runner_override=str(runner)
                )

            self.assertTrue(arm_plan["preflight"]["ok"])
            self.assertEqual(arm_plan["env"]["WINEARCH"], "win64")
            self.assertEqual(arm_plan["command"][-1], str(flat_game / "JFZR.exe"))

            self.assertTrue(intel_modern["preflight"]["ok"])
            self.assertEqual(intel_modern["env"]["WINEARCH"], "win64")
            self.assertEqual(intel_modern["command"][-1], str(nested_game / "bin32" / "JFZR.exe"))

            self.assertTrue(intel_legacy["preflight"]["ok"])
            self.assertEqual(intel_legacy["env"]["WINEARCH"], "win32")

    def test_child_env_whitelist_blocks_unapproved_host_variables(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game_root = _make_game_root(root)
            runner = _make_executable(root / "bin" / "wine")
            plan = macos_host.build_launch_plan(
                "x86_64", 10, game_root, root / "prefix", runner_override=str(runner)
            )
            self.assertTrue(plan["preflight"]["ok"])

            host_env = {
                "HOME": "/Users/tester",
                "USER": "tester",
                "LOGNAME": "tester",
                "LANG": "en_US.UTF-8",
                "LC_ALL": "en_US.UTF-8",
                "TMPDIR": "/tmp",
                "PATH": "/opt/homebrew/bin:/usr/bin:/bin",
                "LD_PRELOAD": "/tmp/evil.so",
                "DYLD_INSERT_LIBRARIES": "/tmp/evil.dylib",
                "PYTHONPATH": "/tmp/injected",
                "AWS_SECRET_ACCESS_KEY": "secret",
            }
            captured_env = {}

            def fake_run(cmd, env=None, check=False):
                captured_env.update(env or {})
                return subprocess.CompletedProcess(cmd, 0)

            with mock.patch.object(macos_host.subprocess, "run", side_effect=fake_run):
                code = macos_host.execute_launch_plan(plan, host_env=host_env)

            self.assertEqual(code, 0)
            self.assertEqual(captured_env["HOME"], "/Users/tester")
            self.assertEqual(captured_env["WINEPREFIX"], str(root / "prefix"))
            self.assertNotIn("LD_PRELOAD", captured_env)
            self.assertNotIn("DYLD_INSERT_LIBRARIES", captured_env)
            self.assertNotIn("PYTHONPATH", captured_env)
            self.assertNotIn("AWS_SECRET_ACCESS_KEY", captured_env)

    def test_shell_launcher_dry_run_0_fails_cleanly_without_traceback(self):
        script = MACOS_DIR / "kritika-macos-play.sh"
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "HOME": tmp,
                "PATH": "/usr/bin:/bin",
                "KRITIKA_GAME_ROOT": tmp,
                "KRITIKA_WINEPREFIX": str(Path(tmp) / "prefix"),
                "KRITIKA_DRY_RUN": "0",
                "LD_PRELOAD": "/tmp/should-not-leak.so",
            }
            result = subprocess.run(
                ["bash", str(script)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("Traceback", result.stderr)
            self.assertNotIn("FileNotFoundError", result.stderr)
            self.assertIn("Missing:", result.stderr)
            self.assertIn("Fix:", result.stderr)

            dry_env = dict(env, KRITIKA_DRY_RUN="1")
            dry_result = subprocess.run(
                ["bash", str(script)],
                env=dry_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(dry_result.returncode, 0)
            parsed = json.loads(dry_result.stdout)
            self.assertIn("preflight", parsed)
            self.assertFalse(parsed["preflight"]["ok"])


if __name__ == "__main__":
    unittest.main()
