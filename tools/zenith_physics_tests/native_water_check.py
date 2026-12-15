# 【模块职责】将用户水域索引逐字节追溯到打包前地图和全量档案扫描回执，复算可直接拿到的三张原始图。
# 【上游入口与下游输出】读取水域 JSON、旧地图包、独立清单及自建原生库，输出逐图来源和局部水步进记录。
# 【线程模型与不变量】地图一次只展开一张，全部用只读流；独立清单不能代替本次直接重建。
# 【安全修改指南（供人类与轻量 AI 阅读）】改变地图版本需提供同版索引和清单，禁止用同名文件替换哈希不符文件。
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from p9_map_water_unlocker import Map, prepare_water_zones
from zenith_physics import bind, map_water
from zenith_physics_catalog import archive_maps, match_map


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, label):
    if not condition:
        raise ValueError(label)


def compare(index, row, audit, archive):
    source = index["path"]
    require(source == audit["path"] == row["path"], "inconsistent original path")
    require(index["sha256"] == row["sha256"] == audit["sha256"], "old catalog digest mismatch")
    require(audit["pool_count"] == index["pools"], "water surface mismatch")
    status, record = match_map(index, archive)
    if status == "MATCH":
        require(record["size"] == audit["size"], "map length mismatch")
    return dict(path=source, sha256=index["sha256"], declared_bytes=audit["size"],
                status=status, archive=record, surface_count=index["pools"],
                decoded_cells=row["pools"], zones=row["zones"],
                original_index_verified=index["verified"], direct_reparse=False)


def verify_footprint(grid, zones):
    width, height, dx, dz = grid
    for zone in zones:
        poly = zone["polygon"]
        require(len(poly) == 4, "non-quadrilateral")
        ix, iz = round(poly[0][0] / dx), round(poly[0][1] / dz)
        require(0 <= ix < width - 1 and 0 <= iz < height - 1, "outside native map")
        expected = [[(ix + x) * dx, (iz + z) * dz] for x, z in ((0, 0), (1, 0), (1, 1), (0, 1))]
        require(poly == expected, "map spacing mismatch")


def window(model, cells):
    # 在单水池内定位完全淹没且连通的最大正方形，避免在岸线或不同水面之间伪造邻接。
    _, _, dx, dz, _ = model.terrain()
    wet = set()
    for cell in cells:
        x, z = cell["polygon"][0]
        if model.depth(x + .5 * dx, z + .5 * dz, cell["y"]) > .05:
            wet.add((cell["pool"], round(x / dx), round(z / dz)))
    sizes = {}
    for pool, x, z in sorted(wet, reverse=True):
        neighbors = ((pool, x + 1, z), (pool, x, z + 1), (pool, x + 1, z + 1))
        sizes[pool, x, z] = 1 + min(sizes.get(at, 0) for at in neighbors)
    size, (pool, x, z) = max((side, pos) for pos, side in sizes.items())
    require(size >= 2, "no interior wet tile")
    return dict(size=min(size, 32), pool=pool, x=x, z=z, steps=120, seconds=1 / 120)


def local_run(api, config, entry):
    still = map_water(api, config, entry)
    sources = [dict(x=0, z=0, hu=.02, hv=.01), dict(x=1, z=0, hu=-.02, hv=-.01)]
    moving = map_water(api, {**config, "sources": sources}, entry)
    peaks = []
    for report in (still, moving):
        require(min(row[0] for row in report["cells"]) > 0, "unexpected local cell drying")
        peaks.append(max(math.hypot(hu, hv) / h for h, hu, hv, _ in report["cells"]))
        require(abs(report["volume_drift_m3"]) < 1.e-9, "local volume drift")
    require(peaks[0] < 1.e-12 and peaks[1] > 0, "local excitation check failed")
    return dict(window=config, source_sha256=still["source_sha256"], still_peak=peaks[0],
                synthetic_impulses=sources, moving_peak=peaks[1], volume_drift_m3=moving["volume_drift_m3"])


def direct(api, entry, record, zones):
    require(entry.exists(), "direct source not found")
    model = Map(entry.read_bytes())
    require(model.sha == record["sha256"], "wrong native source")
    require(list(model.terrain()[:4]) == record["archive"]["grid"], "native terrain mismatch")
    cells = list(model.pools())
    require(len(cells) == record["decoded_cells"], "incorrect decoded cell count")
    generated = prepare_water_zones(model, cells, entry.stem, 1.2)
    key = lambda value: json.dumps(value, sort_keys=True, allow_nan=False)
    require(Counter(map(key, generated)) == Counter(map(key, zones)), "native regenerated zones differ")
    config = window(model, cells)
    del model
    result = local_run(api, config, entry)
    require(result["source_sha256"] == record["sha256"], "operator loaded a different source")
    record.update(direct_reparse=True, regenerated=len(generated), dynamic_tile=result)


def inspect(api, catalog, pack, archive):
    base = zipfile.Path(pack, "01_real_water_pool_maps/")
    declared = json.loads((base / "real_23_water_pool_maps.json").read_bytes())
    by_path = {row["path"]: row for row in declared}
    rows = {row["path"]: row for row in catalog["maps"]}
    records = []
    for index in catalog["index"]:
        path = index["path"]
        row = rows[path]
        record = compare(index, row, by_path[path], archive)
        zones = [zone for zone in catalog["zones"] if zone["map"] == row["map"]]
        require(len(zones) == record["zones"], "declared zones mismatch")
        if record["status"] == "MATCH":
            verify_footprint(record["archive"]["grid"], zones)
        if index["verified"]:
            require(record["status"] == "MATCH", "direct raw file differs from archive")
            direct(api, base / Path(path).name, record, zones)
        records.append(record)
    require(len(records) == len(rows) == len(by_path) == 23, "incomplete map ledger")
    require(len(set(row["path"] for row in records)) == 23, "duplicate map")
    return records


def main(library, catalog, legacy, inventory, destination):
    api = bind(library)
    dataset = json.loads(catalog.read_bytes())
    archive, inventory_hash = archive_maps(inventory)
    with zipfile.ZipFile(legacy) as pack:
        records = inspect(api, dataset, pack, archive)
    stats = {
        "archive_maps": len(archive), "map_status": Counter(row["status"] for row in records),
        "linked_zones": sum(row["zones"] for row in records if row["status"] == "MATCH"),
        "direct": sum(row["direct_reparse"] for row in records),
        "direct_zones": sum(row.get("regenerated", 0) for row in records),
        "zones": sum(row["zones"] for row in records),
        "decoded_cells": sum(row["decoded_cells"] for row in records),
        "surfaces": sum(row["surface_count"] for row in records),
    }
    require(stats["zones"] == len(dataset["zones"]) == 18606, "incomplete geometry")
    require(stats["direct"] == 3 and stats["direct_zones"] == 1736, "direct map coverage")
    inputs = {p.name: sha(p) for p in (library, catalog, legacy, Path(__file__))}
    inputs[inventory.name] = inventory_hash
    with destination.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(dict(inputs=inputs, stats=stats, maps=records), output, indent=2, allow_nan=False)
    print(json.dumps(stats))
    return int(stats["linked_zones"] != stats["zones"])


if __name__ == "__main__":
    raise SystemExit(main(*(Path(name) for name in sys.argv[1:])))
