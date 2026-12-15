# 【模块职责】将已有水域导航四边形按地图、水面层和格距复原为带边界的局部浅水区。
# 【上游入口与下游输出】physics water-zones 读取版本 2 的水域目录及可选实录源，产生每层水量与渲染用状态。
# 【线程模型与不变量】每层独立，缺失单元是无通量边界，不跨洞、不填充假池；高度相对各层 surfaceY。
# 【安全修改指南（供人类与轻量 AI 阅读）】运行 zenith_physics_tests/catalog_check.py 核对来源、掩码和激励传播。
from collections import Counter, defaultdict
import ctypes as ct
import hashlib
import json
import math
from pathlib import PurePosixPath
import re

from zenith_physics import WaterCell, WaterPointer, integer, number


def manifest(source):
    index = {row["path"]: row for row in source["index"]}
    maps = {row["map"]: row for row in source["maps"]}
    if source["version"] != 2 or not maps or len(index) != len(maps):
        raise ValueError("invalid catalog version or count")
    unique = len(index) == len(source["index"]) and len(maps) == len(source["maps"])
    if len(maps) != source["decodedMaps"] or not unique:
        raise ValueError("duplicate or omitted map")
    for name, item in maps.items():
        path = item["path"]
        if PurePosixPath(path).stem != name or not path.endswith(".exportedmap"):
            raise ValueError("map name and path disagree")
        if not re.fullmatch("[0-9a-f]{64}", item["sha256"]) or index[path]["sha256"] != item["sha256"]:
            raise ValueError("map identity disagreement")
        if type(index[path]["verified"]) is not bool:
            raise ValueError("invalid map verification status")
    expected = {name: integer(item["zones"], 1, 1000000) for name, item in maps.items()}
    actual = Counter(zone["map"] for zone in source["zones"])
    if expected != dict(actual):
        raise ValueError("map and zone counts disagree")
    return index, maps


def geometry(zone):
    points = zone["polygon"]
    heights = zone["depth"]
    surface = number(zone["surfaceY"])
    if len(points) != 4 or len(heights) != 4 or any(len(point) != 2 for point in points):
        raise ValueError("only native rectangular tiles are supported")
    depths = tuple(number(height) for height in heights)
    spacing = number(points[1][0]) - number(points[0][0])
    if not 1.e-5 <= spacing <= 1.e6 or max(depths) <= 0:
        raise ValueError("empty or degenerate zone")
    x, z = (round(number(value) / spacing) for value in points[0])
    corners = ((x, z), (x + 1, z), (x + 1, z + 1), (x, z + 1))
    for point, (column, row) in zip(points, corners):
        dx = number(point[0]) - spacing * column
        dz = number(point[1]) - spacing * row
        if max(abs(dx), abs(dz)) > 1.e-6 * spacing:
            raise ValueError("zone does not align with its declared lattice")
    return (zone["map"], surface, spacing), corners, depths


def lattice(source):
    layers = defaultdict(dict)
    nodes = defaultdict(dict)
    partial = 0
    for zone in source["zones"]:
        key, corners, depths = geometry(zone)
        if corners[0] in layers[key]:
            raise ValueError("duplicate water tile")
        for position, depth in zip(corners, depths):
            previous = nodes[key].setdefault(position, depth)
            if abs(previous - depth) > 1.e-7:
                raise ValueError("conflicting shared depth")
        # 原始深度为四角有符号值；在双线性中心取样，保留高于水面的干岸，不把绝对值当水深。
        layers[key][corners[0]] = math.fsum(depths) / 4
        partial += min(depths) <= 0
    return layers, sum(len(group) for group in nodes.values()), partial


def region_entry(api):
    entry = api.library.kpu_water_region
    entry.argtypes = (
        WaterPointer, ct.c_uint32, ct.c_uint32, ct.c_double, ct.c_double,
        WaterPointer, ct.c_uint32, ct.POINTER(ct.c_uint8),
    )
    entry.restype = ct.c_int
    return entry


def build_grid(tiles):
    left = min(x for x, _ in tiles)
    top = min(z for _, z in tiles)
    width = max(x for x, _ in tiles) - left + 1
    height = max(z for _, z in tiles) - top + 1
    if not 2 <= width <= 256 or not 2 <= height <= 256:
        raise ValueError("native layer outside supported 2..256 extent")
    labels = {point: (point[1] - top) * width + point[0] - left for point in tiles}
    cells = (WaterCell * (height * width))()
    mask = (ct.c_uint8 * len(cells))()
    for coord, depth in tiles.items():
        index = labels[coord]
        mask[index] = 1
        cells[index] = WaterCell(max(0., depth), 0., 0., -depth)
    return width, height, labels, cells, mask


def apply_sources(labels, cells, sources):
    for event in sources:
        point = integer(event["x"], 0, 1000000), integer(event["z"], 0, 1000000)
        if point not in labels:
            raise ValueError("water source outside supported region")
        target = cells[labels[point]]
        if target.h <= 0:
            raise ValueError("water source on dry cell")
        target.hu += number(event["hu"])
        target.hv += number(event["hv"])


