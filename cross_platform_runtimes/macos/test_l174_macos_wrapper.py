"""【模块职责】验证 kritika-macos-play.sh 与 macos_host.py 的进程隔离、环境变量防注入与特殊路径契约。
【上游入口与下游输出】通过子进程与直接导入验证 macOS 启动脚本的 PYTHONPATH/CDPATH/特殊字符/短横线与控制字符防护。
【线程模型与不变量】所有写操作均限定在临时目录内并自动清理，不修改仓库文件与系统状态。
【安全修改指南（供人类与轻量 AI 阅读）】改动 kritika-macos-play.sh 或 macos_host.py 后必须复跑本用例集与 test_macos_host.py。
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

MACOS_DIR = Path(__file__).resolve().parent
WRAPPER_SCRIPT = MACOS_DIR / "kritika-macos-play.sh"

sys.path.insert(0, str(MACOS_DIR))
import macos_host


class MacosWrapperHardeningTest(unittest.TestCase):
    def _base_env(self) -> dict[str, str]:
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", "/tmp"),
            "KRITIKA_DRY_RUN": "1",
        }
        return env

    def _run_wrapper(
        self,
        env_overrides: dict[str, str],
        cwd: Path | None = None,
        script_path: Path = WRAPPER_SCRIPT,
    ) -> subprocess.CompletedProcess[str]:
        env = self._base_env()
        env.update(env_overrides)
        return subprocess.run(
            [str(script_path)],
            cwd=str(cwd or MACOS_DIR),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_wrapper_executable_mode_and_syntax(self) -> None:
        mode = WRAPPER_SCRIPT.stat().st_mode
        self.assertEqual(mode & 0o111, 0o111, "kritika-macos-play.sh must have executable bits (0755)")

        syntax = subprocess.run(
            ["bash", "-n", str(WRAPPER_SCRIPT)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        text = WRAPPER_SCRIPT.read_text(encoding="utf-8")
        self.assertIn("set -euo pipefail", text)
        self.assertIn("umask 077", text)
        self.assertIn('SCRIPT_DIR="$(CDPATH=\'\' cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"', text)
        self.assertIn("python3 -I -B", text)
        self.assertNotIn("python3 -B", text)
        self.assertIn('--game-root="$GAME_ROOT"', text)
        self.assertIn('--prefix="$PREFIX"', text)
        self.assertIn('--arch="$ARCH"', text)
        self.assertIn('--macos-major="$MACOS_MAJOR"', text)

    def test_pythonpath_sitecustomize_blocked_in_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            evil_dir = tmp_path / "evil_py"
            evil_dir.mkdir()
            marker = tmp_path / "pwned_pythonpath.txt"
            (evil_dir / "sitecustomize.py").write_text(
                f"from pathlib import Path\nPath({str(marker)!r}).write_text('pwned', encoding='utf-8')\n",
                encoding="utf-8",
            )
            res = self._run_wrapper(
                {
                    "PYTHONPATH": str(evil_dir),
                    "KRITIKA_GAME_ROOT": str(tmp_path / "game"),
                    "KRITIKA_WINEPREFIX": str(tmp_path / "prefix"),
                }
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(marker.exists(), "PYTHONPATH sitecustomize.py must not execute under python3 -I -B")
            plan = json.loads(res.stdout)
            self.assertEqual(plan["schema"], "zenith-macos-host-v1")

    def test_cdpath_hijack_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cdpath_root = tmp_path / "evil_cdpath"
            decoy_dir = cdpath_root / "macos"
            decoy_dir.mkdir(parents=True)
            marker = tmp_path / "pwned_cdpath.txt"
            (decoy_dir / "macos_host.py").write_text(
                f"from pathlib import Path\nPath({str(marker)!r}).write_text('hijacked', encoding='utf-8')\n",
                encoding="utf-8",
            )
            rel_script = Path("macos") / "kritika-macos-play.sh"
            res = self._run_wrapper(
                {
                    "CDPATH": str(cdpath_root),
                    "KRITIKA_GAME_ROOT": str(tmp_path / "game"),
                    "KRITIKA_WINEPREFIX": str(tmp_path / "prefix"),
                },
                cwd=MACOS_DIR.parent,
                script_path=rel_script,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(marker.exists(), "CDPATH must not redirect SCRIPT_DIR resolution")
            plan = json.loads(res.stdout)
            self.assertEqual(plan["schema"], "zenith-macos-host-v1")

    def test_special_characters_in_paths_no_command_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            marker = tmp_path / "pwned_shell.txt"
            tricky_root = f"{tmp_path}/game 'single' \"double\" $(touch {marker}); touch {marker}"
            tricky_prefix = f"{tmp_path}/pref 'a' \"b\" $(id); echo hi"
            res = self._run_wrapper(
                {
                    "KRITIKA_GAME_ROOT": tricky_root,
                    "KRITIKA_WINEPREFIX": tricky_prefix,
                }
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(marker.exists(), "Shell metacharacters in paths must never execute")
            plan = json.loads(res.stdout)
            self.assertEqual(plan["schema"], "zenith-macos-host-v1")
            self.assertEqual(plan["command"][-1], f"{tricky_root}/bin32/JFZR.exe")
            self.assertEqual(plan["env"]["WINEPREFIX"], tricky_prefix)

    def test_leading_dash_values_treated_as_literals(self) -> None:
        res = self._run_wrapper(
            {
                "KRITIKA_GAME_ROOT": "-leading-dash-root",
                "KRITIKA_WINEPREFIX": "--help",
            }
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        plan = json.loads(res.stdout)
        self.assertEqual(plan["schema"], "zenith-macos-host-v1")
        self.assertEqual(plan["command"][-1], "-leading-dash-root/bin32/JFZR.exe")
        self.assertEqual(plan["env"]["WINEPREFIX"], "--help")

    def test_symlinked_dir_with_leading_dash_and_spaces_resolves_physically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            holder = tmp_path / "-dash dir 'q'"
            holder.mkdir()
            link_dir = holder / "macos-link"
            link_dir.symlink_to(MACOS_DIR, target_is_directory=True)
            res = self._run_wrapper(
                {
                    "KRITIKA_GAME_ROOT": str(tmp_path / "game"),
                    "KRITIKA_WINEPREFIX": str(tmp_path / "prefix"),
                },
                cwd=tmp_path,
                script_path=link_dir / "kritika-macos-play.sh",
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            plan = json.loads(res.stdout)
            self.assertEqual(plan["schema"], "zenith-macos-host-v1")

    def test_macos_host_rejects_nul_and_control_characters(self) -> None:
        bad_samples = [
            "/tmp/game\x00evil",
            "/tmp/game\nevil",
            "/tmp/game\revil",
            "/tmp/game\x1bevil",
            "/tmp/game\x7fevil",
        ]
        for bad in bad_samples:
            with self.assertRaises(ValueError):
                macos_host.build_launch_plan("arm64", 15, Path(bad), Path("/tmp/prefix"))
            with self.assertRaises(ValueError):
                macos_host.build_launch_plan("arm64", 15, Path("/tmp/game"), Path(bad))
            with self.assertRaises(ValueError):
                macos_host.build_launch_plan("arm64", 15, Path("/tmp/game"), Path("/tmp/prefix"), bad)

        res = self._run_wrapper(
            {
                "KRITIKA_GAME_ROOT": "/tmp/game\ninjected",
                "KRITIKA_WINEPREFIX": "/tmp/prefix",
            }
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("control character", res.stderr)


if __name__ == "__main__":
    unittest.main()
