"""【模块职责】生成 macOS 2015-2026（Intel x86_64 与 Apple Silicon arm64）兼容启动计划与环境变量。
【上游入口与下游输出】由 kritika-macos-play.sh 调用；检测 Rosetta2/Wine/CrossOver/Whisky 与 MoltenVK 路径。
【线程模型与不变量】纯配置规划模块；严禁自动下载未签名二进制、提权或篡改游戏原文件。
【安全修改指南（供人类与轻量 AI 阅读）】改动环境变量后复跑 test_macos_host.py 校验双架构覆盖。
"""
import argparse
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

LOCK_FILENAME = ".kritika-launch.lock"
MANAGED_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
WINE_RUNNER_KINDS = ("wine", "wine64", "crossover", "custom")


def detect_runner(explicit_runner: str = "") -> tuple[str, str]:
    if explicit_runner:
        return ("custom", explicit_runner)
    candidates = [
        ("crossover", "/Applications/CrossOver.app/Contents/SharedSupport/CrossOver/bin/wine"),
        ("whisky", "/Applications/Whisky.app/Contents/Resources/WhiskyCmd"),
        ("wine64", shutil.which("wine64") or ""),
        ("wine", shutil.which("wine") or ""),
    ]
    for kind, path in candidates:
        if path and Path(path).exists():
            return (kind, path)
    return ("dry-run", "wine")


def build_launch_plan(
    arch: str,
    macos_major: int,
    game_root: Path,
    prefix: Path,
    runner_override: str = "",
) -> dict:
    is_arm64 = arch.lower() in ("arm64", "aarch64")
    if macos_major < 10:
        raise ValueError(f"Unsupported macOS major version: {macos_major}")

    runner_kind, runner_bin = detect_runner(runner_override)
    use_moltenvk = is_arm64 or macos_major >= 11
    env = {
        "WINEPREFIX": str(prefix),
        "WINEARCH": "win32",
        "WINEESYNC": "1",
        "WINEDLLOVERRIDES": "d3d9=n,b;dxgi=n,b",
        "MVK_CONFIG_USE_METAL_ARGUMENT_BUFFERS": "1" if use_moltenvk else "0",
        "MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS": "0",
        "DXVK_HUD": "compiler",
        "SDL_GAMECONTROLLER_ALLOW_STEAM_VIRTUAL_GAMEPAD": "1",
        "KRITIKA_MACOS_HIDPI": "1" if macos_major >= 11 else "0",
    }
    exe_path = game_root / "bin32" / "JFZR.exe"
    cmd = (["arch", "-x86_64", runner_bin, str(exe_path)] if is_arm64 else [runner_bin, str(exe_path)])
    return {
        "schema": "zenith-macos-host-v1",
        "arch": "arm64" if is_arm64 else "x86_64",
        "macos_major": macos_major,
        "rosetta_required": is_arm64,
        "graphics_backend": "DXVK+MoltenVK(Metal)" if use_moltenvk else "WineD3D(OpenGL-Legacy-2015)",
        "runner_kind": runner_kind,
        "command": cmd,
        "env": env,
    }


def _acquire_prefix_lock(prefix: Path) -> Path:
    prefix.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = prefix / LOCK_FILENAME
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise RuntimeError(f"active launch lock already exists: {lock_path}") from exc
    try:
        os.write(fd, f"{os.getpid()}\n".encode("ascii"))
    finally:
        os.close(fd)
    return lock_path


def _release_prefix_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink()
    except FileNotFoundError:
        return


def _signal_pgid(pgid: int, sig: int) -> bool:
    try:
        os.killpg(pgid, sig)
        return True
    except ProcessLookupError:
        return False


def _reap_child(proc: subprocess.Popen, timeout: float) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return


def _terminate_process_group(proc: subprocess.Popen, pgid: int, grace_timeout: float) -> None:
    if proc.poll() is not None and not _signal_pgid(pgid, 0):
        return
    _signal_pgid(pgid, signal.SIGTERM)
    deadline = time.monotonic() + max(0.0, float(grace_timeout))
    while time.monotonic() < deadline:
        _reap_child(proc, 0.05)
        if proc.poll() is not None and not _signal_pgid(pgid, 0):
            return
        if proc.poll() is not None:
            time.sleep(0.05)
    if proc.poll() is None or _signal_pgid(pgid, 0):
        _signal_pgid(pgid, signal.SIGKILL)
        kill_deadline = time.monotonic() + 1.0
        while time.monotonic() < kill_deadline:
            _reap_child(proc, 0.05)
            if proc.poll() is not None and not _signal_pgid(pgid, 0):
                return
            if proc.poll() is not None:
                time.sleep(0.05)


def _find_wineserver(command, env) -> str:
    runner_idx = 2 if len(command) >= 3 and command[:2] == ["arch", "-x86_64"] else 0
    if len(command) > runner_idx:
        sibling = Path(command[runner_idx]).parent / "wineserver"
        if sibling.is_file() and os.access(sibling, os.X_OK):
            return str(sibling)
    return shutil.which("wineserver", path=(env or {}).get("PATH")) or ""


def _cleanup_wineserver(kind: str, command, env) -> None:
    if kind not in WINE_RUNNER_KINDS or not env or not env.get("WINEPREFIX"):
        return
    wineserver = _find_wineserver(command, env)
    if not wineserver:
        return
    try:
        subprocess.run(
            [wineserver, "-k"],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"macos: wineserver -k cleanup warning: {exc}", file=sys.stderr)


def run_managed_process(command, env, cwd, prefix, kind, grace_timeout: float = 3.0) -> int:
    lock_path = _acquire_prefix_lock(Path(prefix))
    proc = None
    caught_signal = None
    previous_handlers = {}

    def handle_signal(signum, _frame):
        nonlocal caught_signal
        if caught_signal is None:
            caught_signal = signum
        if proc is not None:
            _signal_pgid(proc.pid, signal.SIGTERM)

    try:
        for sig in MANAGED_SIGNALS:
            previous_handlers[sig] = signal.signal(sig, handle_signal)
        if caught_signal is not None:
            return 128 + int(caught_signal)
        proc = subprocess.Popen(
            command,
            env=env,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        returncode = None
        while caught_signal is None:
            try:
                returncode = proc.wait(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                continue
        if caught_signal is not None:
            return 128 + int(caught_signal)
        if returncode < 0:
            return 128 + (-returncode)
        return returncode
    finally:
        try:
            if proc is not None:
                _terminate_process_group(proc, proc.pid, grace_timeout)
            _cleanup_wineserver(kind, command, env)
        finally:
            for sig, handler in previous_handlers.items():
                signal.signal(sig, handler)
            _release_prefix_lock(lock_path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Kritika macOS 2015-2026 compatibility planner")
    parser.add_argument("--game-root", required=True, type=Path)
    parser.add_argument("--prefix", default=Path.home() / ".kritika-macos-prefix", type=Path)
    parser.add_argument("--arch", default=platform.machine())
    parser.add_argument("--macos-major", type=int, default=15)
    parser.add_argument("--runner", default="")
    args = parser.parse_args()
    plan = build_launch_plan(args.arch, args.macos_major, args.game_root, args.prefix, args.runner)
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
