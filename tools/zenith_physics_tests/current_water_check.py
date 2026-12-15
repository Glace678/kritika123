# 【模块职责】将当前原生地图完整重建与旧清单单独对账，另走原始格点和运行时路径复算。
# 【上游入口与下游输出】输入两次独立扫描的清单、按需保留原件和历史索引；所有派生内容仅写新私有目录。
# 【线程模型与不变量】只按明确哈希读取受选原图，逐张验证，禁止用旧图或近似深度填补未取得的原件。
# 【安全修改指南（供人类与轻量 AI 阅读）】即使水域相同也必须拒绝旧版整图摘要。缺图时只报告局部证据并返回 1。
from collections import Counter, defaultdict
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

from catalog_check import check_invalid, events
from native_water_check import Map, local_run, require, verify_footprint, window
from verify import ROOT, invoke, sha, write
from zenith_physics import bind
from zenith_physics_catalog import archive_maps, check_archive, manifest, match_map


def selection(path, source):
    wanted = {row["map"] for row in source["maps"]}
    included = {}
    with path.open("rb") as stream:
        for line in stream:
            if not line.endswith(b"\n"):
                continue
            item = json.loads(line)
            if item["kind"] != "terrain" or not item.get("original"):
                continue
            name = Path(item["source"]).stem
            if name not in wanted:
                continue
            require(name not in included, "duplicate selection")
            require(item["original"] == f"maps/{name}.exportedmap", "unexpected original path")
            require(item["zones"] == "water/" + item["sha256"] + ".json", "unexpected water path")
            included[name] = item
    require(included, "no native water maps in selection")
    return included, sorted(wanted - set(included))


def subset(original, included):
    index = [item for item in original["index"] if Path(item["path"]).stem in included]
    maps = [item for item in original["maps"] if item["map"] in included]
    zones = [item for item in original["zones"] if item["map"] in included]
    return dict(version=2, decodedMaps=len(maps), index=index, maps=maps, zones=zones)


def historical(catalog, inventory):
    table, _ = archive_maps(inventory)
    index, _ = manifest(catalog)
    result = {name: match_map(item, table)[0] for name, item in index.items()}
    failed = {name: status for name, status in result.items() if status != "MATCH"}
    try:
        check_archive(catalog, inventory)
    except ValueError as exc:
        require("refusing mismatched water assets" in str(exc) and failed, "unexpected historical rejection")
    else:
        require(not failed, "stale catalog accepted")
    return dict(status=Counter(result.values()), failed=failed, rejected=bool(failed))


def heights(model, info, zones):
    width, height, dx, dz, origin = model.terrain()
    grid = [width, height, dx, dz]
    require(grid == info["grid"], "unverified grid")
    verify_footprint(grid, zones)
    values = b"".join(model.body[t:t + 4] for t in range(origin + 36, origin + 36 * (1 + width * height), 36))
    digest = hashlib.sha256(values).hexdigest()
    require(digest == info["height_sha256"], "original height bytes differ")
    count = 0
    for zone in zones:
        for (x, z), declared in zip(zone["polygon"], zone["depth"], strict=True):
            index = round(x / dx) + width * round(z / dz)
            actual = zone["surfaceY"] - struct.unpack_from("<f", values, index * 4)[0]
            require(actual == declared, "incorrect corner water depth")
            count += 1
    return dict(terrain_sha256=digest, terrain_vertices=width * height, verified_corners=count)


def inspect(api, folder, row, info, zones, delta):
    source = folder / info["original"]
    require(info["source"] == "kritika_test/resource/AppleMain/Maps/" + row["path"], "wrong map path")
    require(row["sha256"] == info["sha256"] == delta["current_sha256"] == sha(source), "map identity")
    require(info["old_sha256"] == delta["old_sha256"], "historical digest mismatch")
    require(info["old_same"] == delta["map_identical"], "version difference hidden")
    require(info["zone_count"] == len(zones) == row["zones"], "selection zone mismatch")
    independent = folder / info["zones"]
    require(not independent.is_symlink() and json.loads(independent.read_bytes()) == zones, "zone mismatch")
    model = Map(source.read_bytes())
    terrain = heights(model, info, zones)
    cells = list(model.pools())
    require(len(cells) == row["pools"], "native pool cell count")
    # 局部独立实测选择原始水面内部，因为浅水边界可能仅有狭长水带。
    config = window(model, cells)
    del model, cells
    local = local_run(api, config, source)
    require(local["source_sha256"] == row["sha256"], "native operator source mismatch")
    return dict(**delta, **terrain, dynamic_tile=local, zones=len(zones), cell_count=row["pools"])


