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

PLAN_JSON="$(python3 -B "$SCRIPT_DIR/macos_host.py" \
  --game-root "$GAME_ROOT" \
  --prefix "$PREFIX" \
  --arch "$ARCH" \
  --macos-major "$MACOS_MAJOR" \
  --runner "${KRITIKA_RUNNER:-}")"

if [[ "$DRY_RUN" == "1" ]]; then
  printf '%s\n' "$PLAN_JSON"
  exit 0
fi

CHILD_PID=""
SIGNAL_CODE=0
CLEANED=0

cleanup() {
  if [[ "$CLEANED" -eq 1 ]]; then
    return
  fi
  CLEANED=1
  if [[ -n "$CHILD_PID" ]] && kill -0 "$CHILD_PID" 2>/dev/null; then
    kill -TERM "$CHILD_PID" 2>/dev/null || true
    wait "$CHILD_PID" 2>/dev/null || true
  fi
}

handle_signal() {
  SIGNAL_CODE=$((128 + $1))
  cleanup
  exit "$SIGNAL_CODE"
}

trap cleanup EXIT
trap 'handle_signal 2' INT
trap 'handle_signal 15' TERM
trap 'handle_signal 1' HUP

python3 -B - "$PLAN_JSON" "$SCRIPT_DIR" "$GAME_ROOT" "$PREFIX" <<'PY' &
import json, os, sys
from pathlib import Path

plan = json.loads(sys.argv[1])
script_dir = sys.argv[2]
game_root = sys.argv[3]
prefix = sys.argv[4]
sys.path.insert(0, script_dir)
import macos_host

env = os.environ.copy()
env.update(plan["env"])
grace = float(os.environ.get("KRITIKA_GRACE_TIMEOUT", "3.0"))
try:
    code = macos_host.run_managed_process(
        plan["command"],
        env,
        game_root,
        prefix,
        plan.get("runner_kind", "wine"),
        grace_timeout=grace,
    )
except (ValueError, OSError, RuntimeError) as exc:
    print(f"macos: {exc}", file=sys.stderr)
    code = 2
raise SystemExit(code)
PY
CHILD_PID=$!

set +e
wait "$CHILD_PID"
EXIT_CODE=$?
set -e

if [[ "$SIGNAL_CODE" -ne 0 ]]; then
  exit "$SIGNAL_CODE"
fi
exit "$EXIT_CODE"
