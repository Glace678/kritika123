# 【模块职责】验证 Linux 与 macOS 启动器的进程组隔离（PGID）、信号清场、wineserver -k 回收与前缀锁释放。
# 【上游入口与下游输出】针对 linux_play.py 与 kritika-macos-play.sh 构造模拟派生后台守护进程的可执行夹具并验证零残留。
# 【线程模型与不变量】所有测试在私有临时目录中运行，严禁触碰真实游戏前缀或全局 wineserver 进程。
# 【安全修改指南（供人类与轻量 AI 阅读）】同时支持 unittest 与 pytest；不得放宽 0 残留 PID、锁文件清场与退出码透传断言。

import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
LINUX_DIR = REPO_ROOT / "cross_platform_runtimes" / "linux"
MACOS_DIR = REPO_ROOT / "cross_platform_runtimes" / "macos"
sys.path.insert(0, str(LINUX_DIR))
import linux_host  # noqa: E402
import linux_play  # noqa: E402


def _write_executable(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(stat.S_IRWXU)
    return path


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def _wait_for_file(path: Path, timeout: float = 5.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            text = path.read_text(encoding="utf-8").strip()
            if text:
                return text
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for marker file: {path}")


def _make_fake_wine(bin_dir: Path, ignore_term: bool = False, exit_code=None) -> Path:
    script = f"""#!{sys.executable}
import json, os, signal, subprocess, sys, time
ignore_term = {ignore_term!r}
exit_code = {exit_code!r}
if ignore_term:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
daemon_code = (
    "import signal, time\\n"
    + ("signal.signal(signal.SIGTERM, signal.SIG_IGN)\\n" if ignore_term else "")
    + "time.sleep(60)\\n"
)
daemon = subprocess.Popen([sys.executable, "-c", daemon_code], stdin=subprocess.DEVNULL)
marker = os.environ.get("TEST_MARKER_FILE")
if marker:
    payload = {{"runner_pid": os.getpid(), "daemon_pid": daemon.pid, "pgid": os.getpgrp()}}
    tmp = marker + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh)
    os.replace(tmp, marker)
if exit_code is not None:
    raise SystemExit(exit_code)
time.sleep(60)
"""
    return _write_executable(bin_dir / "wine", script)


def _make_fake_wineserver(bin_dir: Path) -> Path:
    script = f"""#!{sys.executable}
import json, os, sys
log_file = os.environ.get("TEST_WINESERVER_LOG")
if log_file:
    entry = {{"args": sys.argv[1:], "wineprefix": os.environ.get("WINEPREFIX", "")}}
    with open(log_file, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\\n")
"""
    return _write_executable(bin_dir / "wineserver", script)


def _spawn_linux_launcher(runner: Path, env: dict, cwd: Path, prefix: Path, grace: float = 1.5):
    code = (
        "import json, sys\n"
        f"sys.path.insert(0, {str(LINUX_DIR)!r})\n"
        "import linux_play\n"
        "cfg = json.loads(sys.argv[1])\n"
        "rc = linux_play.run_managed_process(\n"
        "    cfg['command'], cfg['env'], cfg['cwd'], cfg['prefix'], cfg['kind'], grace_timeout=cfg['grace']\n"
        ")\n"
        "raise SystemExit(rc)\n"
    )
    cfg = {
        "command": [str(runner)],
        "env": env,
        "cwd": str(cwd),
        "prefix": str(prefix),
        "kind": "wine",
        "grace": grace,
    }
    return subprocess.Popen(
        [sys.executable, "-B", "-c", code, json.dumps(cfg)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


class LinuxSignalCleanupTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir(mode=0o700)
        self.prefix = self.root / "prefix"
        self.prefix.mkdir(mode=0o700)
        self.marker = self.root / "marker.json"
        self.ws_log = self.root / "wineserver.log"
        _make_fake_wineserver(self.bin_dir)

    def _base_env(self) -> dict:
        return {
            "PATH": f"{self.bin_dir}:/usr/bin:/bin",
            "WINEPREFIX": str(self.prefix),
            "TEST_MARKER_FILE": str(self.marker),
            "TEST_WINESERVER_LOG": str(self.ws_log),
        }

    def _assert_signal_cleanup(self, sig: int, ignore_term: bool = False, grace: float = 1.5):
        runner = _make_fake_wine(self.bin_dir, ignore_term=ignore_term)
        with _spawn_linux_launcher(runner, self._base_env(), self.root, self.prefix, grace=grace) as proc:
            info = json.loads(_wait_for_file(self.marker))
            lock_path = self.prefix / linux_play.LOCK_FILENAME
            self.assertTrue(lock_path.is_file())
            self.assertEqual(info["pgid"], info["runner_pid"])
            proc.send_signal(sig)
            rc = proc.wait(timeout=5)
        self.assertEqual(rc, 128 + int(sig))
        self.assertFalse(_pid_alive(info["runner_pid"]))
        self.assertFalse(_pid_alive(info["daemon_pid"]))
        self.assertFalse(lock_path.exists())
        records = [json.loads(line) for line in self.ws_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(records, [{"args": ["-k"], "wineprefix": str(self.prefix)}])

    def test_sigterm_reaps_pgid_wineserver_and_lock(self):
        self._assert_signal_cleanup(signal.SIGTERM)

    def test_sigint_reaps_pgid_wineserver_and_lock(self):
        self._assert_signal_cleanup(signal.SIGINT)

    def test_sighup_reaps_pgid_wineserver_and_lock(self):
        self._assert_signal_cleanup(signal.SIGHUP)

    def test_stubborn_pgid_escalates_to_sigkill(self):
        self._assert_signal_cleanup(signal.SIGTERM, ignore_term=True, grace=0.35)

    def test_normal_exit_passthrough_and_daemon_reap(self):
        for expected in (0, 42):
            with self.subTest(exit_code=expected):
                if self.marker.exists():
                    self.marker.unlink()
                if self.ws_log.exists():
                    self.ws_log.unlink()
                runner = _make_fake_wine(self.bin_dir, exit_code=expected)
                rc = linux_play.run_managed_process(
                    [str(runner)],
                    self._base_env(),
                    self.root,
                    self.prefix,
                    "wine",
                    grace_timeout=1.0,
                )
                info = json.loads(self.marker.read_text(encoding="utf-8"))
                self.assertEqual(rc, expected)
                self.assertFalse(_pid_alive(info["daemon_pid"]))
                self.assertFalse((self.prefix / linux_play.LOCK_FILENAME).exists())
                records = [json.loads(line) for line in self.ws_log.read_text(encoding="utf-8").splitlines()]
                self.assertEqual(records, [{"args": ["-k"], "wineprefix": str(self.prefix)}])

    def test_concurrent_prefix_lock_rejected_without_unlink(self):
        lock_path = self.prefix / linux_play.LOCK_FILENAME
        lock_path.write_text("99999\n", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "active launch lock"):
            linux_play.run_managed_process(
                [sys.executable, "-c", "pass"],
                self._base_env(),
                self.root,
                self.prefix,
                "wine",
            )
        self.assertTrue(lock_path.is_file())
        self.assertEqual(lock_path.read_text(encoding="utf-8"), "99999\n")

    def test_plan_mode_has_zero_side_effects(self):
        fresh_state = self.root / "fresh_plan_state"
        fake_plan = linux_play.Plan(
            kind="wine",
            renderer="wined3d",
            command=("/usr/bin/wine", "JFZR.exe"),
            environment={"WINEPREFIX": str(fresh_state)},
            description={"engine": "wine", "formal_acceptance": False},
        )
        fake_host = linux_host.Host("X11", True, True, True, "pipewire-pulse", 48000)
        argv = [
            "linux_play.py",
            "plan",
            "--isolated-copy",
            str(self.root),
            "--game-sha256",
            "a" * 64,
            "--new-state",
            str(fresh_state),
        ]
        with patch.object(sys, "argv", argv), patch.object(
            linux_play, "detect", return_value=fake_host
        ), patch.object(linux_play, "plan", return_value=fake_plan):
            rc = linux_play.main()
        self.assertEqual(rc, 0)
        self.assertFalse(fresh_state.exists())
        self.assertFalse((fresh_state / linux_play.LOCK_FILENAME).exists())


class MacosSignalCleanupTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir(mode=0o700)
        self.game_root = self.root / "game"
        self.game_root.mkdir(mode=0o700)
        self.prefix = self.root / "macos_prefix"
        self.marker = self.root / "macos_marker.json"
        self.ws_log = self.root / "macos_wineserver.log"
        self.script = MACOS_DIR / "kritika-macos-play.sh"
        _make_fake_wineserver(self.bin_dir)

    def _base_env(self, runner: Path, dry_run: str = "0") -> dict:
        env = os.environ.copy()
        env.update(
            {
                "PATH": f"{self.bin_dir}:/usr/bin:/bin",
                "KRITIKA_GAME_ROOT": str(self.game_root),
                "KRITIKA_WINEPREFIX": str(self.prefix),
                "KRITIKA_DRY_RUN": dry_run,
                "KRITIKA_RUNNER": str(runner),
                "KRITIKA_GRACE_TIMEOUT": "1.0",
                "TEST_MARKER_FILE": str(self.marker),
                "TEST_WINESERVER_LOG": str(self.ws_log),
            }
        )
        return env

    def _assert_macos_signal(self, sig: int):
        runner = _make_fake_wine(self.bin_dir)
        with subprocess.Popen(
            ["bash", str(self.script)],
            env=self._base_env(runner, dry_run="0"),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as proc:
            info = json.loads(_wait_for_file(self.marker))
            lock_path = self.prefix / ".kritika-launch.lock"
            self.assertTrue(lock_path.is_file())
            proc.send_signal(sig)
            rc = proc.wait(timeout=5)
        self.assertEqual(rc, 128 + int(sig))
        self.assertFalse(_pid_alive(info["runner_pid"]))
        self.assertFalse(_pid_alive(info["daemon_pid"]))
        self.assertFalse(lock_path.exists())
        records = [json.loads(line) for line in self.ws_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(records, [{"args": ["-k"], "wineprefix": str(self.prefix)}])

    def test_macos_sigterm_cleanup(self):
        self._assert_macos_signal(signal.SIGTERM)

    def test_macos_sigint_cleanup(self):
        self._assert_macos_signal(signal.SIGINT)

    def test_macos_sighup_cleanup(self):
        self._assert_macos_signal(signal.SIGHUP)

    def test_macos_normal_exit_passthrough(self):
        runner = _make_fake_wine(self.bin_dir, exit_code=37)
        result = subprocess.run(
            ["bash", str(self.script)],
            env=self._base_env(runner, dry_run="0"),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        info = json.loads(self.marker.read_text(encoding="utf-8"))
        self.assertEqual(result.returncode, 37)
        self.assertFalse(_pid_alive(info["daemon_pid"]))
        self.assertFalse((self.prefix / ".kritika-launch.lock").exists())

    def test_macos_dry_run_has_zero_side_effects(self):
        runner = _make_fake_wine(self.bin_dir, exit_code=0)
        result = subprocess.run(
            ["bash", str(self.script)],
            env=self._base_env(runner, dry_run="1"),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        self.assertEqual(result.returncode, 0)
        plan = json.loads(result.stdout)
        self.assertEqual(plan["env"]["WINEPREFIX"], str(self.prefix))
        self.assertFalse(self.prefix.exists())


if __name__ == "__main__":
    unittest.main()
