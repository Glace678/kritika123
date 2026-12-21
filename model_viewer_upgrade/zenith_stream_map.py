"""【模块职责】在回环工坊展示操作者预先固定的一两份压缩地图。
【上游入口与下游输出】槽位交给生产 read_layout 验 CHD/LZ4/CRC、原图 SHA 和 FE126。
【线程模型与不变量】每次只解码一个地图；图、网格、贴图及效果键使用同一只读缓存视图。
【安全修改指南】默认关闭；不接收客户端路径、不回源、不赋予通行权。失配不显示旧图。
"""
from dataclasses import dataclass, replace
from functools import partial
from math import hypot
import json
from pathlib import Path
import re
import struct

from kritika_client_toolkit.fast_streaming.chd_hash import canonical
from kritika_client_toolkit.fast_streaming.chd_pack import ResourceCache
from zenith_streamed_map import read_layout_in_cache
from zenith_explore_layout import center_mm
import zenith_stream_mesh
import zenith_stream_surface


ROOT = Path(__file__).resolve().parent
PAGE = "/zenith/stream-map"
WIRE = PAGE + "/layout"
MANIFEST = PAGE + "/maps"
LAYOUT_ROUTES = {WIRE: 0, WIRE + "/0": 0, WIRE + "/1": 1}
ASSETS = {
    PAGE: ("zenith_stream_map.html", "text/html; charset=utf-8"),
    "/zenith-stream-map.js": ("zenith_stream_map.js", "application/javascript; charset=utf-8"),
}
PHASE18_STREAM_PARTS = (
    "catalog", "climate", "display", "effects", "ground",
    "material", "mesh", "project", "session", "splash",
    "walk",
)
ASSETS.update({
    "/zenith-stream-" + part.replace("_", "-") + ".js":
        ("zenith_stream_" + part + ".js", "application/javascript; charset=utf-8")
    for part in PHASE18_STREAM_PARTS
})
JSON = "application/json; charset=utf-8"
LOAD_ERRORS = (ValueError, OSError, LookupError, RuntimeError, OverflowError, struct.error, RecursionError)


@dataclass(frozen=True)
class Selection:
    cache: Path
    maps: tuple
    effects: tuple = ()
    meshes: tuple = ()
    walk: tuple | None = None

    def load(self, slot):
        key, expected = self.maps[slot]
        with ResourceCache(self.cache) as reader:
            attach = partial(zenith_stream_mesh.attach, reader=reader, profiles=self.meshes)
            result = read_layout_in_cache(reader, key, expected, spatial=True, decorate=attach)
            bind_effects(result, self.effects, reader.index)
        bind_walk(result, self.walk)
        encoded = json_bytes(result)
        if len(encoded) > 4 * 1024 ** 2:
            raise ValueError("layout too large for the local browser")
        return encoded


def warp_warm_target(stream, source, floor, modes, selected):
    cell_text, key, digest = selected
    target = (key, digest)
    if len(stream.maps) != 2 or target not in stream.maps or target == source:
        raise ValueError("Warp warmup requires the other pinned author map")
    if re.fullmatch(r"[0-9]{1,5}", cell_text) is None or int(cell_text) not in floor.floors:
        raise ValueError("Unknown warp approach cell")
    cell = int(cell_text)
    edges = [row["edge"] for row in modes["closed"][2]["topology"]
             if row["role"] == "warp" and not row["opened"] and cell in row["edge"]]
    if len(edges) != 1:
        raise ValueError("Warp approach needs one unambiguous protected author warp edge")
    edge = edges[0]
    for _, graph, _, _ in modes.values():
        if edge[1] in graph[edge[0]]:
            raise ValueError("Warp warmup cannot bind an open edge")
    return dict(cell=cell, edge=edge, slot=stream.maps.index(target), key=key, sha256=digest)


def bind_author_walk(stream, modes, args, warp_warm=None, surface=None):
    if args is None:
        if warp_warm is not None or surface is not None:
            raise ValueError("Warp warmup and surface walking need a pinned author walk")
        return stream
    key, map_sha, source_sha = args
    if stream is None or (key, map_sha) not in stream.maps or not modes:
        raise ValueError("Author walk needs an explicitly pinned cached map and layout")
    # The streamed view binds floor anchors; stride still uses the complete graph and grade.
    floor, _, info, _grade = modes["closed"]
    if "topology" not in info or source_sha != info["sourceSha256"]:
        raise ValueError("Author walk needs the matching source topology SHA-256")
    expected = {f"author/walk/{cell}.modelinfo": to_map_meters(center_mm(floor, cell))
                for cell in floor.floors}
    open_digest = modes["open"][2]["layoutSha256"] if "open" in modes else None
    wire = dict(sourceSha256=source_sha, closed=info["layoutSha256"], opened=open_digest,
                cell=info["start"], xyzMm=info["xyzMm"])
    wire["dualAscent"] = {mode: world_ascent(row[2].get("dualAscent"), expected)
                          for mode, row in modes.items()}
    if warp_warm is not None:
        wire["warpWarm"] = warp_warm_target(stream, (key, map_sha), floor, modes, warp_warm)
    surface_spec = None if surface is None else zenith_stream_surface.select(surface, modes["closed"][1])
    return replace(stream, walk=((key, map_sha), expected, wire, surface_spec))


