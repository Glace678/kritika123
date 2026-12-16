#!/bin/sh
# 【模块职责】Linux 本地副本的诊断、编排和显式启动；不会安装系统包或登录账号。
# 【上游入口与下游输出】只委派同目录的 Linux 入口；参数和退出码保持原样。
# 【线程模型与不变量】单进程，默认 doctor 不启动游戏、不写前缀。
# 【安全修改指南（供人类与轻量 AI 阅读）】勿导入当前目录下的环境文件或拼接用户提供的命令。

set -eu
umask 077
here=$(CDPATH= cd -P -- "$(dirname -- "$0")" && pwd -P)
if [ "$#" -eq 0 ]; then
    set -- doctor
fi
exec python3 -I -B "$here/linux_play.py" "$@"
