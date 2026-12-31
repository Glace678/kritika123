# 【模块职责】本机离线客户端副本的 Linux 图形/音频启动方案；不安装依赖或接触旧前缀。
# 【上游入口与下游输出】通过受限的 doctor、plan 或 play 命令选择 Wine/Proton，返回能力与阻塞原因。
# 【线程模型与不变量】同一计划复核通过后只启动一个子进程，等待其结束并透传状态。
# 【安全修改指南（供人类与轻量 AI 阅读）】禁止在已有前缀、原件或未知配置上试运行；不得隐式下载或注册 DLL。

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import struct
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from linux_host import detect, local_socket, tool

FILES = {
    "systemconfig.xml": "ce4b1d55d0af756ed2900ae3b52c33bed04751ab90cc676ef501c6f50da361b8",
    "WorldList.xml": "f3b1e497dad3b320fa3e8cf9ac141c05b20bb935795be443b12018d05df18fd3",
    "PatchConfig.ini": "4000ac49ee52a1fb64370d51323ceef65d9f0e93ecf8e9a531ce78fbadd927c5",
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def exact_root(path):
    require(isinstance(path, Path) and not any(ord(ch) < 32 for ch in str(path)), "invalid directory")
    require(path.is_absolute() and path.is_dir() and path.resolve(strict=True) == path,
            "expected an existing absolute directory without links")
    return path


def checked(root, name):
    matches = [p for p in root.iterdir() if p.name.casefold() == name.casefold()]
    require(len(matches) == 1, "missing or ambiguous " + name)
    path = matches[0]
    # The three pinned configuration files are data. Runtime binaries must keep their exact names.
    allowed = path.name.isascii() if name in FILES else path.name == name
    require(allowed and not path.is_symlink() and path.is_file(), "missing or ambiguous " + name)
    details = path.stat()
    require(details.st_nlink == 1 and not details.st_mode & 0o022, "linked or shared writable " + name)
    require(0 < details.st_size <= 256 << 20, "invalid size: " + name)
    return path


def verify_hash(path, expected):
    require(isinstance(expected, str) and re.fullmatch("[0-9a-f]{64}", expected), "supply an independent SHA-256")
    before = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(256 << 10), b""):
            digest.update(chunk)
        after = os.fstat(stream.fileno())
    changed = not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns
    require(not changed and digest.hexdigest() == expected, "unexpected content: " + path.name)


def verify_x86(path, dll):
    with path.open("rb") as stream:
        dos = stream.read(64)
        require(len(dos) == 64 and dos.startswith(b"MZ"), "unknown executable format")
        offset, = struct.unpack_from("<I", dos, 60)
        require(64 <= offset <= 1048576, "unexpected PE header")
        stream.seek(offset)
        header = stream.read(26)
    require(len(header) == 26 and header[:4] == b"PE\0\0", "missing PE signature")
    cpu, _, _, _, _, optional, flags, kind = struct.unpack_from("<HHIIIHHH", header, 4)
    require(cpu == 332 and kind == 267 and optional >= 96, "not PE32 i386")
    require(bool(flags & 0x2000) == dll and flags & 2, "unexpected binary role")


def verify_copy(root, pin, dxvk):
    location = exact_root(root)
    require(location.name == "kritika_test", "expected a dedicated kritika_test copy")
    require(location.stat().st_uid == os.getuid() and not location.stat().st_mode & 0o022,
            "expected a local, privately managed copy")
    config = None
    for name, digest in FILES.items():
        selected = checked(location, name)
        verify_hash(selected, digest)
        if name == "systemconfig.xml":
            config = selected
    exe = checked(location, "JFZR.exe")
    verify_hash(exe, pin)
    verify_x86(exe, False)
    if not dxvk:
        require(not any(p.name.casefold() == "d3d9.dll" for p in location.iterdir()), "unexpected local D3D9")
    if dxvk:
        dll = checked(location, "d3d9.dll")
        verify_hash(dll, dxvk)
        verify_x86(dll, True)
    require(config is not None, "missing launch configuration")
    return exe, config


def new_state(path, game):
    parent = exact_root(path.parent)
    require(path.name not in ("", ".", "..") and not path.exists() and not path.is_symlink(), "need unused prefix")
    owner = parent.stat()
    require(owner.st_uid == os.getuid() and stat.S_IMODE(owner.st_mode) == 0o700, "prefix parent must be private")
    require(not path.is_relative_to(game) and not game.is_relative_to(path), "state must be outside game tree")


def provider(options):
    if options.proton is not None:
        install = exact_root(options.steam)
        launch = options.proton
        require(launch.is_absolute() and launch.resolve(strict=True) == launch and launch.name == "proton",
                "pin a local Proton installation")
        require(launch.is_file() and os.access(launch, os.X_OK), "Proton is unavailable")
        require(launch.is_relative_to(install / "steamapps/common"), "select a Steam-managed installation")
        require(options.dxvk_sha256 is None, "use Proton internal DXVK, not a local DLL")
        return "proton", launch
    wine = tool("wine")
    require(wine, "Wine not found in standard system directories")
    return "wine", Path(wine)