def ascent_center(cells, anchors):
    corners = [anchors[f"author/walk/{cell}.modelinfo"] for cell in cells]
    return [sum(axis) / len(corners) for axis in zip(*corners, strict=True)]


def world_ascent(layer, anchors):
    if not layer or not layer["edges"]:
        return []
    branches = []
    for edge in layer["edges"]:
        for branch in edge["branches"]:
            points = [ascent_center(cell, anchors) for cell in branch["points"]]
            branches.append(dict(points=points, endpoint=branch["endpoint"]))
    return branches


def to_map_meters(point):
    values = tuple(value / 1000 for value in point)
    return struct.unpack("<3f", struct.pack("<3f", *values))


def bind_walk(layout, profile):
    if profile is None:
        return
    key, expected, wire, surface = profile
    if key != (layout["map"], layout["sourceSha256"]):
        return
    anchored = {}
    for row in layout["objects"]:
        name = row["resource"]
        if not name.startswith("author/walk/"):
            continue
        if name not in expected or name in anchored:
            raise ValueError("Unknown or duplicate author walk marker")
        anchored[name] = tuple(row["position"])
    if anchored != expected:
        raise ValueError("Cached author walk markers do not match the verified floor")
    layout["authorWalk"] = dict(wire, water=wet_cells(anchored, layout.get("authoredEffects", ())))
    if surface is not None:
        layout["authorWalk"]["surface"] = zenith_stream_surface.bind(layout, surface, anchored)


def wet_cells(anchors, effects):
    pools = [effect for effect in effects if effect["kind"] == "water-splash"]
    result = {}
    for name, (x, y, z) in anchors.items():
        matches = []
        for effect in pools:
            px, py, pz = effect["position"]
            if y == py and hypot(x - px, z - pz) <= effect["radius"]:
                matches.append(effect)
        if len(matches) == 1:
            pool = matches[0]
            cell = name.rsplit("/", 1)[1].split(".", 1)[0]
            result[cell] = dict(radius=pool["radius"], strength=pool["strength"])
    return result


