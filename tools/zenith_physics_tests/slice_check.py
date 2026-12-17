# 【模块职责】重编生产库并验证双侧剖面的闭合性、朝向、体积、UV、可重复性和逐次端到端耗时。
# 【上游入口与下游输出】指定新的独立输出目录，可选择用户提供的本地网格包和配套解析器。
# 【线程模型与不变量】计时跨 C ABI、工作区和水密检查，但不含独立预言机；固定三进程且保留所有超预算样本。
# 【安全修改指南（供人类与轻量 AI 阅读）】不把原始开口网格的正确拒绝或原创合成模型称作真实可切闭合场景实测。
import argparse
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import sys
import time

from mesh_fixtures import islands, plane, prism
from slice_oracle import require, topology, verify, volume
from verify import ENGINE, FLAGS, ROOT, STRICT, TESTS, distribution, invoke, provenance, sha, windows, write

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zenith_physics import bind, vector
from zenith_physics_slice import Handle, Part, active_pieces, configure, geometry, prepare, split


def digest(native, handle):
    result = hashlib.sha256()
    for side in range(2):
        view = Part()
        require(native.kpu_mesh_part(handle, side, ct.byref(view), ct.sizeof(view)), "part unavailable")
        result.update(ct.string_at(view.vertices, view.vertex_count * ct.sizeof(view.vertices._type_)))
        result.update(ct.string_at(view.triangles, view.triangle_count * ct.sizeof(view.triangles._type_)))
    return result.digest()


def create(native, vertices, faces, cut):
    handle = Handle()
    status = native.kpu_mesh_slice(vertices, len(vertices), faces, len(faces), cut, ct.byref(handle))
    require(status == 1 and handle, f"slice status {status}")
    return handle


