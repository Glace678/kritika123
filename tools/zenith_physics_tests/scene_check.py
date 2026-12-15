# 【模块职责】以授权的背景网格逐件执行 500 个真实非凸截面，分开报告原始索引和严格同位合并拓扑。
# 【上游入口与下游输出】传入只读选件清单、解析器、构建库与空输出目录；只保存摘要、数字和耗时。
# 【线程模型与不变量】只在内存核验已声明散列的原件，禁止容差焊接、填洞、重采样或把凸包代入切割。
# 【安全修改指南（供人类与轻量 AI 阅读）】任何漏面、未能封盖或超预算都独立记账。时间按三进程全部 500 次核算。
import argparse
import ctypes as ct
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import sys
import time

import numpy as np
from scipy.spatial import ConvexHull

from native_mesh_check import probe
from slice_oracle import require, topology, verify, volume
from verify import invoke, sha, write
from zenith_physics import bind, vector
from zenith_physics_slice import Handle, configure, part, prepare


def catalog(path):
    found = {}
    with path.open("rb") as data:
        for line in data:
            if not line.endswith(b"\n"):
                continue
            row = json.loads(line)
            if row.get("kind") not in ("indexed", "coincident"):
                continue
            key = row["sha256"]
            require(re.fullmatch("[0-9a-f]{64}", key), "invalid digest")
            require(row["local"] == f"geometry/{key}.mesh", "unexpected local path")
            require(key not in found, "duplicate mesh selection")
            found[key] = {item: row[item] for item in ("kind", "vertices", "facets", "euler", "signed_volume")}
    require(found, "no selected meshes")
    return found


def canonical(mesh, info):
    points = mesh["positions"].tolist()
    faces = mesh["indices"].reshape(-1, 3).tolist()
    raw = dict(positions=points, triangles=faces, normals=mesh["normals"].tolist(), uv=mesh["uvs"].tolist())
    merged = info["kind"] == "coincident"
    if merged:
        unique, labels = np.unique(mesh["positions"], axis=0, return_inverse=True)
        ids = labels.reshape(-1)[faces]
        scene = dict(positions=unique.tolist(), triangles=ids.tolist())
    else:
        scene = dict(raw)
    require(len(scene["positions"]) == info["vertices"] and len(faces) == info["facets"], "wrong mesh counts")
    signed = volume(scene)
    require(math.isclose(signed, info["signed_volume"], rel_tol=1.e-8), "unexpected signed volume")
    if signed < 0:
        scene["triangles"] = [list(reversed(face)) for face in scene["triangles"]]
        if "normals" in scene:
            scene["normals"] = (-np.asarray(scene["normals"])).tolist()
    return raw, scene, signed


def load(root, key, info, native):
    import kritika_parser

    path = root / (key + ".mesh")
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 32 << 20, "invalid mesh source")
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == key, "source hash mismatch")
    mesh = kritika_parser.parse_mesh_bytes(data)
    raw, scene, signed = canonical(mesh, info)
    raw_edges = topology(raw["triangles"])
    status = probe(native, raw)
    if info["kind"] == "coincident":
        require(raw_edges["wrong_direction"] and status == -1, "split original already closed")
    else:
        require(raw_edges["wrong_direction"] == 0, "indexed mesh is open")
    canonical_edges = topology(scene["triangles"])
    require(canonical_edges["wrong_direction"] == 0, "input cannot be used")
    hull = ConvexHull(np.asarray(scene["positions"], dtype=float))
    meta = dict(
        sha256=key, format=mesh["format"], kind=info["kind"], raw_vertices=len(raw["positions"]),
        vertices=len(scene["positions"]), faces=len(scene["triangles"]), raw_edges=raw_edges,
        raw_probe_status=status, measured_edges=canonical_edges, reversed_winding=signed < 0,
        original_signed_volume=signed, volume_over_hull=abs(signed) / hull.volume,
        retained_original_attributes=info["kind"] == "indexed", normalized_volume=abs(signed),
    )
    return meta, scene


def choose(points, seed):
    draw = random.Random(seed)
    phi = draw.uniform(0., 2 * math.pi)
    z = draw.uniform(-1., 1.)
    r = math.sqrt(1 - z * z)
    normal = [r * math.cos(phi), r * math.sin(phi), z]
    values = points @ normal
    distance = float(values.min() + draw.uniform(.05, .95) * np.ptp(values))
    return vector([*normal, distance], 4)


