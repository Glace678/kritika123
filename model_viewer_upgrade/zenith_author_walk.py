"""【模块职责】提供与生产 CLI 共用步行验证的原创工坊页面。
【上游入口与下游输出】操作者指定固定 TSV、摘要、场景、起点；仅返回局部坐标。
【线程模型与不变量】无状态查询，不更改授权、地图、玩家或游戏会话。
【安全修改指南】客户端不能选择路径；边必须经 verified_graph/stride 判定。
"""
from hashlib import sha256
from array import array
import json
from pathlib import Path
import re
from zenith_floor_dual import ascending
from zenith_floor_topology import MAX_VERTICES, boundary_indices, cubical, morse
from zenith_explore_layout import (
    center_mm, decode_tabs, encode_tabs, load, projected, stride, verified_graph, wall_map,
)

PAGE = "/zenith/author-walk"
JSON = "application/json; charset=utf-8"
ROOT = Path(__file__).resolve().parent
BASIN = re.compile(PAGE + r"/basin/(?:(open)/)?([0-9]{1,5})")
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
    return floor, graph, info, None


def topology_marks(floor, graph, source):
    marks = [dict(edge=edge, role=role, opened=edge[1] in graph[edge[0]])
             for edge, (_, role) in sorted(wall_map(floor, source["walls"]).items())]
    for cell, height in floor.floors.items():
        marks.extend(drop_marks(floor, cell, height))
    return marks


def drop_marks(floor, cell, height):
    for other in floor.forward(cell):
        if other in floor.floors and floor.floors[other] != height:
            yield dict(edge=(cell, other), role="drop", opened=False)


def basin_forest(floor, graph):
    if len(floor.floors) > MAX_VERTICES:
        return None, None, None
    edges = {(cell, target) for cell, others in graph.items() for target in others if cell < target}
    cells = cubical(floor, edges)
    boundaries = boundary_indices(cells)
    pairs, critical = morse(cells, boundaries)
    following = {}
    for low, high in pairs:
        vertex, edge = cells[low], cells[high]
        if vertex.dimension != 0:
            continue
        (source,) = vertex.corners
        dest = edge.corners[0]
        if dest == source:
            dest = edge.corners[1]
        if dest not in graph[source] or (floor.floors[dest], dest) >= (floor.floors[source], source):
            raise ValueError("Lower-star gradient violated the verified walking graph")
        following[source] = dest
    roots = {cells[index].corners[0] for index in critical if cells[index].dimension == 0}
    saddles = [cells[index].corners for index in critical if cells[index].dimension == 1]
    down = separatrices(saddles, following, roots, graph)
    return following, down, ascending(cells, boundaries, pairs, critical)


def descent(start, following):
    path = [start]
    while path[-1] in following:
        path.append(following[path[-1]])
    return path


def route_extent(start, following, root_ids, lengths):
    cell, steps = start, 0
    while cell in following and not lengths[cell]:
        cell = following[cell]
        steps += 1
    length = steps + (lengths[cell] or 1)
    root = root_ids[cell] if lengths[cell] else cell
    cell, remaining = start, length
    # 每个已验证格只需两次整数遍历；零长度表示还未计算，不创建分支列表。
    for _ in range(steps):
        root_ids[cell] = root
        lengths[cell] = remaining
        cell = following[cell]
        remaining -= 1
    return root, length


def separatrices(saddles, following, roots, graph):
    visible = []
    count = 0
    points = 0
    # Floor has at most 64×64 indexed cells and basin analysis at most 1024 vertices.
    extent = max(graph, default=0) + 1
    root_ids = array('H', [0]) * extent
    lengths = array('H', [0]) * extent
    for left, right in saddles:
        if right not in graph[left]:
            raise ValueError("Critical edge leaves the verified walk graph")
        first, first_length = route_extent(left, following, root_ids, lengths)
        second, second_length = route_extent(right, following, root_ids, lengths)
        if first not in roots or second not in roots:
            raise ValueError("Discrete gradient did not reach a critical vertex")
        if first == second:
            continue
        count += 1
        take = first_length + second_length
        if len(visible) < 16 and points + take <= 3072:
            branches = descent(left, following), descent(right, following)
            visible.append(dict(edge=(left, right), branches=branches, roots=(first, second)))
            points += take
    return dict(edges=visible, total=count)


def basin(handler, selected, request):
    floor, _, info, following = selected
    start = int(request[2])
    if following is None or start not in floor.floors:
        return handler.send_error(404)
    path = descent(start, following)
    direction = None
    if len(path) > 1:
        dx = path[1] - start
        offsets = {1: "E", -1: "W"}
        if floor.point(path[1])[0] == floor.point(start)[0]:
            offsets = {floor.width: "S", -floor.width: "N"}
        direction = offsets[dx]
    return respond(handler, dict(layoutSha256=info["layoutSha256"], start=start, root=path[-1],
                                 route=path, next=direction))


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
        floor, graph, info, _ = selection(decode_tabs(encoded), digest, stage, sector, origin)
        info["topology"] = topology_marks(floor, graph, source)
        info["canOpen"] = "open" in pairs
        following, info["separatrix"], info["dualAscent"] = basin_forest(floor, graph)
        info["canBasin"] = following is not None
        result[mode] = floor, graph, info, following
    return result


def respond(handler, data):
    return handler.reply(json.dumps(data, separators=(",", ":")).encode("ascii"), JSON)


def get(handler):
    path = handler.path
    move = MOVE.fullmatch(path)
    route = BASIN.fullmatch(path)
    request = move or route
    asset = ASSETS.get(path)
    if asset is None and request is None and path not in {PAGE + "/layout", PAGE + "/layout/open"}:
        return False
    modes = handler.server.zenith_author_walk
    mode = "closed"
    if path.endswith("/layout/open") or (request and request[1] == "open"):
        mode = "open"
    selected = modes.get(mode) if modes else None
    if selected is None:
        handler.send_error(404)
        return True
    if move:
        step(handler, selected, move)
        return True
    if route:
        basin(handler, selected, route)
        return True
    if asset:
        name, kind = asset
        handler.reply((ROOT / name).read_bytes(), kind)
        return True
    respond(handler, selected[2])
    return True


def step(handler, selection, move):
    floor, graph, _, _ = selection
    cell = int(move[2])
    if cell not in floor.floors:
        return handler.send_error(404)
    dest, status, samples = stride(floor, graph, cell, move[3])
    return respond(handler, dict(action=move[3], status=status, cell=dest,
                                 xyzMm=center_mm(floor, dest), pathMm=samples))