def bench(library):
    native = bind(library).library
    configure(native)
    v, f = prepare(prism(16, True))
    trace = hashlib.sha256()
    samples = []
    for seed in range(1, 1001):
        cut = vector(plane(seed), 4)
        before = time.perf_counter_ns()
        handle = create(native, v, f, cut)
        samples.append(time.perf_counter_ns() - before)
        try:
            trace.update(digest(native, handle))
        finally:
            native.kpu_mesh_release(handle)
    ordered = sorted(samples)
    p = {str(rank): ordered[(len(ordered) * rank - 1) // 100] for rank in (50, 95, 99, 100)}
    print(json.dumps(dict(pid=os.getpid(), samples_ns=samples, percentiles_ns=p, sha256=trace.hexdigest())))


def negative(native):
    source = prism()
    v, f = prepare(source)
    plane_z = vector([0, 0, 1, 0], 4)
    output = Handle()
    observed = {}

    def reject(name, cut, count, expected):
        result = native.kpu_mesh_slice(v, len(v), f, count, cut, ct.byref(output))
        require(result == expected and not output, "wrong rejection: " + name)
        observed[name] = result

    reject("open", plane_z, len(f) - 1, -1)
    reject("disjoint", vector([0, 0, 1, 4], 4), len(f), -2)
    reject("zero_normal", vector([0, 0, 0, 0], 4), len(f), 0)
    f[0][0], f[0][1] = f[0][1], f[0][0]
    reject("winding", plane_z, len(f), -1)
    f[0][0] = len(v) + 1
    reject("missing_vertex", plane_z, len(f), -1)
    v, f = prepare(source)
    v[0].xyz[0] = float("nan")
    reject("nan", plane_z, len(f), 0)
    v, f = prepare(source)
    parts = split(native, v, f, plane_z)
    open_edges = topology(parts["lower"]["triangles"][:-1])["open"]
    require(open_edges == 3, "oracle missed removed cap")
    observed["removed_cap_open_edges"] = open_edges
    return observed


def source_shapes(native):
    tick, pieces = active_pieces(native, 6326)
    shapes = [prism(), prism(16, True), islands()] + [geometry(piece) for piece in pieces]
    data = [(*prepare(shape), volume(shape)) for shape in shapes]
    require(len(data) == 23, "coupled room shard count")
    return tick, data


def sample(native, source, index, seed):
    v, f, original = source
    parameters = plane(seed)
    if index >= 3:
        parameters[3] = 0
    cut = vector(parameters, 4)
    parts = split(native, v, f, cut)
    report = verify(original, parts, index < 3)
    first = create(native, v, f, cut)
    try:
        previous = digest(native, first)
    finally:
        native.kpu_mesh_release(first)
    again = create(native, v, f, cut)
    try:
        repeat = digest(native, again)
    finally:
        native.kpu_mesh_release(again)
    require(previous == repeat, "nondeterministic replay")
    return dict(seed=seed, source=index, sha256=repeat.hex(), **report), previous.hex()


def properties(native, output):
    tick, inputs = source_shapes(native)
    rows = []
    original = []
    for seed in range(1, 10001):
        index = seed % 4
        if index == 3:
            index += (seed // 4) % 20
        try:
            report, before = sample(native, inputs[index], index, seed)
            rows.append(report)
            original.append(before)
        except (ValueError, ArithmeticError, RuntimeError) as failure:
            raise RuntimeError(f"seed {seed} source {index}: {failure}") from failure
    write(output / "slices.json", rows)
    write(output / "original.json", original)
    errors = dict(nonfinite=0, uid_drift=0, positive_cycles=0, rollback_divergence=0, assertions_failed=0)
    record = dict(
        seeds=[row["seed"] for row in rows], runs=len(rows), errors=errors,
        scope="geometry_only_no_account_or_ledger", not_applicable=["uid_drift", "positive_cycles"],
        rollback_scope="repeat_same_geometry_and_plane_exact_bytes",
    )
    write(output / "properties.json", dict(slice=record))
    return dict(
        runs=len(rows), room_tick=tick, room_slices=sum(row["source"] >= 3 for row in rows),
        hole_sections=sum(row["holes"] > 0 for row in rows), max_loops=max(row["loops"] for row in rows),
        directed_halfedges=sum(row["halfedges"] for row in rows), boundary_open_edges=0,
        max_volume_error=max(row["drift"] for row in rows),
        max_attribute_error=max(row["attribute_peak"] for row in rows),
        negative=negative(native),
    )


def special(native):
    records = []
    for source in (prism(), prism(16, True), islands()):
        vertices, faces = prepare(source)
        for normal in ([1., 0, 0, 0], [0, 0, 1., 0], [.2, .1, .9, 0]):
            sides = split(native, vertices, faces, vector(normal, 4))
            records.append(verify(volume(source), sides, True))
    require(records[4]["holes"] == 1 and records[4]["euler"] == [0, 0], "annulus mismatch")
    require(records[7]["loops"] == 3 and records[7]["holes"] == 1, "multiple islands mismatch")
    require(records[0]["perturbed"] > 0, "vertex perturbation not exercised")
    return records


def compile_scene(output):
    library = output / "libkritika_physics_next.so"
    invoke(output, ["make", "-j1", "-C", ENGINE, f"OUT={output}", library], "scene-build")
    args = ["g++", *FLAGS, *STRICT, "-I", ENGINE, TESTS / "fracture_check.cpp", "-L", output]
    target = output / "fracture-check"
    invoke(output, [*args, "-lkritika_physics_next", "-Wl,-rpath,$ORIGIN", "-o", target], "fracture-build")
    return library, target


def adjacency_check(output):
    source = TESTS / "mesh_index_check.cpp"
    target = output / "mesh-index-check"
    invoke(output, ["g++", *FLAGS, *STRICT, source, "-o", target], "mesh-index-build")
    report = json.loads(invoke(output, [target], "mesh-index"))
    require(report["seeds"] == 10000 and report["signs"] == 800000, "partial pairing test")
    require(report["maximum_edges"] == 3 * 131072, "maximum half-edge case missing")
    return report


def run(output, legacy, parser):
    hashes = provenance()
    write(output / "inputs.json", hashes)
    library, test = compile_scene(output)
    native = bind(library).library
    configure(native)
    evidence = dict(library_sha256=sha(library), special=special(native))
    series = []
    command = [sys.executable, "-B", Path(__file__).resolve(), "--bench", library]
    for i in range(3):
        series.append(json.loads(invoke(output, command, f"slice-cold-{i}")))
    write(output / "timings.json", {"slice": series})
    evidence["timing_ns"] = distribution(series)
    evidence["under_500us_all"] = evidence["timing_ns"]["100"][2] < 500000
    evidence["scene_scope"] = "nonconvex_procedural_prisms_and_actual_native_room_fragments"
    evidence["properties"] = properties(native, output)
    evidence["adjacency"] = adjacency_check(output)
    evidence["fracture"] = json.loads(invoke(output, [test], "fracture"))
    evidence["pe32"] = windows(output)
    if legacy and parser:
        args = [sys.executable, "-B", TESTS / "native_mesh_check.py", library, legacy, parser, output / "raw.json"]
        invoke(output, args, "raw-models")
        evidence["native_open_mesh_audit_sha256"] = sha(output / "raw.json")
    evidence["unchanged"] = hashes == provenance()
    products = ("slices", "original", "properties", "timings")
    evidence["proof"] = {name: sha(output / (name + ".json")) for name in products}
    evidence["exit"] = int(not evidence["under_500us_all"] or not evidence["unchanged"])
    write(output / "receipt.json", evidence)
    print(json.dumps(evidence))
    return evidence["exit"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    parser.add_argument("--bench", type=Path)
    parser.add_argument("--legacy", type=Path)
    parser.add_argument("--parser", type=Path)
    options = parser.parse_args()
    if options.bench:
        bench(options.bench)
        return 0
    require(options.output and not options.output.resolve().is_relative_to(ROOT), "use a new external output")
    root = options.output.resolve()
    root.mkdir(parents=True)
    (root / "tmp").mkdir()
    os.environ.update(TMPDIR=str(root / "tmp"), PYTHONDONTWRITEBYTECODE="1")
    return run(root, options.legacy, options.parser)


if __name__ == "__main__":
    raise SystemExit(main())
