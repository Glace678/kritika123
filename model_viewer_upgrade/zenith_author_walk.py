"""【模块职责】提供与生产 CLI 共用步行验证的原创工坊页面。
【上游入口与下游输出】操作者指定固定 TSV、摘要、场景、起点；仅返回局部坐标。
【线程模型与不变量】无状态查询，不更改授权、地图、玩家或游戏会话。
【安全修改指南】客户端不能选择路径；边必须经 verified_graph/stride 判定。
"""
import json
from pathlib import Path
import re
from zenith_explore_layout import center_mm, load, stride, verified_graph

PAGE = "/zenith/author-walk"
JSON = "application/json; charset=utf-8"
ROOT = Path(__file__).resolve().parent
MOVE = re.compile(PAGE + r"/step/([0-9]{1,5})/([NESW])")
ASSETS = {
    PAGE: ("zenith_author_walk.html", "text/html; charset=utf-8"),
    "/zenith-author-walk.js": ("zenith_author_walk.js", "application/javascript"),
}


def arguments(parser):
    parser.add_argument("--author-walk-layout", nargs=5,
                        metavar=("TSV", "SHA256", "STAGE", "SECTOR", "START"))
    parser.add_argument("--enable-author-walk-openings", action="store_true")


def configure(args):
    if args.author_walk_layout is None:
        if args.enable_author_walk_openings:
            raise ValueError("Author opening requires an explicitly bound workshop layout")
        return None
    path, expected, stage, sector, origin = args.author_walk_layout
    data = load(Path(path), expected, tabular=True, tabs_only=True)
    if data["removed"] and not args.enable_author_walk_openings:
        raise ValueError("Author openings require explicit opt-in")
    floor, graph = verified_graph(data, stage, sector)
    start = int(origin)
    if start not in floor.floors:
        raise ValueError("Unknown author walk start")
    info = dict(stage=stage, sector=sector, layoutSha256=expected, sourceSha256=data["sourceSha256"],
                start=start, xyzMm=center_mm(floor, start), width=floor.width, height=floor.height,
                cells=list(floor.floors))
    return floor, graph, info


def respond(handler, data):
    return handler.reply(json.dumps(data, separators=(",", ":")).encode("ascii"), JSON)


def get(handler):
    path = handler.path
    move = MOVE.fullmatch(path)
    asset = ASSETS.get(path)
    if asset is None and move is None and path != PAGE + "/layout":
        return False
    selection = handler.server.zenith_author_walk
    if selection is None:
        handler.send_error(404)
    elif move:
        step(handler, selection, move)
    elif asset:
        name, kind = asset
        handler.reply((ROOT / name).read_bytes(), kind)
    else:
        respond(handler, selection[2])
    return True


def step(handler, selection, move):
    floor, graph, _ = selection
    cell = int(move[1])
    if cell not in floor.floors:
        return handler.send_error(404)
    dest, status, samples = stride(floor, graph, cell, move[2])
    return respond(handler, dict(action=move[2], status=status, cell=dest,
                                 xyzMm=center_mm(floor, dest), pathMm=samples))
