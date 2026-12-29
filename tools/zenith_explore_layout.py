"""【模块职责】在明确授权的自制封闭地面图上编译保守的内部可探索步行通道。
【上游入口与下游输出】原地面方格和阻挡边的可信摘录；输出双端同序邻接、本机路线和交互行走。
【线程模型与不变量】每次只读新建，原图不动；每条放行边两端可站、可原路返回且不绕真门。
【安全修改指南】不接受商业地图或猜测拓扑，不用于放宽线上移动或进度门禁；未知保持原闭合。
"""
import argparse
from collections import deque
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


INPUT = "zenith-owned-sealed-floor-v1"
VERSION = "zenith-explore-layout-v1"
LIMIT = 8 * 1024 ** 2
MAX_SIDE = 64
PROTECTED = frozenset(("gate", "warp", "boundary", "unknown"))
ROLES = PROTECTED | {"interior-visual", "solid"}
IDENTITY = re.compile(r"[A-Za-z0-9_./-]{1,80}\Z")
SHA = re.compile(r"[0-9a-f]{64}\Z")


def require(ok, note):
    if not ok:
        raise ValueError(note)


def natural(value, lower, upper):
    require(type(value) is int and lower <= value <= upper, "invalid integer")
    return value


def pair(value):
    require(type(value) is list and len(value) == 2, "pair required")
    return tuple(value)


def distinct(items):
    result = {}
    for key, value in items:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def load(path, expected, tabular=False, tabs_only=False):
    require(SHA.fullmatch(expected) and path.is_file() and not path.is_symlink(), "expected trusted local file")
    with path.open("rb") as source:
        raw = source.read(LIMIT + 1)
    require(0 < len(raw) <= LIMIT and sha256(raw).hexdigest() == expected, "source digest or size mismatch")
    if tabular and raw.startswith((VERSION + "\n").encode("ascii")):
        return decode_tabs(raw)
    require(not tabs_only, "walk requires the canonical ASCII TSV layout")
    return json.loads(raw, object_pairs_hook=distinct)


def token(value):
    require(type(value) is str and IDENTITY.fullmatch(value), "invalid identity label")
    return value


