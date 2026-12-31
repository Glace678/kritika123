#!/usr/bin/env python3
"""【模块职责】统一执行 Kritika 双仓工程与原生资源运维。写入玩家目录必须显式选择 --apply。
【上游入口与下游输出】子命令保留脚本退出码；预览和已核验的操作返回 JSON。
【线程模型与不变量】内部工作至多两条并行，写入同一游戏目录时独占；绝不改 main、登录或客户端保护。
【安全修改指南】新子命令接到真实处理函数；不得用一个预览结果替代安装、游戏启动或真机验收。
"""
import argparse
from importlib import import_module
import json
from pathlib import Path
import sqlite3
import sys

# The first eight names are the historical operator entry points. Keep optional
# workshop families independent: a shader, image or audio package is not a dependency of rollback.
FAMILIES = (
    ("switch-lang rollback", "", "language_commands"),
    ("build-turbo bake-shaders install tune-hardware", "common.p18_asset_commands", "asset_commands"),
    ("lint-all verify-all", "common.p18_qa", "qa_commands"),
    ("formula-parity", "l173_formula_parity_harness", "register"),
    ("codex heal-quest-cache", "common.p18_quest_codex", "commands"),
    ("quest", "common.p18_quest_history_repair", "register"),
    ("codex-items", "common.p18_quest_item_audit", "register"),
    ("codex-npcs", "common.p18_npc_codex", "register"),
    ("pet-expedition", "common.p18_pet_expedition", "register"),
    ("garden-codex", "common.p18_garden_codex", "register"),
    ("replay", "common.p18_replay_library", "register"),
    ("build-book", "common.p18_build_book", "register"),
    ("physics", "zenith_physics", "register"),
    ("stage-registry", "p18_room_stage_registry", "register"),
    ("acoustics", "common.p18_acoustic_command", "register"),
    ("motion-room", "common.p18_motion_room", "register"),
    ("prop-section", "common.p18_section_command", "command"),
    ("foot-lab", "common.p18_foot_command", "command"),
    ("economy-bake economy-lab", "common.p18_economy_lab", "command"),
    ("economy-sources", "common.p20_economy_sources", "command"),
    ("economy-stock-ledger", "common.p20_stock_market", "command"),
    ("npc-static-intents", "common.p20_npc_sources", "command"),
    ("shore-world", "common.p18_shore_room", "command"),
    ("color-mip stage-cache-bake stage-stream", "common.p18_stage_command", "command"),
    ("atlas-bake atlas-query", "common.p18_atlas_command", "command"),
    ("camera-gallery studio-still", "common.p18_camera_gallery", "command"),
    ("save-vault", "common.p18_save_vault", "register"),
    ("accessible-frame", "common.p18_accessible_options", "frame_options"),
    ("display-audit", "common.p18_accessible_options", "audit_options"),
    ("perf", "common.p18_perf_net", "register"),
    ("codex-map-render", "common.p18_render_schedule", "register"),
    ("render-froxel", "common.p18_froxel_render", "register"),
    ("render-radiance", "common.p18_radiance_render", "register"),
    ("render-sixway", "common.p18_sixway_render", "register"),
    ("bake-visemes", "common.p18_viseme_bake", "register"),
)

PRIMARY_HELP = {
    "switch-lang": "验证语言 ZIP；预览或切换原生语言，先保存冷备",
    "rollback": "核对一份独立冷备；拒绝覆盖玩家后来的编辑",
    "build-turbo": "构建原字节业务表及可寻址 SQLite 索引；从不改原版目录",
    "bake-shaders": "把项目 HLSL 真实烘焙为 DXIL / SPIR-V / MSL 源码",
    "install": "预览或安装经独立摘要确认的纯数据资产包；不改游戏保护或驱动",
    "tune-hardware": "只读探测并推荐真实存在的档位，标注未知值及手工覆盖",
    "lint-all": "串行运行两仓真实 AST 门禁；有违规就非零退出",
    "verify-all": "阶段三执行双仓 AST，核对 60+75 项实际记录及原始证据",
}

def language(args):
    from common import p18_language

    if args.verify_only:
        return p18_language.validate(args.archive, args.locale)
    if args.game_root is None or (args.apply and args.backup_root is None):
        raise ValueError("switch-lang requires --game-root and, for --apply, a separate --backup-root")
    return p18_language.switch(args.game_root, args.archive, args.locale, args.backup_root, args.apply)


def restore(args):
    from common import p18_files

    return p18_files.rollback(args.game_root, args.backup, args.apply)


def supported_locale(value):
    from common import p18_language

    names = p18_language.manifest()
    if value not in names:
        raise argparse.ArgumentTypeError("unknown locale; choose one of " + ", ".join(sorted(names)))
    return value


def language_commands(commands):
    lang = commands.add_parser("switch-lang", help="验证语言 ZIP；预览或切换原生语言，先保存冷备")
    lang.add_argument("--locale", required=True, metavar="LOCALE", type=supported_locale)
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


def register_selected(commands, selected):
    for names, module, function in FAMILIES:
        if selected in names.split():
            if module:
                register = getattr(import_module(module), function)
                register(commands)
            else:
                language_commands(commands)
            return
    # A root help/error only lists the catalogue. Individual help still comes
    # from its real argument parser; no optional scientific or GUI package is loaded.
    for names, _module, _function in FAMILIES:
        for name in names.split():
            commands.add_parser(name, help=PRIMARY_HELP.get(name))


def main(argv=None):
    words = sys.argv[1:] if argv is None else list(argv)
    selected = words[0] if words else ""
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        epilog="八个运维入口列在最前。工坊命令的完整参数请用 <命令> --help 查看。",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    try:
        register_selected(commands, selected)
        args = parser.parse_args(words)
        result = args.run(args)
    except ModuleNotFoundError as error:
        print(f"{selected}: 所选命令无法加载模块 {error.name}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, sqlite3.Error) as error:
        print(f"{selected}: {error}", file=sys.stderr)
        return 1
    if isinstance(result, int):
        return result  # Direct workshop operators already emitted their own result.
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if isinstance(result, dict):
        return int(result.get("exit_code", 0))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
