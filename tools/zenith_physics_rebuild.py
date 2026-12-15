# 【模块职责】从每张指定的真实 FE126 原图重建水域清单，明确列出与旧目录不同的版本。
# 【上游入口与下游输出】physics water-refresh 读取旧索引、只读原图目录、独立扫描清单，输出新的版本 2 清单。
# 【线程模型与不变量】一次只展开一张图，须同时通过原图 SHA、原地往返、格点和水面核验，绝不就地覆盖旧目录。
# 【安全修改指南（供人类与轻量 AI 阅读）】水域相同不代表整图相同。版本切换前检查逐图差异和旧目录拒绝用例。
from collections import defaultdict
import hashlib
import json
import re

from p9_map_water_unlocker import Map, prepare_water_zones
from zenith_physics_catalog import archive_maps, manifest, match_map, solve_catalog


def digest(zones):
    text = json.dumps(zones, allow_nan=False, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def decode(folder, old, prior, inventory):
    name = old["map"]
    path = old["path"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
        raise ValueError("unsupported map basename")
    file = folder / (name + ".exportedmap")
    if file.is_symlink() or not file.is_file() or file.stat().st_size > 256 << 20:
        raise ValueError(f"expected original map {file.name}")
    source = file.read_bytes()
    current = hashlib.sha256(source).hexdigest()
    status, record = match_map(dict(path=path, sha256=current), inventory)
    if status != "MATCH" or record["size"] != len(source):
        raise ValueError(f"{path}: inventory rejection {status}")
    model = Map(source)
    if model.sha != current or list(model.terrain()[:4]) != record["grid"] or model.dump() != source:
        raise ValueError(f"{path}: map roundtrip or grid mismatch")
    count = len(model.array("ExportedWater", "Pools"))
    cells = list(model.pools())
    zones = prepare_water_zones(model, cells, name, 1.2)
    if not count or not cells or not zones:
        raise ValueError(f"{path}: no usable native pools")
    same_map = old["sha256"] == current
    same_geometry = prior == zones
    if same_map and not same_geometry:
        raise ValueError(f"{path}: parser disagreement on identical bytes")
    item = dict(path=path, pools=count, sha256=current, verified=True)
    row = dict(map=name, path=path, pools=len(cells), zones=len(zones), sha256=current)
    delta = dict(
        map=name, old_sha256=old["sha256"], current_sha256=current, map_identical=same_map,
        prior_zone_sha256=digest(prior), current_zone_sha256=digest(zones), geometry_identical=same_geometry,
        original_bytes=len(source), roundtrip=True, grid=record["grid"], excluded=model.excluded,
    )
    return item, row, zones, delta


def rebuild(source, maps, inventory_path):
    if not maps or not maps.is_dir() or not inventory_path:
        raise ValueError("water-refresh requires --maps and --inventory")
    archive, inventory_hash = archive_maps(inventory_path)
    _, old = manifest(source)
    prior = defaultdict(list)
    for zone in source["zones"]:
        prior[zone["map"]].append(zone)
    index, rows, zones, changes = [], [], [], []
    for name, item in old.items():
        entry, row, cells, change = decode(maps, item, prior[name], archive)
        index.append(entry)
        rows.append(row)
        zones.extend(cells)
        changes.append(change)
    return dict(
        version=2, decodedMaps=len(rows), index=index, maps=rows, zones=zones,
        verified_inventory_sha256=inventory_hash, comparison=changes,
    )


def refresh(api, source, args):
    result = rebuild(source, args.maps, args.inventory)
    settings = dict(steps=1, seconds=1 / 120, emit_cells=False)
    still = solve_catalog(api, result, (), settings)
    peak = max(row["peak_speed_m_s"] for row in still["layers"])
    if peak >= 1.e-12:
        raise ArithmeticError("reconstructed still lake moved")
    result["still"] = dict(steps=1, layers=len(still["layers"]), peak=peak)
    return result
