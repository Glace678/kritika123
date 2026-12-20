"""【模块职责】提供与生产 CLI 共用步行验证的原创工坊页面。
【上游入口与下游输出】操作者指定固定 TSV、摘要、场景、起点；仅返回局部坐标。
【线程模型与不变量】无状态查询，不更改授权、地图、玩家或游戏会话。
【安全修改指南】客户端不能选择路径；边必须经 verified_graph/stride 判定。
"""
from hashlib import sha256
import json
from pathlib import Path
import re
from zenith_explore_layout import (
    center_mm, decode_tabs, encode_tabs, load, projected, stride, verified_graph, wall_map,
)

PAGE = "/zenith/author-walk"
JSON = "application/json; charset=utf-8"
ROOT = Path(__file__).resolve().parent
MOVE = re.compile(PAGE + r"/step/(?:(open)/)?([0-9]{1,5})/([NESW])")
ASSETS = {
    PAGE: ("zenith_author_walk.html", "text/html; charset=utf-8"),
    "/zenith-author-walk.js": ("zenith_author_walk.js", "application/javascript"),
}


def arguments(parser):
    parser.add_argument("--author-walk-layout", nargs=5,
                        metavar=("TSV", "SHA256", "STAGE", "SECTOR", "START"))
    parser.add_argument("--enable-author-walk-openings", action="store_true")
    parser.add_argument("--author-walk-topology-source", nargs=2, metavar=("JSON", "SHA256"))


def configure(args):
    if args.author_walk_layout is None:
        if args.enable_author_walk_openings or args.author_walk_topology_source:
            raise ValueError("Author opening requires an explicitly bound workshop layout")
        return None
    path, expected, stage, sector, origin = args.author_walk_layout
    data = load(Path(path), expected, tabular=True, tabs_only=True)
    if data["removed"] and not args.enable_author_walk_openings:
        raise ValueError("Author openings require explicit opt-in")
    if args.author_walk_topology_source is None:
        return {"closed": selection(data, expected, stage, sector, origin)}
    source_path, source_sha = args.author_walk_topology_source
    return paired_selection(data, source_path, source_sha, stage, sector, origin,
                            args.enable_author_walk_openings)


def selection(data, expected, stage, sector, origin):
    floor, graph = verified_graph(data, stage, sector)
    start = int(origin)
    if start not in floor.floors:
        raise ValueError("Unknown author walk start")
    info = dict(stage=stage, sector=sector, layoutSha256=expected, sourceSha256=data["sourceSha256"],
                start=start, xyzMm=center_mm(floor, start), width=floor.width, height=floor.height,
                cells=list(floor.floors))
    return floor, graph, info


def topology_marks(floor, graph, source):
    marks = []
    for edge, (_, role) in sorted(wall_map(floor, source["walls"]).items()):
        marks.append(dict(edge=edge, role=role, opened=edge[1] in graph[edge[0]]))
    for cell, height in floor.floors.items():
        for other in floor.forward(cell):
            if other in floor.floors and floor.floors[other] != height:
                marks.append(dict(edge=(cell, other), role="drop", opened=False))
    return marks


def paired_selection(data, source_path, source_sha, stage, sector, origin, enable):
    if source_sha != data["sourceSha256"]:
        raise ValueError("Author topology source does not match the trusted layout")
    source = load(Path(source_path), source_sha)
    closed = projected(source, source_sha, False)
    active = projected(source, source_sha, enable)
    if encode_tabs(active) != encode_tabs(data):
        raise ValueError("Author topology source projection differs from the trusted layout")
    pairs = {"closed": closed}
    if active["removed"]:
        pairs["open"] = active
    result = {}
    for mode, projection in pairs.items():
        encoded = encode_tabs(projection)
        digest = sha256(encoded).hexdigest()
        floor, graph, info = selection(decode_tabs(encoded), digest, stage, sector, origin)
        info["topology"] = topology_marks(floor, graph, source)
        info["canOpen"] = "open" in pairs
        result[mode] = floor, graph, info
    return result


def respond(handler, data):
    return handler.reply(json.dumps(data, separators=(",", ":")).encode("ascii"), JSON)


def get(handler):
    path = handler.path
    move = MOVE.fullmatch(path)
    asset = ASSETS.get(path)
    if asset is None and move is None and path not in {PAGE + "/layout", PAGE + "/layout/open"}:
        return False
    modes = handler.server.zenith_author_walk
    mode = "closed"
    if path.endswith("/layout/open") or (move and move[1] == "open"):
        mode = "open"
    selected = modes.get(mode) if modes else None
    if selected is None:
        handler.send_error(404)
    elif move:
        step(handler, selected, move)
    elif asset:
        name, kind = asset
        handler.reply((ROOT / name).read_bytes(), kind)
    else:
        respond(handler, selected[2])
    return True


def step(handler, selection, move):
    floor, graph, _ = selection
    cell = int(move[2])
    if cell not in floor.floors:
        return handler.send_error(404)
    dest, status, samples = stride(floor, graph, cell, move[3])
    return respond(handler, dict(action=move[3], status=status, cell=dest,
                                 xyzMm=center_mm(floor, dest), pathMm=samples))