def compare(api, folder, catalog, included):
    _, maps = manifest(catalog)
    zones = defaultdict(list)
    for item in catalog["zones"]:
        zones[item["map"]].append(item)
    changes = {item["map"]: item for item in catalog["comparison"]}
    rows = []
    for name, row in maps.items():
        report = inspect(api, folder, row, included[name], zones[name], changes[name])
        rows.append(report)
        print(name, report["zones"], report["dynamic_tile"]["window"]["size"], flush=True)
    return rows


def simulate(options, catalog, current):
    output = options.output
    pulses, sizes = events(current)
    write(output / "impulses.json", pulses)
    args = [sys.executable, "-B", ROOT / "tools" / "zenith_physics.py", "water-zones"]
    args += ["--input", catalog, "--library", options.library, "--inventory", options.inventory, "--steps", 120]
    still = json.loads(invoke(output, args, "still"))
    dynamic = json.loads(invoke(output, [*args, "--sources", output / "impulses.json"], "dynamic"))
    digest = sha(options.inventory)
    require(still["verified_inventory_sha256"] == dynamic["verified_inventory_sha256"] == digest, "inventory")
    peak = max(row["peak_speed_m_s"] for row in still["layers"])
    require(peak < 1.e-13, "still lake moved")
    active = 0
    for before, after in zip(still["layers"], dynamic["layers"], strict=True):
        require(before["state_sha256"] != after["state_sha256"], "unchanged after impulse")
        require(after["moving"] > after["source_count"], "no propagation beyond forced sites")
        active += after["moving"]
    return dict(
        layers=len(still["layers"]), maps=still["maps"], zones=still["zones"],
        impulses=len(pulses), initially_dry=sum(row["initial_center_dry"] for row in still["layers"]),
        components=sum(sizes.values()), singletons=sizes[1], active=active,
        peak_still=peak, shared_vertices=still["shared_lattice_vertices"],
        max_relative_drift=max(row["relative_drift"] for row in dynamic["layers"]),
    )


def verify(options):
    output = options.output
    output.mkdir(parents=True, mode=0o700)
    original = json.loads(options.catalog.read_bytes())
    prior = historical(original, options.inventory)
    included, missing = selection(options.selection, original)
    write(output / "selected.json", included)
    source = options.catalog
    if missing:
        source = output / "partial-old.json"
        write(source, subset(original, included))
    current = output / "current.json"
    args = [
        sys.executable, "-B", ROOT / "tools" / "zenith_physics.py", "water-refresh",
        "--input", source, "--maps", options.selection.parent / "maps", "--inventory", options.inventory,
        "--library", options.library, "--output", current,
    ]
    invoke(output, args, "refresh")
    catalog = json.loads(current.read_bytes())
    require(catalog["input_sha256"] == sha(source), "catalog bytes changed")
    require(check_archive(catalog, options.inventory) == sha(options.inventory), "archive drift")
    api = bind(options.library)
    rows = compare(api, options.selection.parent, catalog, included)
    observations = simulate(options, current, catalog)
    stats = dict(
        **observations, missing=missing, maps_changed=sum(not item["map_identical"] for item in rows),
        zones_changed_maps=sum(not item["geometry_identical"] for item in rows),
        corners=sum(item["verified_corners"] for item in rows), cells=sum(item["cell_count"] for item in rows),
        dynamic_tiles=len(rows), surfaces=sum(item["pools"] for item in catalog["index"]),
        negative_controls=check_invalid(catalog),
    )
    paths = (options.library, options.catalog, options.inventory, current, output / "selected.json")
    inputs = {item.name: sha(item) for item in paths}
    inputs[Path(__file__).name] = sha(Path(__file__))
    tools = ("zenith_physics.py", "zenith_physics_rebuild.py", "zenith_physics_catalog.py")
    for name in (*tools, "p9_map_water_unlocker.py"):
        inputs[name] = sha(ROOT / "tools" / name)
    for name in ("catalog_check.py", "native_water_check.py"):
        inputs[name] = sha(Path(__file__).with_name(name))
    require(len(rows) == len(included) and observations["maps"] == len(rows), "observation drift")
    result = dict(inputs=inputs, historical=prior, stats=stats, current=rows, exit=int(bool(missing)))
    write(output / "receipt.json", result)
    print(json.dumps(dict(historical=prior, stats=stats)))
    return result["exit"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for label in ("library", "selection", "inventory", "catalog", "output"):
        parser.add_argument("--" + label, type=Path, required=True)
    parsed = parser.parse_args()
    for key, value in vars(parsed).items():
        setattr(parsed, key, value.resolve())
    raise SystemExit(verify(parsed))