def run_series(native, data, count, first, check):
    meta, scene = data
    v, f = prepare(scene)
    points = np.asarray(scene["positions"])
    durations = []
    errors = []
    drops = []
    trace = hashlib.sha256()
    halfedges = 0
    largest = 0.
    max_loops = 0
    for seed in range(first, first + count):
        cut = choose(points, seed)
        handle = Handle()
        before = time.perf_counter_ns()
        status = native.kpu_mesh_slice(v, len(v), f, len(f), cut, ct.byref(handle))
        durations.append(time.perf_counter_ns() - before)
        if status != 1:
            errors.append(dict(seed=seed, status=status))
            continue
        try:
            halves = dict(lower=part(native, handle, 0), upper=part(native, handle, 1))
            trace.update(json.dumps(halves, separators=(",", ":"), allow_nan=False).encode("ascii"))
            max_loops = max(max_loops, halves["lower"]["loops"])
            if check:
                result = verify(meta["normalized_volume"], halves, False)
                largest = max(largest, result["drift"])
                halfedges += result["halfedges"]
        except ValueError as error:
            drops.append(dict(seed=seed, reason=str(error)))
        finally:
            native.kpu_mesh_release(handle)
    ordered = sorted(durations)
    percentages = {str(rank): ordered[(count * rank - 1) // 100] for rank in (50, 95, 99, 100)}
    result = dict(
        pid=os.getpid(), first_seed=first, samples_ns=durations, percentiles_ns=percentages, max_loops=max_loops,
        sha256=trace.hexdigest(), pass_count=count - len(errors) - len(drops),
        rejected=errors, failed_oracle=drops,
    )
    if check:
        result.update(halfedges=halfedges, max_drift=largest)
    return result


def child(options):
    sys.path.insert(0, str(options.parser.resolve()))
    native = bind(options.library).library
    configure(native)
    selection = json.loads(options.inputs.read_bytes())
    rows = {}
    for index, (key, info) in enumerate(selection.items()):
        model = load(options.geometry, key, info, native)
        report = run_series(native, model, 500, 500 * index + 1, options.oracle)
        rows[key] = dict(model=model[0], run=report)
    print(json.dumps(rows, allow_nan=False))


def summarize(series):
    require(len({run["pid"] for run in series}) == 3, "repeated pid")
    require(all(run["sha256"] == series[0]["sha256"] for run in series), "geometry differs between processes")
    times = {}
    for p in ("50", "95", "99", "100"):
        times[p] = sorted(run["percentiles_ns"][p] for run in series)
    for row in series:
        values = sorted(row["samples_ns"])
        require(len(values) == 500 and values[0] > 0, "invalid sample set")
        for p, time_ns in row["percentiles_ns"].items():
            require(values[(len(values) * int(p) - 1) // 100] == time_ns, "percentile mismatch")
    count = min(row["pass_count"] for row in series)
    return dict(
        passing=count, expected=500, max_error=series[0]["max_drift"], halfedges=series[0]["halfedges"],
        max_loops=series[0]["max_loops"], timing_ns=times, all_under_500us=times["100"][2] < 500000,
        result_sha256=series[0]["sha256"],
    )


def verify_selection(options):
    output = options.output.resolve()
    output.mkdir(parents=True)
    (output / "tmp").mkdir()
    os.environ.update(TMPDIR=str(output / "tmp"), PYTHONDONTWRITEBYTECODE="1")
    items = catalog(options.selection)
    selection = output / "selection.json"
    write(selection, items)
    groups = {}
    identity = {}
    for index in range(3):
        args = [
            sys.executable, "-B", Path(__file__).resolve(), "--inputs", selection,
            "--geometry", options.selection.resolve().parent / "geometry",
            "--library", options.library.resolve(), "--parser", options.parser.resolve(),
        ]
        if index == 0:
            args.append("--oracle")
        data = json.loads(invoke(output, args, f"cold-{index}"))
        for key, row in data.items():
            require(identity.setdefault(key, row["model"]) == row["model"], "identity drift")
            groups.setdefault(key, []).append(row["run"])
    write(output / "timings.json", groups)
    summaries = {key: dict(**identity[key], **summarize(runs)) for key, runs in groups.items()}
    here = Path(__file__)
    inputs = [
        here, here.with_name("slice_oracle.py"), options.library,
        options.parser / "kritika_parser.py", selection, output / "timings.json",
    ]
    result = dict(inputs={item.name: sha(item) for item in inputs}, scenes=summaries)
    incomplete = any(item["passing"] != 500 or not item["all_under_500us"] for item in summaries.values())
    result["exit"] = int(incomplete)
    write(output / "receipt.json", result)
    for key, item in summaries.items():
        print(key[:8], item["kind"], item["passing"], item["max_error"], item["timing_ns"]["99"])
    return result["exit"]


def main():
    parser = argparse.ArgumentParser()
    for flag in ("inputs", "selection", "geometry", "output", "library", "parser"):
        parser.add_argument("--" + flag, type=Path)
    parser.add_argument("--oracle", action="store_true")
    options = parser.parse_args()
    if options.inputs:
        child(options)
        return 0
    return verify_selection(options)


if __name__ == "__main__":
    raise SystemExit(main())
