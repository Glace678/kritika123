# 【模块职责】以独立进程衡量足迹水面交换开销，核对原件、掩码、逐层回馈与真实水步进状态。
# 【上游入口与下游输出】接收 verify.py 的只读冷编输出、地图与动作清单，生成独立结果、进程和原始分位记录。
# 【线程模型与不变量】三轮冷进程顺序执行，每层从静水开始；不删除干步、无接触路径或超时帧。
# 【安全修改指南（供人类与轻量 AI 阅读）】变尺度水层和 16×16 有源项样本不可代替 64×64 动态水性能门禁。
import argparse
import json
import os
from pathlib import Path
import sys
import time

from verify import ENGINE, ROOT, STRICT, TESTS, invoke, provenance, sha, write

sys.path.insert(0, str(ROOT / "tools"))
from fabric_check import executable
from measure import timing
import wading_motion as exercise
import wading_oracle as oracle
from zenith_physics import bind
from zenith_physics_capture import require
from zenith_physics_catalog import measure, region_entry
from zenith_physics_wading import Wading


def layout(output, library):
    source = TESTS / "wading_layout.cpp"
    reports = []
    for compiler, mode, standard in (("gcc", "c", "c11"), ("g++", "c++", "c++20")):
        binary = output / ("layout-" + standard)
        command = [
            compiler, "-x", mode, "-std=" + standard, "-Wall", "-Wextra", "-Werror", *STRICT,
            "-I", ENGINE, source, "-x", "none", library, "-Wl,-rpath," + str(library.parent),
            "-o", binary,
        ]
        invoke(output, command, "abi-build-" + standard)
        reports.append(json.loads(invoke(output, [binary], "abi-" + standard)))
    require(reports[0] == reports[1] and reports[0]["exchange"] == 152, "C and C++ layout differ")
    obj = output / "layout32.o"
    command = [
        "i686-w64-mingw32-gcc", "-std=c11", "-x", "c", "-mno-rtd", "-Wall", "-Wextra", "-Werror",
        *STRICT, "-I", ENGINE, "-c", source, "-o", obj,
    ]
    invoke(output, command, "abi-pe32")
    imports = invoke(output, ["i686-w64-mingw32-nm", "-u", obj], "abi-symbols")
    require("_kpu_water_stride" in imports.split(), "unexpected PE calling convention")
    return dict(native=reports[0], object_sha256=sha(obj), pe_executed=False)


class Clock:
    def __init__(self, function, samples):
        self.execute = function
        self.samples = samples

    def __call__(self, *args):
        start = time.perf_counter_ns()
        result = self.execute(*args)
        self.samples.append(time.perf_counter_ns() - start)
        return result


def worker(api, args):
    tracks, _ = exercise.load_tracks(args.selection)
    _, layers = exercise.catalog(args.catalog, args.maps)
    settings = dict(steps=144, seconds=exercise.SECONDS, emit_cells=False)
    ticks = []
    states = []
    for key, tiles in sorted(layers.items()):
        events = exercise.paths(key, tiles, tracks)
        host = Wading(api, key, tiles, events, settings)
        host.entry = Clock(host.entry, ticks)
        result = measure(key, tiles, region_entry(api), events, settings, host)
        states.append(result["state_sha256"])
    flat = []
    proofs = oracle.trial(api, 10000, flat)
    return dict(states=states, real=timing(ticks), flat=timing(flat), proof=proofs)


def percentiles(runs, key, expected):
    outputs = []
    for row in runs:
        measured = row[key]
        values = measured["samples_ns"]
        require(len(values) == expected and min(values) > 0, "missing timings")
        pct = timing(values)["percentiles_ns"]
        require(measured["percentiles_ns"] == pct, "incorrect percentiles")
        outputs.append(pct)
    return {q: sorted(v[q] for v in outputs) for q in outputs[0]}


