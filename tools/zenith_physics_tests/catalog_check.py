# 【模块职责】对账用户水域归档与独立 JSON，驱动原生实测地形上的静湖和合成动量源。
# 【上游入口与下游输出】verify.py 传入本地归档和独立目录；输出原件哈希、实际覆盖及运动观测。
# 【线程模型与不变量】只读原件；地形元数据不是原地图或真机测量；合成源与原数据明确拆开。
# 【安全修改指南（供人类与轻量 AI 阅读）】更改格点抽样后检查缺失格无通量、有源传播和索引不一致负对照。
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import zipfile

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
from zenith_physics_catalog import lattice, manifest


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify_sources(catalog, archive):
    source_bytes = catalog.read_bytes()
    source = json.loads(source_bytes)
    with zipfile.ZipFile(archive) as zipped:
        if zipped.testzip() or zipped.read(catalog.name) != source_bytes:
            raise ValueError("archive CRC or independent document mismatch")
        audit_bytes = zipped.read("r2_real_23_water_maps_audit.json")
    audit = json.loads(audit_bytes)
    certified = {row["map"]: row for row in audit["maps"]}
    index, maps = manifest(source)
    if len(maps) != audit["total_maps"] or len(source["zones"]) != audit["total_zones"]:
        raise ValueError("cross-file corpus mismatch")
    for name, item in maps.items():
        if not all(item[key] == certified[name][key] for key in item):
            raise ValueError("audit and zone metadata mismatch")
    if source["decodedMaps"] != 23 or len(source["zones"]) != 18606:
        raise ValueError("not the specified 23-map corpus")
    identity = {
        "catalog_sha256": sha(source_bytes), "archive_sha256": sha(archive.read_bytes()),
        "audit_sha256": sha(audit_bytes), "index_verified": sum(y["verified"] for y in index.values()),
        "matching_declared_hashes": len(maps), "native_map_bytes_verified_here": 0,
    }
    return source, identity


def components(tiles):
    wet = {point for point, depth in tiles.items() if depth > 0}
    while wet:
        first = min(wet)
        waiting = [first]
        wet.remove(first)
        group = {}
        while waiting:
            x, z = waiting.pop()
            group[x, z] = tiles[x, z]
            for other in ((x - 1, z), (x + 1, z), (x, z - 1), (x, z + 1)):
                if other in wet:
                    wet.remove(other)
                    waiting.append(other)
        yield group


def pulse_pair(group):
    candidates = []
    for (x, z), depth in group.items():
        for dx, dz in ((1, 0), (0, 1)):
            low = min(depth, group.get((x + dx, z + dz), 0))
            if low > 0:
                candidates.append((low, x, z, dx, dz))
    return max(candidates)


def events(source):
    # 每一片连通湿区独立激励。单格孤岛没有邻居，不从另一片水域借格或打通空洞。
    layers, _, _ = lattice(source)
    impulses = []
    sizes = Counter()
    for (name, level, spacing), tiles in sorted(layers.items()):
        for group in components(tiles):
            sizes[len(group)] += 1
            if len(group) < 2:
                continue
            depth, x, z, dx, dz = pulse_pair(group)
            pulse = min(depth, .5) * .1
            for offset, sign in ((0, -1), (1, 1)):
                impulses.append({
                    "map": name, "surfaceY": level, "spacing": spacing,
                    "x": x + offset * dx, "z": z + offset * dz, "hu": sign * pulse * dx, "hv": sign * pulse * dz,
                })
    return impulses, sizes


def execute(library, catalog, destination, pulses=None):
    command = [
        sys.executable, "-B", str(TOOLS / "zenith_physics.py"), "water-zones", "--input", str(catalog),
        "--library", str(library), "--steps", "120", "--output", str(destination),
    ]
    if pulses:
        command += ["--sources", str(pulses)]
    subprocess.run(command, check=True)
    return json.loads(destination.read_text(encoding="utf-8"))


def check_invalid(source):
    wrong = dict(source)
    index = list(source["index"])
    index[0] = {**index[0], "sha256": "0" * 64}
    wrong["index"] = index
    errors = 0
    for document in (wrong, {**source, "zones": source["zones"][1:]}, {**source, "maps": source["maps"][:-1]}):
        try:
            manifest(document)
        except ValueError:
            errors += 1
    if errors != 3:
        raise ArithmeticError("catalog validation failure")
    return errors


def check(library, catalog, archive, output):
    source, identity = verify_sources(catalog, archive)
    identity["negative_rejected"] = check_invalid(source)
    pulses = output / "synthetic-pulses.json"
    impulses, sizes = events(source)
    with pulses.open("x", encoding="utf-8") as stream:
        json.dump(impulses, stream, indent=2)
    still = execute(library, catalog, output / "still.json")
    moving = execute(library, catalog, output / "pulses.json", pulses)
    static_peak = max(row["peak_speed_m_s"] for row in still["layers"])
    if static_peak >= 1.e-13 or len(still["layers"]) != len(moving["layers"]):
        raise ArithmeticError("still lake or coverage failure")
    changed = 0
    for original, evolved in zip(still["layers"], moving["layers"], strict=True):
        if original["state_sha256"] == evolved["state_sha256"] or evolved["moving"] <= evolved["source_count"]:
            raise ArithmeticError(f"no propagation on {evolved['map']}")
        changed += evolved["moving"]
    return {
        **identity, "maps": still["maps"], "zones": still["zones"], "layers": len(still["layers"]),
        "geometry": "user supplied center samples; closed missing neighbors",
        "source": "synthetic counterflow on each nonsingleton connected wet patch", "steps": still["steps"],
        "source_count": len(impulses), "component_count": sum(sizes.values()), "singletons": sizes[1],
        "two_site_components": sizes[2],
        "initial_center_dry": sum(row["initial_center_dry"] for row in still["layers"]),
        "initial_static_peak_m_s": static_peak, "moving_sites": changed,
        "max_relative_volume_drift": max(row["relative_drift"] for row in moving["layers"]),
        "min_depth_m": min(row["min_h"] for row in moving["layers"]),
    }


if __name__ == "__main__":
    directory = Path(sys.argv[4])
    directory.mkdir()
    result = check(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), directory)
    with (directory / "catalog-receipt.json").open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
    print(result)
