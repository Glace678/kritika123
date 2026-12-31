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
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

HOST_ENV_WHITELIST = (
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "PATH",
    "TERM",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_RUNTIME_DIR",
)
DEFAULT_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
ROSETTA_RUNTIME_PATH = Path("/Library/Apple/usr/libexec/oah/libRosettaRuntime")
MOLTENVK_CANDIDATE_PATHS = (
    Path("/opt/homebrew/share/vulkan/icd.d/MoltenVK_icd.json"),
    Path("/usr/local/share/vulkan/icd.d/MoltenVK_icd.json"),
    Path("/opt/homebrew/lib/libMoltenVK.dylib"),
    Path("/usr/local/lib/libMoltenVK.dylib"),
    Path("/Applications/CrossOver.app/Contents/SharedSupport/CrossOver/lib64/libMoltenVK.dylib"),
    Path("/Applications/CrossOver.app/Contents/SharedSupport/CrossOver/share/vulkan/icd.d/MoltenVK_icd.json"),
    Path("/Applications/Whisky.app/Contents/Resources/Libraries/Wine/lib/libMoltenVK.dylib"),
    Path("/Applications/Whisky.app/Contents/Resources/Libraries/Wine/share/vulkan/icd.d/MoltenVK_icd.json"),
)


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


def resolve_game_executable(game_root: Path) -> tuple[Path | None, list[Path]]:
    root = Path(game_root)
    candidates = [root / "JFZR.exe", root / "bin32" / "JFZR.exe"]
    if not root.is_dir():
        return (None, candidates)
    for candidate in candidates:
        if candidate.is_file():
            return (candidate, candidates)
    return (None, candidates)


def _is_executable_runner(runner_kind: str, runner_bin: str) -> bool:
    if runner_kind == "dry-run" or not runner_bin:
        return False
    candidate = Path(runner_bin)
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return True
    resolved = shutil.which(runner_bin)
    return bool(resolved and Path(resolved).is_file() and os.access(resolved, os.X_OK))


def _has_rosetta2() -> bool:
    if ROSETTA_RUNTIME_PATH.exists():
        return True
    pkgutil = shutil.which("pkgutil")
    if not pkgutil:
        return False
    try:
        result = subprocess.run(
            [pkgutil, "--pkg-info", "com.apple.pkg.RosettaUpdateAuto"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _has_moltenvk(runner_bin: str = "") -> bool:
    for path in MOLTENVK_CANDIDATE_PATHS:
        if path.exists():
            return True
    if not runner_bin:
        return False
    runner_root = Path(runner_bin).resolve().parent.parent
    bundle_candidates = (
        runner_root / "lib64" / "libMoltenVK.dylib",
        runner_root / "lib" / "libMoltenVK.dylib",
        runner_root / "share" / "vulkan" / "icd.d" / "MoltenVK_icd.json",
    )
    return any(path.exists() for path in bundle_candidates)


def run_preflight(
    arch: str,
    macos_major: int,
    game_root: Path,
    runner_kind: str,
    runner_bin: str,
) -> dict:
    is_arm64 = arch.lower() in ("arm64", "aarch64")
    use_moltenvk = is_arm64 or macos_major >= 11
    missing: list[str] = []
    remediation: list[str] = []

    if not _is_executable_runner(runner_kind, runner_bin):
        missing.append(f"Wine runtime not found or not executable ({runner_kind}: {runner_bin})")
        remediation.append("brew install --cask wine-stable")

    if is_arm64 and not _has_rosetta2():
        missing.append("Rosetta 2 runtime not found (required on Apple Silicon arm64)")
        remediation.append("softwareupdate --install-rosetta --agree-to-license")

    if use_moltenvk and not _has_moltenvk(runner_bin):
        missing.append("MoltenVK ICD/library not found (required for DXVK+MoltenVK Metal backend)")
        remediation.append("brew install molten-vk")

    root = Path(game_root)
    resolved_exe, checked_paths = resolve_game_executable(root)
    checked_display = ", ".join(str(path) for path in checked_paths)
    if not root.is_dir():
        missing.append(f"Game root directory not found: {root} (checked: {checked_display})")
        remediation.append("Set KRITIKA_GAME_ROOT to an existing directory containing JFZR.exe or bin32/JFZR.exe")
    elif resolved_exe is None:
        missing.append(f"JFZR.exe not found as a regular file (checked: {checked_display})")
        remediation.append(f"Verify KRITIKA_GAME_ROOT ({root}) contains JFZR.exe or bin32/JFZR.exe")

    return {
        "ok": len(missing) == 0,
        "missing": missing,
        "remediation": remediation,
    }


def build_child_env(
    plan_env: dict[str, str],
    host_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    source = os.environ if host_env is None else host_env
    env = {key: source[key] for key in HOST_ENV_WHITELIST if key in source}
    if "PATH" not in env:
        env["PATH"] = DEFAULT_PATH
    env.update(plan_env)
    return env


def execute_launch_plan(
    plan: dict,
    host_env: Mapping[str, str] | None = None,
) -> int:
    preflight = plan.get("preflight", {})
    if not preflight.get("ok", False):
        print("macOS preflight check failed; launch aborted:", file=sys.stderr)
        for item in preflight.get("missing", []):
            print(f"  - Missing: {item}", file=sys.stderr)
        for step in preflight.get("remediation", []):
            print(f"  - Fix: {step}", file=sys.stderr)
        return 2

    env = build_child_env(plan["env"], host_env)
    try:
        return subprocess.run(plan["command"], env=env, check=False).returncode
    except OSError as exc:
        print(f"macOS launch failed: {exc}", file=sys.stderr)
        return 2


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
    use_wow64 = is_arm64 or macos_major >= 11
    winearch = "win64" if use_wow64 else "win32"
    env = {
        "WINEPREFIX": str(prefix),
        "WINEARCH": winearch,
        "WINEESYNC": "1",
        "WINEDLLOVERRIDES": "d3d9=n,b;dxgi=n,b",
        "MVK_CONFIG_USE_METAL_ARGUMENT_BUFFERS": "1" if use_moltenvk else "0",
        "MVK_CONFIG_SYNCHRONOUS_QUEUE_SUBMITS": "0",
        "DXVK_HUD": "compiler",
        "SDL_GAMECONTROLLER_ALLOW_STEAM_VIRTUAL_GAMEPAD": "1",
        "KRITIKA_MACOS_HIDPI": "1" if macos_major >= 11 else "0",
    }
    resolved_exe, _ = resolve_game_executable(game_root)
    exe_path = resolved_exe if resolved_exe is not None else game_root / "bin32" / "JFZR.exe"
    cmd = ["arch", "-x86_64", runner_bin, str(exe_path)] if is_arm64 else [runner_bin, str(exe_path)]
    preflight = run_preflight(arch, macos_major, game_root, runner_kind, runner_bin)
    return {
        "schema": "zenith-macos-host-v1",
        "arch": "arm64" if is_arm64 else "x86_64",
        "macos_major": macos_major,
        "rosetta_required": is_arm64,
        "graphics_backend": "DXVK+MoltenVK(Metal)" if use_moltenvk else "WineD3D(OpenGL-Legacy-2015)",
        "runner_kind": runner_kind,
        "command": cmd,
        "env": env,
        "preflight": preflight,
    }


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