def timed(output, library, args, motion):
    runs = []
    raw = []
    for i in range(3):
        command = [
            sys.executable, "-B", TESTS / "wading_check.py", "--worker", "--library", library,
            "--selection", args.selection, "--catalog", args.catalog, "--maps", args.maps,
        ]
        label = f"water-contact-{i + 1}"
        runs.append(json.loads(invoke(output, command, label)))
        raw.append(sha(output / (label + ".stdout")))
    require(len({r["real"]["pid"] for r in runs}) == 3, "missing cold processes")
    reference = args.cold / "libwater_scalar.so"
    command[command.index(library)] = reference
    scalar = json.loads(invoke(output, command, "scalar-control"))
    require(scalar["states"] == runs[0]["states"], "scalar and dispatched layer mismatch")
    require(scalar["proof"] == runs[0]["proof"], "scalar and dispatched ledgers differ")
    expected = [item["sha256"] for item in motion["layers"]]
    require(all(r["states"] == expected for r in runs), "timed and application state disagree")
    require(all(r["proof"] == runs[0]["proof"] for r in runs), "nondeterministic ledger")
    return dict(
        hashes=raw, proof=runs[0]["proof"], real_ns=percentiles(runs, "real", 31 * 144),
        scalar=sha(reference), reference_raw=sha(output / "scalar-control.stdout"),
        flat_ns=percentiles(runs, "flat", 10000),
    )


def gates(result):
    run = result["motion"]
    total = run["totals"]
    flat = result["timed"]["proof"]
    return dict(
        hashes=result["unchanged"], maps=run["maps"] == 23 and run["zones"] == 18606,
        original=run["roundtrips"] == 23 and run["verified_zones"] == 18606,
        layout=result["layout"]["native"]["contacts"] == 1,
        complete=total["paths"] == 24800 and total["streams"] == 186,
        feedback=run["different"] == run["changed_normals"] == 31,
        wet=all(item["active"] > 0 and item["min_depth"] >= 0 for item in run["layers"]),
        conservation=max(run["maxima"].values()) < 1.e-10,
        coverage=flat["seeds"] == flat["negative"] == 10000 and flat["radial"] > 0,
        time=max(flat["wet"], flat["covered"]) < 1.e-12,
        force=max(flat["impulse"], flat["reciprocal"]) < 1.e-10,
        surface=max(flat["normal"], flat["volume"], flat["weber"], flat["froude"]) < 1.e-12,
        guard=len(result["rejections"]) >= 11 and result["crossing"]["contacts"] == 5,
        inputs=len(result["invalid_streams"]) == 9,
    )


def run(args):
    source = provenance()
    library, original = executable(args.cold, source)
    output = args.output
    require(not output.is_relative_to(ROOT), "external directory required")
    output.mkdir(parents=True)
    api = bind(library)
    data = dict(
        library=sha(library), original_exit=original, original_receipt=sha(args.cold / "receipt.json"),
        selection=sha(args.selection), catalog=sha(args.catalog), sources=source, stock_game=False,
        real_position=False, gpu_sampling=False, particle_renderer=False,
    )
    data["layout"] = layout(output, library)
    data["rejections"] = oracle.rejected(api)
    data["invalid_streams"] = oracle.stream_controls(api)
    data["crossing"] = oracle.crossing(api)
    data["motion"] = exercise.motion(api, output, args.catalog, args.maps, args.inventory, args.selection)
    write(output / "layers.json", data["motion"])
    data["timed"] = timed(output, library, args, data["motion"])
    assets = data["selection"] == sha(args.selection) and data["catalog"] == sha(args.catalog)
    assets = assets and sha(args.inventory) == data["motion"]["inventory_sha256"]
    data["unchanged"] = source == provenance() and data["library"] == sha(library) and assets
    data["gates"] = gates(data)
    data["exit"] = int(not all(data["gates"].values()))
    write(output / "receipt.json", data)
    print(json.dumps(dict(gates=data["gates"], sha256=sha(output / "receipt.json"))))
    return data["exit"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true")
    for key in ("library", "cold", "output", "catalog", "maps", "selection", "inventory"):
        parser.add_argument("--" + key, type=lambda p: Path(p).resolve())
    args = parser.parse_args()
    if not (args.catalog and args.maps and args.selection):
        parser.error("catalog, maps and selection required")
    if args.worker and args.library:
        print(json.dumps(worker(bind(args.library), args), allow_nan=False))
        return 0
    if not args.cold or not args.output or not args.inventory:
        parser.error("cold, output and inventory required")
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
