#!/bin/sh
# 【模块职责】Linux 本地手柄练习和只读热包校验入口；不启动 Wine 或原版游戏。
# 【上游入口与下游输出】保留调用者的相对路径和 CLI 返回码。只接受 pad、fold 两个子命令。
# 【线程模型与不变量】单进程交给原 CLI 调度，不复制 SDL 事件泵，不修改当前目录或系统配置。
# 【安全修改指南（供人类与轻量 AI 阅读）】不要把用户参数拼成命令；只导入本仓工具，勿读取用户站点。

set -eu
umask 077
case "${1-}" in
    pad|fold) ;;
    *)
        printf '%s\n' 'usage: sh kritika-linux-practice.sh pad|fold --help' >&2
        exit 2
        ;;
esac

here=$(CDPATH= cd -P -- "$(dirname -- "$0")" && pwd -P)
exec python3 -I -B - "$here" "$@" <<'SCRIPT'
from pathlib import Path
import sys

if sys.version_info < (3, 10) or not sys.platform.startswith("linux"):
    raise SystemExit("Linux with Python 3.10+ required")
root = Path(sys.argv.pop(1)).parents[1]
sys.path.insert(0, str(root))
try:
    from kritika_client_toolkit.cli import main
    raise SystemExit(main())
except ModuleNotFoundError as exc:
    missing = exc.name or str(exc)
    print(f"practice: missing Python dependency '{missing}'", file=sys.stderr)
    print(f"remediation: python3 -m pip install --user {missing}", file=sys.stderr)
    raise SystemExit(2)
SCRIPT