def rendering(kind, args, host):
    can_use_dxvk = host.vulkan13_device and (kind == "proton" or bool(args.dxvk_sha256))
    if can_use_dxvk and args.renderer != "wined3d":
        return "dxvk"
    require(args.renderer != "dxvk", "requested DXVK prerequisites not observed")
    require(host.gl33_device, "neither a supported DXVK plan nor hardware OpenGL 3.3 was observed")
    return "wined3d"


def environment(kind, args, renderer, pulse):
    keys = ["HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY",
            "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE", "DBUS_SESSION_BUS_ADDRESS"]
    values = {key: os.environ[key] for key in keys if key in os.environ}
    values.update(PATH="/usr/bin:/bin", PULSE_SERVER=pulse, PIPEWIRE_RATE="1/48000",
                  PIPEWIRE_LATENCY="256/48000", PULSE_LATENCY_MSEC="10")
    if kind == "proton":
        values["STEAM_COMPAT_DATA_PATH"] = str(args.new_state)
        values["STEAM_COMPAT_CLIENT_INSTALL_PATH"] = str(args.steam)
        if renderer == "wined3d":
            values["PROTON_USE_WINED3D"] = "1"
    else:
        values["WINEPREFIX"] = str(args.new_state)
        values["WINEDLLOVERRIDES"] = "d3d9=b"
        if renderer == "dxvk":
            values["WINEDLLOVERRIDES"] = "d3d9=n"
    return values


@dataclass(frozen=True)
class Plan:
    kind: str
    renderer: str
    command: tuple
    environment: dict
    description: dict


def plan(args, host):
    require(os.geteuid() != 0, "non-root sessions only")
    require(sys.platform.startswith("linux") and host.display != "none", "local display not confirmed")
    pulse = local_socket()
    require(pulse and host.pulse_service != "unconfirmed", "no local PulseAudio or PipeWire-Pulse evidence")
    kind, loader = provider(args)
    exe, config = verify_copy(args.isolated_copy, args.game_sha256, args.dxvk_sha256)
    new_state(args.new_state, exe.parent)
    renderer = rendering(kind, args, host)
    argv = [str(loader)]
    if kind == "proton":
        argv.append("run")
    argv.extend((str(exe), "--config", config.name))
    values = environment(kind, args, renderer, pulse)
    info = host.report()
    info.update(engine=kind, requested_renderer=renderer, requested_rate_hz=48000,
                rate_observed=host.pulse_hz == 48000, sync="runtime default", bridge_tested=False)
    return Plan(kind, renderer, tuple(argv), values, info)


def arguments():
    parser = argparse.ArgumentParser(description="Local compatibility plan; no installation or account access.")
    tasks = parser.add_subparsers(dest="action", required=True)
    tasks.add_parser("doctor", help="probe only; never load the game")
    for name in ("plan", "play"):
        item = tasks.add_parser(name)
        item.add_argument("--isolated-copy", type=Path, required=True)
        item.add_argument("--game-sha256", required=True)
        item.add_argument("--new-state", type=Path, required=True)
        item.add_argument("--proton", type=Path)
        item.add_argument("--steam", type=Path)
        item.add_argument("--dxvk-sha256")
        item.add_argument("--renderer", choices=("auto", "wined3d", "dxvk"), default="auto")
    opts = parser.parse_args()
    if opts.action != "doctor" and (opts.proton is None) != (opts.steam is None):
        parser.error("--proton and --steam must be selected together")
    return opts


LOCK_FILENAME = ".kritika-launch.lock"
MANAGED_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def _acquire_prefix_lock(prefix):
    lock_path = Path(prefix) / LOCK_FILENAME
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise RuntimeError(f"active launch lock already exists: {lock_path}") from exc
    try:
        os.write(fd, f"{os.getpid()}\n".encode("ascii"))
    finally:
        os.close(fd)
    return lock_path


def _release_prefix_lock(lock_path):
    try:
        lock_path.unlink()
    except FileNotFoundError:
        return


def _signal_pgid(pgid, sig):
    try:
        os.killpg(pgid, sig)
        return True
    except ProcessLookupError:
        return False


def _reap_child(proc, timeout):
    if proc.poll() is not None:
        return
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return


def _terminate_process_group(proc, pgid, grace_timeout):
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


def _find_wineserver(command, env):
    if command:
        sibling = Path(command[0]).parent / "wineserver"
        if sibling.is_file() and os.access(sibling, os.X_OK):
            return str(sibling)
    search_path = (env or {}).get("PATH") or "/usr/bin:/bin"
    return shutil.which("wineserver", path=search_path)


def _cleanup_wineserver(kind, command, env):
    if kind != "wine" or not env or not env.get("WINEPREFIX"):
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
        print(f"linux: wineserver -k cleanup warning: {exc}", file=sys.stderr)


def run_managed_process(command, env, cwd, prefix, kind, grace_timeout=3.0):
    lock_path = _acquire_prefix_lock(prefix)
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


def main():
    args = arguments()
    host = detect()
    if args.action == "doctor":
        print(json.dumps(host.report(), sort_keys=True))
        return 0
    try:
        selected = plan(args, host)
        print(json.dumps(selected.description, sort_keys=True), flush=True)
        if args.action == "plan":
            return 0
        args.new_state.mkdir(mode=0o700)
        return run_managed_process(
            selected.command,
            selected.environment,
            args.isolated_copy,
            args.new_state,
            selected.kind,
        )
    except (ValueError, OSError, RuntimeError) as exc:
        print("linux:", exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
