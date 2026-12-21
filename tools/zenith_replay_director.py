"""【模块职责】给原计划保留只读录像导演的窄入口，实际命令集中在 kritika_ctl replay。
【上下游】接收既有 info/frame/events/film 等参数；不执行任意历史脚本，不自行选录像。
【不变量】具体媒体输入、摘要与输出路径必须由调用方提供。
【修改指南】只改统一 replay 子命令，兼容入口不要复制导演实现。
"""

from kritika_ctl import main
import sys

if __name__ == "__main__":
    sys.argv.insert(1, "replay")
    raise SystemExit(main())
