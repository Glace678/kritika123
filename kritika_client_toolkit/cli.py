# 【模块职责】统一客户端工具命令。仅显式调用相应子命令，不触碰游戏进程或玩家目录。
# 【上游入口与下游输出】python -m kritika_client_toolkit 调用物理、声音、资料预取、关卡索引的已有独立驱动。
# 【线程模型与不变量】本进程独占命令参数；依赖来自项目工具目录。检查失败透传非零退出码。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增入口须注册到同一解析树，保留独立脚本用法与只读默认设置。

import argparse
from pathlib import Path
import sys


def main():
    tools = str(Path(__file__).resolve().parents[1] / "tools")
    sys.path.insert(0, tools)
    import zenith_audio
    import zenith_duel_sound
    import zenith_physics
    import zenith_duel_caption_view
    import zenith_duel_ghost
    import zenith_pad_command
    import zenith_linux_fold
    import zenith_stage_ground
    import zenith_explore_layout
    import zenith_preload_ahead
    from . import localization_polisher

    parser = argparse.ArgumentParser(prog="python -m kritika_client_toolkit")
    commands = parser.add_subparsers(required=True)
    zenith_physics.register(commands)
    zenith_duel_caption_view.register(commands)
    zenith_duel_ghost.register(commands)
    zenith_audio.register(commands)
    zenith_duel_sound.register(commands)
    zenith_pad_command.register(commands)
    zenith_linux_fold.register(commands)
    zenith_stage_ground.register(commands)
    zenith_explore_layout.register(commands)
    zenith_preload_ahead.register(commands)
    localization_polisher.register(commands)
    args = parser.parse_args()
    return args.handler(args)
