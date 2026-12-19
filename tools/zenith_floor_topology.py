"""【模块职责】对已验证的整数高度地面复形做精确低星配对和 F2 持久同调。
【上游入口与下游输出】使用相同楼面邻接或明确的首方坡面证据；返回关键胞、梯度配对和正／无限条形。
【线程模型与不变量】全程用整数高度；平台破同值只确定处理顺序，不把相等高度改成斜坡。
【安全修改指南】只读分析，不改运行时边/门锁。不根据条形删原版空气墙，不声明完整 Morse–Smale。
"""
from collections import defaultdict
from dataclasses import dataclass

from zenith_explore_layout import Floor, VERSION, pair, require, token


ANALYSIS = "zenith-owned-height-complex-v1"
MAX_VERTICES = 1024


@dataclass(frozen=True)
class Cell:
    corners: tuple[int, ...]
    dimension: int
    height: int
    owner: int
    boundary: tuple[tuple[int, ...], ...]


def surface(document):
    floor = Floor(document)
    require(len(floor.floors) <= MAX_VERTICES, "topology vertex cap")
    mode = document["version"]
    require(mode in (VERSION, ANALYSIS), "unknown topology geometry")
    require(len(document["edges"]) <= len(floor.floors) * 4, "topology edge cap")
    edges = set()
    for item in document["edges"]:
        directed = pair(item)
        a, b = floor.edge(item)
        require(directed not in edges, "duplicate topology edge")
        rise = abs(floor.floors[a] - floor.floors[b])
        require(admissible(mode, a, b, directed, rise, floor.step), "unsupported topology edge or rise")
        edges.add(directed)
    if mode == VERSION:
        require(all((b, a) in edges for a, b in edges), "projection reverse edge missing")
    scope = "runtime-allowed-edges" if mode == VERSION else "authored-survey-only"
    return floor, {edge for edge in edges if edge[0] < edge[1]}, scope


def admissible(mode, start, end, order, rise, step):
    if mode == VERSION:
        return rise == 0
    # Author-supplied walking edge, not automatically generated from adjacent heights.
    return order == (start, end) and 2 * rise <= step


def cell(floor, corners, dimension, boundary=()):
    owner = max(corners, key=lambda vertex: (floor.floors[vertex], vertex))
    return Cell(corners, dimension, floor.floors[owner], owner, boundary)


def squares(floor, edges):
    for start in floor.floors:
        x, z = floor.point(start)
        if x + 1 >= floor.width or z + 1 >= floor.height:
            continue
        right, south = start + 1, start + floor.width
        corner = south + 1
        border = ((start, right), (start, south), (right, corner), (south, corner))
        if all(edge in edges for edge in border):
            yield cell(floor, (start, right, south, corner), 2, border)


def cubical(floor, edges):
    vertices = [cell(floor, (v,), 0) for v in floor.floors]
    lines = [cell(floor, (a, b), 1, ((a,), (b,))) for a, b in edges]
    universe = vertices + lines + list(squares(floor, edges))
    return sorted(universe, key=lambda item: (item.height, item.dimension, item.corners))


def boundary_indices(cells):
    index = {item.corners: i for i, item in enumerate(cells)}
    return [tuple(index[key] for key in item.boundary) for item in cells]


def remove_star(star, faces):
    pending = set(star)
    paired, critical = [], []
    while pending:
        match = free_pair(pending, faces)
        if match is None:
            # Canonical smallest dimension before corners (global order already sorts within the star).
            index = min(pending)
            critical.append(index)
            pending.remove(index)
        else:
            low, high = match
            paired.append((low, high))
            pending.remove(low)
            pending.remove(high)
    return paired, critical


def free_pair(pending, faces):
    for high in sorted(pending):
        remaining = [side for side in faces[high] if side in pending]
        if len(remaining) == 1:
            return (remaining[0], high)
    return None


def morse(cells, faces):
    buckets = defaultdict(list)
    for i, item in enumerate(cells):
        buckets[item.owner].append(i)
    pairs, critical = [], []
    for star in buckets.values():
        matched, unpaired = remove_star(star, faces)
        pairs.extend(matched)
        critical.extend(unpaired)
    return sorted(pairs), sorted(critical)


def interval(cells, birth, death=None):
    item = cells[birth]
    return dict(dimension=item.dimension, birthMm=item.height,
                deathMm=None if death is None else cells[death].height,
                birthCell=birth, deathCell=death)


def barcode(cells, boundaries):
    reduced = {}
    born = set()
    intervals = []
    for ending, border in enumerate(boundaries):
        column = set(border)
        while column and max(column) in reduced:
            column ^= reduced[max(column)]
        if column:
            birth = max(column)
            require(birth in born, "invalid F2 filtration")
            born.remove(birth)
            reduced[birth] = column
            if cells[birth].dimension < 2 and cells[birth].height < cells[ending].height:
                intervals.append(interval(cells, birth, ending))
        else:
            born.add(ending)
    intervals.extend(interval(cells, born_id) for born_id in sorted(born) if cells[born_id].dimension < 2)
    return sorted(intervals, key=lambda row: (row["dimension"], row["birthMm"], row["birthCell"]))


def catalog(cells):
    return [dict(vertices=item.corners, dimension=item.dimension, heightMm=item.height, owner=item.owner)
            for item in cells]


def analyze(document, source):
    floor, edges, scope = surface(document)
    cells = cubical(floor, edges)
    boundaries = boundary_indices(cells)
    matches, critical = morse(cells, boundaries)
    return dict(version="zenith-lower-star-f2-v1", scope=scope, inputSha256=source,
                stage=token(document["stage"]), sector=token(document["sector"]),
                integerHeightMm=True, cells=catalog(cells), pairs=matches, critical=critical,
                bars=barcode(cells, boundaries))