def json_bytes(value):
    return json.dumps(value, allow_nan=False, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def cache_has(lookup, resource):
    try:
        lookup.locate(resource)
    except KeyError:
        return False
    return True


def bind_effects(result, profiles, lookup):
    records = {row["index"]: row for row in result["environment"]}
    compiled, suppressed = [], 0
    identity = result["map"], result["sourceSha256"]
    for map_id, index, resource, kind, radius, strength in profiles:
        if map_id != identity:
            continue
        record = records.get(index)
        if record is None or record["resource"] != resource:
            raise ValueError("author effect does not match the verified emitter index and resource")
        entry = dict(index=index, resource=resource, position=record["position"],
                     kind=kind, radius=radius, strength=strength)
        if kind == "missing-author-beacon":
            if cache_has(lookup, resource):
                suppressed += 1
                continue
            entry["fallback"] = "absent-from-local-cache"
        compiled.append(entry)
    if compiled:
        result["authoredEffects"] = compiled
    if suppressed:
        result["authorFallbackSuppressed"] = suppressed


def unique_fields(items):
    value = dict(items)
    if len(value) != len(items):
        raise ValueError("repeated author effect key")
    return value


def effects_manifest(source, maps):
    if source is None:
        return ()
    if not source.is_file() or source.is_symlink():
        raise ValueError("provide a local plain author effect JSON")
    with source.open("rb") as stream:
        data = stream.read(16385)
    if not 0 < len(data) <= 16384:
        raise ValueError("author effect JSON size")
    document = json.loads(data, object_pairs_hook=unique_fields)
    if not isinstance(document, dict) or document.keys() != {"format", "emitters"}:
        raise ValueError("author effect schema")
    entries = document["emitters"]
    if (document["format"] != "zenith-author-map-fx-v1" or not isinstance(entries, list)
            or not 1 <= len(entries) <= 16):
        raise ValueError("author effect count or version")
    result, seen = [], set()
    for row in entries:
        profile = effect_entry(row, maps)
        selection = profile[:2]
        if selection in seen:
            raise ValueError("ambiguous author emitter assignment")
        seen.add(selection)
        result.append(profile)
    return tuple(result)


def effect_entry(row, maps):
    fields = {"map", "sha256", "index", "resource", "kind", "radius", "strength"}
    if not isinstance(row, dict) or row.keys() != fields:
        raise ValueError("unknown author effect field")
    map_id = (row["map"], row["sha256"])
    index, resource, kind = row["index"], row["resource"], row["kind"]
    radius, strength = row["radius"], row["strength"]
    if map_id not in maps or type(index) is not int or not 0 <= index < 4096:
        raise ValueError("author effect needs a pinned map and emitter")
    if not isinstance(resource, str) or resource != canonical(resource) or not resource.endswith(".effectinfo"):
        raise ValueError("invalid author effect resource key")
    if kind not in ("warm-light", "water-splash", "missing-author-beacon"):
        raise ValueError("unrecognized author effect kind")
    if type(radius) not in (int, float) or not .1 <= radius <= 12:
        raise ValueError("author effect radius outside preview bounds")
    if type(strength) not in (int, float) or not .05 <= strength <= .8:
        raise ValueError("author effect strength outside preview bounds")
    if kind == "missing-author-beacon" and (not resource.startswith("effect/author/") or radius > 3):
        raise ValueError("Missing effect fallback is limited to bounded first-party markers")
    return map_id, index, resource, kind, radius, strength


def arguments(parser):
    parser.add_argument("--stream-map-author-walk", nargs=3, metavar=("KEY", "MAP_SHA256", "SOURCE_SHA256"),
                        help="require exact first-party map floor markers for an existing author walk")
    parser.add_argument("--stream-map-warp-warm", nargs=3, metavar=("CELL", "TARGET_KEY", "TARGET_SHA256"),
                        help="bind one closed author warp approach to the other pinned preview")
    parser.add_argument("--stream-map-surface-step", nargs=5,
                        metavar=("START", "END", "OBJECT", "FACE_A", "FACE_B"),
                        help="opt in to one exact two-face author surface step")
    parser.add_argument("--stream-map-cache", type=Path, help="private local CHD cache")
    parser.add_argument("--stream-map-key", help="explicit canonical .exportedmap resource key")
    parser.add_argument("--stream-map-sha256", help="trusted original map SHA-256")
    parser.add_argument("--stream-map-extra", nargs=2, metavar=("KEY", "SHA256"),
                        help="optional second fixed map from the same cache")
    parser.add_argument("--stream-map-fx", type=Path, help="optional author effect JSON for exact local emitters")
    parser.add_argument("--stream-map-meshes", type=Path,
                        help="optional author mesh JSON for exact local placements")


def options(args):
    return (args.stream_map_cache, args.stream_map_key, args.stream_map_sha256,
            args.stream_map_extra, args.stream_map_fx, args.stream_map_meshes)


def validate_map(key, expected):
    if not 0 < len(key) <= 512 or key != canonical(key) or not key.endswith(".exportedmap"):
        raise ValueError("select a canonical .exportedmap resource key")
    if re.fullmatch(r"[0-9a-f]{64}", expected) is None:
        raise ValueError("provide the trusted original map SHA-256")
    return key, expected


def configure(cache, key, expected, extra=None, effects=None, meshes=None):
    parts = cache, key, expected
    if not any(parts) and extra is None and effects is None and meshes is None:
        return None
    if not all(parts):
        raise ValueError("provide all three --stream-map-* options")
    maps = (validate_map(key, expected),)
    if extra is not None:
        second = validate_map(*extra)
        if second[0] == key:
            raise ValueError("the second map must have a distinct resource key")
        maps += (second,)
    return Selection(cache, maps, effects_manifest(effects, maps), zenith_stream_mesh.entries(meshes, maps))


def reply_map(handler, selection, slot):
    if slot >= len(selection.maps):
        return handler.send_error(404)
    try:
        payload = selection.load(slot)
    except LOAD_ERRORS:
        return handler.reply(b'{"error":"layout unavailable"}', JSON, status=422)
    return handler.reply(payload, JSON)


def get(handler):
    asset = ASSETS.get(handler.path)
    slot = LAYOUT_ROUTES.get(handler.path)
    listing = handler.path == MANIFEST
    if asset is None and slot is None and not listing:
        return False
    selection = handler.server.zenith_stream_map
    if selection is None:
        handler.send_error(404)
    elif slot is not None:
        reply_map(handler, selection, slot)
    elif listing:
        handler.reply(json_bytes(selection.maps), JSON)
    else:
        name, kind = asset
        handler.reply((ROOT / name).read_bytes(), kind)
    return True
