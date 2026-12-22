#!/usr/bin/env python3
"""【模块职责】统一执行 Kritika 双仓工程与原生资源运维。写入玩家目录必须显式选择 --apply。
【上游入口与下游输出】子命令保留脚本退出码；预览和已核验的操作返回 JSON。
【线程模型与不变量】内部工作至多两条并行，写入同一游戏目录时独占；绝不改 main、登录或客户端保护。
【安全修改指南】新子命令接到真实处理函数；不得用一个预览结果替代安装、游戏启动或真机验收。
"""
import argparse
import json
from pathlib import Path
from common.p18_section_command import command as section_command
from common.p18_foot_command import command as foot_command
from common.p18_economy_lab import command as economy_command
from common.p20_economy_sources import command as economy_sources_command
from common.p20_stock_market import command as stock_market_command
from common.p20_npc_sources import command as npc_intents_command
from common.p18_shore_room import command as shore_command
from common.p18_stage_command import command as stage_stream_command
from common.p18_atlas_command import command as atlas_command
from common.p18_camera_gallery import command as camera_command
import sqlite3
import sys

from common import p18_files, p18_language
from common.p18_perf_net import register as perf_command
from common.p18_flash_meter import register as display_audit_command
from common.p18_accessible_render import register as accessible_command
from common.p18_save_vault import register as save_command
from common.p18_motion_room import register as motion_command
from common.p18_acoustic_command import register as acoustic_command
from common.p18_build_book import register as build_book_command
from common.p18_pet_expedition import register as pet_command
from common.p18_npc_codex import register as npc_command
from common.p18_render_schedule import register as map_render_command
from common.p18_froxel_render import register as froxel_command
from common.p18_replay_library import register as replay_command
from common.p18_garden_codex import register as garden_command
from common.p18_viseme_bake import register as viseme_command
from common.p18_sixway_render import register as sixway_command
from common.p18_radiance_render import register as radiance_command
from common.p18_asset_commands import asset_commands
from common.p18_qa import qa_commands
from common.p18_quest_history_repair import register as quest_history_command
from common.p18_quest_codex import commands as quest_commands
from common.p18_quest_item_audit import register as quest_item_command


def language(args):
    if args.verify_only:
        return p18_language.validate(args.archive, args.locale)
    if args.game_root is None or (args.apply and args.backup_root is None):
        raise ValueError("switch-lang requires --game-root and, for --apply, a separate --backup-root")
    return p18_language.switch(args.game_root, args.archive, args.locale, args.backup_root, args.apply)


def restore(args):
    return p18_files.rollback(args.game_root, args.backup, args.apply)


def language_commands(commands):
    lang = commands.add_parser("switch-lang", help="验证语言 ZIP；预览或切换原生语言，先保存冷备")
    lang.add_argument("--locale", required=True, choices=sorted(p18_language.manifest()))
    lang.add_argument("--archive", type=Path, required=True)
    lang.add_argument("--game-root", type=Path)
    lang.add_argument("--backup-root", type=Path)
    choice = lang.add_mutually_exclusive_group()
    choice.add_argument("--verify-only", action="store_true")
    choice.add_argument("--apply", action="store_true")
    lang.set_defaults(run=language)

    rollback = commands.add_parser("rollback", help="核对一份独立冷备；拒绝覆盖玩家后来的编辑")
    rollback.add_argument("--game-root", type=Path, required=True)
    rollback.add_argument("--backup", type=Path, required=True)
    rollback.add_argument("--apply", action="store_true")
    rollback.set_defaults(run=restore)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    language_commands(commands)
    asset_commands(commands)
    qa_commands(commands)
    quest_commands(commands)
    quest_history_command(commands)
    quest_item_command(commands)
    npc_command(commands)
    pet_command(commands)
    garden_command(commands)
    replay_command(commands)
    build_book_command(commands)
    acoustic_command(commands)
    motion_command(commands)
    section_command(commands)
    foot_command(commands)
    economy_command(commands)
    economy_sources_command(commands)
    stock_market_command(commands)
    npc_intents_command(commands)
    shore_command(commands)
    stage_stream_command(commands)
    atlas_command(commands)
    camera_command(commands)
    save_command(commands)
    accessible_command(commands)
    display_audit_command(commands)
    perf_command(commands)
    map_render_command(commands)
    froxel_command(commands)
    radiance_command(commands)
    sixway_command(commands)
    viseme_command(commands)
    args = parser.parse_args()
    try:
        result = args.run(args)
    except (OSError, ValueError, KeyError, sqlite3.Error) as error:
        print(f"{args.command}: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result.get("exit_code", 0))


if __name__ == "__main__":
    raise SystemExit(main())
