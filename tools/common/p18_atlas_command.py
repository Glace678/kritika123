# 【模块职责】将只读图册接入工程 CLI。
# 【上游入口与下游输出】指定缓存或图册文件，导出结构化结果。
# 【线程模型与不变量】查询不执行游戏、不更改账号。
# 【安全修改指南】保持旧选项不变，输出清楚区分地图体和索引。
"""本机只读空间图册统一 CLI；不执行地图、跳转、解锁或游戏命令。"""

from pathlib import Path


def run(a):
    if a.command == "atlas-bake":
        from .p18_atlas_bake import bake
        return bake(a.cache, a.output)
    from .p18_atlas_query import inventory, open_atlas, stage, stages, sector
    with open_atlas(a.atlas) as db:
        if a.mode == "summary":
            return inventory(db)
        if a.mode == "stages":
            return {"stages": stages(db)}
        if a.row is None:
            raise ValueError("需要 --row 序号")
        return (stage if a.mode == "stage" else sector)(db, a.row)


def command(c):
    b = c.add_parser("atlas-bake", help="从普通 Stage 缓存烘焙独立只读图册")
    b.add_argument("--cache", required=True, type=Path)
    b.add_argument("--output", required=True, type=Path)
    q = c.add_parser(
        "atlas-query", help="列出原文来源、扇区相邻点和明确引用，不加载地图体"
    )
    q.add_argument("mode", choices=("summary", "stages", "stage", "sector"))
    q.add_argument("--atlas", required=True, type=Path)
    q.add_argument("--row", type=int)
    for p in (b, q):
        p.set_defaults(run=run)
