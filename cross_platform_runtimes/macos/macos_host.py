"""【模块职责】生成 macOS 2015-2026（Intel x86_64 与 Apple Silicon arm64）兼容启动计划与环境变量。
【上游入口与下游输出】由 kritika-macos-play.sh 调用；检测 Rosetta2/Wine/CrossOver/Whisky 与 MoltenVK 路径。
【线程模型与不变量】纯配置规划模块；严禁自动下载未签名二进制、提权或篡改游戏原文件。
【安全修改指南（供人类与轻量 AI 阅读）】改动环境变量后复跑 test_macos_host.py 校验双架构覆盖。
"""
import argparse
import json
import platform
import shutil
from pathlib import Path


def _validate_path_text(label: str, raw: str) -> None:
    if not raw:
        raise ValueError(f"{label} must not be empty")
    for ch in raw:
        code = ord(ch)
        if code < 0x20 or 0x7F <= code <= 0x9F:
            raise ValueError(f"{label} contains forbidden control character: U+{code:04X}")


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
    _validate_path_text("game_root", str(game_root))
    _validate_path_text("prefix", str(prefix))
    if runner_override:
        _validate_path_text("runner_override", runner_override)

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


def main() -> int:
    parser = argparse.ArgumentParser(description="Kritika macOS 2015-2026 compatibility planner")
    parser.add_argument("--game-root", required=True, type=Path)
    parser.add_argument("--prefix", default=Path.home() / ".kritika-macos-prefix", type=Path)
    parser.add_argument("--arch", default=platform.machine())
    parser.add_argument("--macos-major", type=int, default=15)
    parser.add_argument("--runner", default="")
    args = parser.parse_args()
    try:
        plan = build_launch_plan(args.arch, args.macos_major, args.game_root, args.prefix, args.runner)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