def measure(key, tiles, entry, sources, settings, wading=None):
    name, surface, spacing = key
    width, height, labels, cells, mask = build_grid(tiles)
    scratch = (WaterCell * len(cells))()
    apply_sources(labels, cells, sources if wading is None else wading.pulses)
    initial = math.fsum(cells[index].h for index in labels.values())
    initial_dry = sum(cells[index].h == 0 for index in labels.values())
    for tick in range(settings["steps"]):
        if wading and tick in wading.frames:
            success = wading.step(tick, width, height, cells, scratch, mask)
        else:
            success = entry(cells, width, height, spacing, settings["seconds"], scratch, len(cells), mask)
        if not success:
            raise ArithmeticError(f"layer {key}: shallow water rejected step {tick + 1}")
    final = math.fsum(cells[index].h for index in labels.values())
    relative = abs(final - initial) / initial if initial else abs(final)
    if relative >= 1.e-12:
        raise ArithmeticError(f"water quantity drift: {relative}")
    active = [cells[index] for index in labels.values()]
    peak = max((math.hypot(cell.hu, cell.hv) / cell.h for cell in active if cell.h > 0), default=0.)
    changed = sum(cell.hu != 0 or cell.hv != 0 for cell in active)
    if any(cells[i].h or cells[i].hu or cells[i].hv for i, value in enumerate(mask) if not value):
        raise ArithmeticError("flow leaked outside supplied geometry")
    result = {
        "map": name, "surfaceY": surface, "spacing": spacing, "width": width, "height": height,
        "zones": len(tiles), "source_count": len(sources), "initial_center_dry": initial_dry,
        "volume_m3": final * spacing * spacing, "relative_drift": relative, "peak_speed_m_s": peak,
        "min_h": min(cell.h for cell in active), "moving": changed,
        "state_sha256": hashlib.sha256(bytes(mask) + bytes(cells)).hexdigest(),
    }
    if wading:
        result["footsteps"] = wading.report()
    if settings["emit_cells"]:
        result["cells"] = [
            {"x": coord[0], "z": coord[1], "state": cells[index].values()} for coord, index in labels.items()
        ]
    return result


def solve_catalog(api, source, events, settings):
    index, maps = manifest(source)
    layers, vertices, partial = lattice(source)
    grouped = defaultdict(list)
    for event in events:
        key = event["map"], number(event["surfaceY"]), number(event["spacing"])
        if key not in layers:
            raise ValueError("unrecognized map, layer or spacing")
        grouped[key].append(event)
    entry = region_entry(api)
    rows = []
    for key, tiles in sorted(layers.items()):
        wading = None
        if any("sole" in event for event in grouped[key]):
            from zenith_physics_wading import Wading
            wading = Wading(api, key, tiles, grouped[key], settings)
        row = measure(key, tiles, entry, grouped[key], settings, wading)
        row["declared_map_sha256"] = maps[key[0]]["sha256"]
        rows.append(row)
    return {
        "maps": len(maps), "zones": len(source["zones"]), "shared_lattice_vertices": vertices,
        "partly_wet_polygons": partial, "layers": rows, "input_verified_flags": sum(
            item["verified"] for item in index.values()
        ),
        "scope": "provided_zone_centers_closed_on_missing_tiles_not_whole_map",
        "steps": settings["steps"], "seconds_per_step": settings["seconds"],
    }


def archive_maps(path):
    records = {}
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for line in source:
            digest.update(line)
            if b".exportedmap" not in line.lower():
                continue
            item = json.loads(line)
            name = item["path"].lower()
            if not name.endswith(".exportedmap"):
                continue
            if name in records:
                raise ValueError("duplicate archive path")
            records[name] = item
    return records, digest.hexdigest()


def match_map(item, archive):
    name = "kritika_test/resource/applemain/maps/" + item["path"].lower()
    record = archive.get(name)
    if record is None:
        return "MISSING", None
    if record.get("sha256") != item["sha256"]:
        return "VERSION_MISMATCH", record
    if record.get("roundtrip") is not True or len(record.get("grid", [])) != 4:
        return "DECODE_MISSING", record
    return "MATCH", record


def check_archive(source, path):
    records, digest = archive_maps(path)
    index, _ = manifest(source)
    failures = {}
    for item in index.values():
        status, _ = match_map(item, records)
        if status != "MATCH":
            failures[item["path"]] = status
    if failures:
        raise ValueError("refusing mismatched water assets: " + json.dumps(failures, sort_keys=True))
    return digest


def run_catalog(api, source, args):
    digest = check_archive(source, args.inventory) if args.inventory else None
    events = json.loads(args.sources.read_text(encoding="utf-8")) if args.sources else []
    if not isinstance(events, list):
        raise ValueError("provide an array of water sources")
    settings = dict(steps=integer(args.steps, 1, 10000), seconds=number(args.seconds), emit_cells=args.emit_cells)
    result = solve_catalog(api, source, events, settings)
    result["verified_inventory_sha256"] = digest
    return result
