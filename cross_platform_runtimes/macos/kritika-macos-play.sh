#!/usr/bin/env bash
# 【模块职责】macOS 2015-2026 一键兼容启动脚本（支持 Intel x86_64 与 Apple Silicon Rosetta2+MoltenVK）。
# 【上游入口与下游输出】调用同目录 macos_host.py 生成并校验启动计划；默认 --dry-run 不改动原游戏文件。
# 【线程模型与不变量】仅在用户本地前缀目录运行，严禁写入系统目录或修改 JFZR.exe 本体。
# 【安全修改指南（供人类与轻量 AI 阅读）】运行前先用 --dry-run 核对后端与命令，禁止添加自动 sudo。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GAME_ROOT="${KRITIKA_GAME_ROOT:-$PWD}"
PREFIX="${KRITIKA_WINEPREFIX:-$HOME/.kritika-macos-prefix}"
DRY_RUN="${KRITIKA_DRY_RUN:-1}"

MACOS_VER="$(sw_vers -productVersion 2>/dev/null || echo '15.0')"
MACOS_MAJOR="${MACOS_VER%%.*}"
ARCH="$(uname -m 2>/dev/null || echo 'arm64')"

RUNNER="${KRITIKA_RUNNER:-}"

PLAN_CMD=(
  python3 -B "$SCRIPT_DIR/macos_host.py"
  --game-root "$GAME_ROOT"
  --prefix "$PREFIX"
  --arch "$ARCH"
  --macos-major "$MACOS_MAJOR"
)
if [[ -n "$RUNNER" ]]; then
  PLAN_CMD+=(--runner "$RUNNER")
fi

PLAN_JSON="$("${PLAN_CMD[@]}")"

if [[ "$DRY_RUN" == "1" ]]; then
  printf '%s\n' "$PLAN_JSON"
  exit 0
fi

python3 -B - "$SCRIPT_DIR" "$PLAN_JSON" <<'PY'
import json, sys
sys.path.insert(0, sys.argv[1])
import macos_host
raise SystemExit(macos_host.execute_launch_plan(json.loads(sys.argv[2])))
PY