class Floor:
    def __init__(self, data):
        self.width = natural(data["width"], 1, MAX_SIDE)
        self.height = natural(data["height"], 1, MAX_SIDE)
        self.step = natural(data["stepMm"], 1000, 2000)
        self.origin = [natural(value, -10 ** 8, 10 ** 8) for value in pair(data["originMm"])]
        self.floors = self.cells(data["cells"])

    def cells(self, rows):
        require(type(rows) is list and len(rows) <= self.width * self.height, "invalid floor count")
        cells = {}
        for row in rows:
            require(type(row) is dict and row.keys() == {"id", "floorMm"}, "unsupported surface")
            key = natural(row["id"], 0, self.width * self.height - 1)
            require(key not in cells, "duplicate floor")
            cells[key] = natural(row["floorMm"], -100_000, 100_000)
        require(cells, "no verified floor")
        return cells

    def point(self, key):
        return (key % self.width, key // self.width)

    def edge(self, values):
        a, b = pair(values)
        a = natural(a, 0, self.width * self.height - 1)
        b = natural(b, 0, self.width * self.height - 1)
        x, y = self.point(a)
        nx, ny = self.point(b)
        require(a in self.floors and b in self.floors and abs(x - nx) + abs(y - ny) == 1,
                "edge leaves verified adjacent ground")
        return (min(a, b), max(a, b))

    def ordinary(self, walls):
        edges = set()
        for cell, level in self.floors.items():
            for candidate in self.forward(cell):
                if self.floors.get(candidate) == level and (cell, candidate) not in walls:
                    edges.add((cell, candidate))
        return edges

    def forward(self, key):
        x, y = self.point(key)
        if x + 1 < self.width:
            yield key + 1
        if y + 1 < self.height:
            yield key + self.width

    def inside(self, edge):
        return all(self.inner_point(*self.point(key)) for key in edge)

    def inner_point(self, x, y):
        return 2 <= x < self.width - 2 and 2 <= y < self.height - 2

    def nearby(self, edge, guard):
        x, y = self.center2(edge)
        gx, gy = self.center2(guard)
        # Doubled edge midpoints: add both half-edge lengths and 450 mm of body clearance.
        return max(abs(gx - x), abs(gy - y)) * self.step <= 5900 + 2 * self.step

    def center2(self, edge):
        ax, ay = self.point(edge[0])
        bx, by = self.point(edge[1])
        return (ax + bx, ay + by)


def wall_map(floor, rows):
    require(type(rows) is list and len(rows) <= 2 * len(floor.floors), "invalid wall count")
    walls = {}
    labels = set()
    for row in rows:
        require(row.keys() == {"id", "edge", "role"}, "unsupported obstruction geometry")
        label, role = token(row["id"]), row["role"]
        edge = floor.edge(row["edge"])
        require(role in ROLES and label not in labels and edge not in walls, "ambiguous obstruction")
        walls[edge] = (label, role)
        labels.add(label)
    return walls


def adjacency(cells, edges):
    graph = {key: set() for key in cells}
    for a, b in edges:
        graph[a].add(b)
        graph[b].add(a)
    return graph


def reach(graph, start):
    previous = {start: None}
    queue = deque([start])
    while queue:
        current = queue.popleft()
        for other in sorted(graph[current]):
            if other not in previous:
                previous[other] = current
                queue.append(other)
    return previous


def components(graph):
    labels = {}
    for key in sorted(graph):
        if key not in labels:
            labels.update(dict.fromkeys(reach(graph, key), key))
    return labels


def would_bypass(graph, guards, closed):
    after = components(graph)
    return any(closed[a] != closed[b] and after[a] == after[b] for a, b in guards)


def candidate_open(floor, edge, guards, graph, trunk, initial):
    a, b = edge
    if floor.floors[a] != floor.floors[b] or not floor.inside(edge):
        return False
    if any(floor.nearby(edge, locked) for locked in guards):
        return False
    access = reach(graph, trunk)
    if (a in access) == (b in access):
        return False
    graph[a].add(b)
    graph[b].add(a)
    extra = len(reach(graph, trunk)) - len(access)
    if extra * floor.step ** 2 >= 3_000_000 and not would_bypass(graph, guards, initial):
        return True
    graph[a].remove(b)
    graph[b].remove(a)
    return False


def openings(floor, walls, trunk, active):
    edges = floor.ordinary(walls)
    graph = adjacency(floor.floors, edges)
    removed = []
    guards = [edge for edge, (_, role) in walls.items() if role in PROTECTED]
    initial = components(graph)
    if active:
        editable = sum(role == "interior-visual" for _, role in walls.values())
        require(editable <= 64, "author obstruction review scope exceeds local cap")
        for edge, (name, role) in sorted(walls.items()):
            if role == "interior-visual" and candidate_open(floor, edge, guards, graph, trunk, initial):
                removed.append(name)
                edges.add(edge)
    return edges, removed


def projected(data, source_sha, active):
    fields = {"version", "stage", "sector", "width", "height", "stepMm", "originMm", "cells", "walls", "trunk"}
    require(type(data) is dict and data.keys() == fields
            and data["version"] == INPUT, "owned sealed floor required")
    floor = Floor(data)
    trunk = natural(data["trunk"], 0, floor.width * floor.height - 1)
    require(trunk in floor.floors, "main route anchor lacks verified floor")
    walls = wall_map(floor, data["walls"])
    edges, removed = openings(floor, walls, trunk, active)
    directed = []
    for a, b in edges:
        directed.extend(((a, b), (b, a)))
    cells = [dict(id=key, floorMm=height) for key, height in sorted(floor.floors.items())]
    return dict(version=VERSION, stage=token(data["stage"]), sector=token(data["sector"]),
                sourceSha256=source_sha, width=floor.width, height=floor.height,
                stepMm=floor.step, originMm=floor.origin, cells=cells,
                edges=sorted(directed), removed=sorted(removed))


def text_row(*values):
    return "\t".join(map(str, values))


def encode_tabs(data):
    lines = [VERSION, text_row("scope", data["stage"], data["sector"], data["sourceSha256"])]
    lines.append(text_row("grid", data["width"], data["height"], data["stepMm"], *data["originMm"]))
    lines.extend(text_row("cell", row["id"], row["floorMm"]) for row in data["cells"])
    lines.extend(text_row("edge", *edge) for edge in data["edges"])
    lines.extend(text_row("removed", name) for name in data["removed"])
    return ("\n".join(lines) + "\n").encode("ascii")


def tab_scope(lines):
    require(len(lines) >= 4 and lines[0] == [VERSION], "invalid navigation header")
    scope, stage, sector, source = lines[1]
    grid, width, height, step, x, z = lines[2]
    require(scope == "scope" and grid == "grid" and SHA.fullmatch(source), "invalid navigation scope")
    return dict(version=VERSION, stage=token(stage), sector=token(sector), sourceSha256=source,
                width=int(width), height=int(height), stepMm=int(step), originMm=[int(x), int(z)],
                cells=[], edges=[], removed=[])


def append_tab_row(data, fields):
    kind, *values = fields
    if kind == "cell":
        identity, height = pair(values)
        data["cells"].append(dict(id=int(identity), floorMm=int(height)))
    elif kind == "edge":
        source, target = pair(values)
        data["edges"].append([int(source), int(target)])
    elif kind == "removed" and len(values) == 1:
        data["removed"].append(token(values[0]))
    else:
        raise ValueError("unknown navigation row")


def decode_tabs(raw):
    lines = [line.split("\t") for line in raw.decode("ascii").splitlines()]
    require(len(lines) <= 5 * MAX_SIDE ** 2 + 67, "too many projection lines")
    data = tab_scope(lines)
    for fields in lines[3:]:
        append_tab_row(data, fields)
    ids = [cell["id"] for cell in data["cells"]]
    require(ids == sorted(set(ids)) and data["edges"] == sorted(data["edges"]), "unsorted navigation rows")
    names = data["removed"]
    require(names == sorted(set(names)), "repeated or unsorted obstacle removal")
    require(encode_tabs(data) == raw, "noncanonical ASCII layout")
    return data


def verified_graph(data, stage, sector):
    require(data["version"] == VERSION and data["stage"] == stage and data["sector"] == sector, "wrong sector")
    floor = Floor(data)
    received = set()
    require(len(data["edges"]) <= 4 * len(floor.floors), "too many route edges")
    for raw in data["edges"]:
        edge = pair(raw)
        a, b = floor.edge(raw)
        require(edge not in received and floor.floors[a] == floor.floors[b], "unsafe route edge")
        received.add(edge)
    require(all((b, a) in received for a, b in received), "incomplete reverse route")
    return floor, adjacency(floor.floors, received)


def route(data, stage, sector, start, goal):
    floor, graph = verified_graph(data, stage, sector)
    require(start in floor.floors and goal in floor.floors, "unknown floor endpoint")
    previous = reach(graph, start)
    if goal not in previous:
        return []
    result = []
    current = goal
    while current is not None:
        result.append(current)
        current = previous[current]
    return result[::-1]


DIRECTIONS = {"N": (0, -1), "E": (1, 0), "S": (0, 1), "W": (-1, 0)}


def center_mm(floor, key):
    x, z = floor.point(key)
    half = floor.step / 2
    return (floor.origin[0] + x * floor.step + half, floor.floors[key],
            floor.origin[1] + z * floor.step + half)


def stride(floor, graph, start, command):
    if command not in DIRECTIONS:
        return start, "unknown", ()
    dx, dz = DIRECTIONS[command]
    x, z = floor.point(start)
    x, z = x + dx, z + dz
    if not (0 <= x < floor.width and 0 <= z < floor.height):
        return start, "boundary", ()
    target = z * floor.width + x
    if target not in graph[start] or start not in graph[target]:
        return start, "closed", ()
    a, b = center_mm(floor, start), center_mm(floor, target)
    # 同一层相邻格的中心和公共边交点，单位毫米；没有跨格跳跃。
    midpoint = tuple((left + right) / 2 for left, right in zip(a, b, strict=True))
    return target, "moved", (a, midpoint, b)


def walk(data, args, source, emit):
    require(not data["removed"] or args.enable_author_exploration,
            "layout has author openings; pass --enable-author-exploration to opt in")
    floor, graph = verified_graph(data, args.stage, args.sector)
    current = args.start
    require(current in floor.floors, "unknown walk start")
    emit(dict(stage=args.stage, sector=args.sector, sourceSha256=data["sourceSha256"],
              layoutSha256=args.sha256, cell=current, xyzMm=center_mm(floor, current),
              controls="N/E/S/W, Q exits"))
    for _ in range(4096):
        raw = source.readline(16)
        if not raw:
            return
        require(len(raw) < 16 or raw.endswith("\n"), "overlong local walk command")
        command = raw.strip().upper()
        if command == "Q":
            return
        current, status, samples = stride(floor, graph, current, command)
        emit(dict(action=command, status=status, cell=current, xyzMm=center_mm(floor, current), pathMm=samples))
    raise ValueError("local walk step limit reached")


def options(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    build = modes.add_parser("compile")
    query = modes.add_parser("route")
    walking = modes.add_parser("walk", help="step through a trusted local ASCII layout using stdin N/E/S/W, Q")
    topology = modes.add_parser("topology", help="exact lower-star and F2 persistence on trusted terrain")
    for branch in (build, query, walking, topology):
        branch.add_argument("--input", type=Path, required=True)
        branch.add_argument("--sha256", required=True)
    build.add_argument("--output", type=Path, required=True)
    build.add_argument("--format", choices=("json", "tsv"), default="tsv")
    build.add_argument("--enable-author-exploration", action="store_true")
    for branch in (query, walking):
        branch.add_argument("--stage", required=True)
        branch.add_argument("--sector", required=True)
        branch.add_argument("--start", type=int, required=True)
    query.add_argument("--goal", type=int, required=True)
    walking.add_argument("--enable-author-exploration", action="store_true")
    parser.set_defaults(handler=run)


def register(commands):
    options(commands.add_parser("explore-layout", help="compile and use an owned sealed exploration layout"))


def compile_projection(args, document):
    projection = projected(document, args.sha256, args.enable_author_exploration)
    if args.format == "tsv":
        encoded = encode_tabs(projection)
    else:
        encoded = (json.dumps(projection, separators=(",", ":"), sort_keys=True) + "\n").encode()
    with args.output.open("xb") as stream:
        stream.write(encoded)
    print(json.dumps(dict(sha256=sha256(encoded).hexdigest(), removed=projection["removed"])))


def run(args):
    try:
        document = load(args.input, args.sha256, args.mode != "compile", tabs_only=args.mode == "walk")
        if args.mode == "compile":
            compile_projection(args, document)
            return 0
        if args.mode == "walk":
            walk(document, args, sys.stdin, lambda row: print(json.dumps(row), flush=True))
            return 0
        if args.mode == "topology":
            from zenith_floor_topology import analyze

            report = analyze(document, args.sha256)
            print(json.dumps(report, separators=(",", ":"), sort_keys=True))
            return 0
        path = route(document, args.stage, args.sector, args.start, args.goal)
        print(json.dumps(dict(path=path)))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"explore-layout: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    options(cli)
    raise SystemExit(run(cli.parse_args()))
