# 【模块职责】以授权的原始骨骼和动作逐微步查验轻型角色服饰，区分顶点净空、材料应变与墙钟预算。
# 【上游入口与下游输出】提交 verify.py 冷编目录及只读清单；新目录保存散列、独立验算、逐片统计和三轮原样本。
# 【线程模型与不变量】同一机位只运行一个本地构建或测量进程。每种帧率每轮重启，不预热、不删慢帧。
# 【安全修改指南（供人类与轻量 AI 阅读）】单帧超预算仍退出 1；原始标记和几何不得写入源码、日志或公开分发。
import argparse
import ctypes as ct
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import sys
import time

from verify import ENGINE, FLAGS, ROOT, STRICT, TESTS, invoke, provenance, sha, write

sys.path.insert(0, str(ROOT / "tools"))
import fabric_oracle as audit
from measure import timing
from zenith_physics import bind, dispatch, register
from zenith_physics_capture import require
import zenith_physics_cloth as cloth


def executable(cold, source):
    metadata = json.loads((cold / "receipt.json").read_bytes())
    library = cold / "libkritika_physics_next.so"
    inputs = json.loads((cold / "inputs.json").read_bytes())
    require(metadata["sources_unchanged"] and inputs == source, "native build sources do not match")
    require(sha(library) == metadata["linux_library_sha256"], "unexpected native build hash")
    return library, metadata["exit"]


def cli(api, poses, expected):
    parser = argparse.ArgumentParser()
    register(parser.add_subparsers(required=True))
    args = parser.parse_args(("physics", "cloth", "--library", api.library._name))
    frames = []
    for pose in poses:
        landmarks = [list(p) for p in pose.landmarks]
        frames.append(dict(landmarks=landmarks, wind=list(pose.wind), roll=pose.roll))
    data = json.loads(json.dumps(dict(poses=frames, fps=144), allow_nan=False))
    result = dispatch(api, data, args)
    require(result["state_sha256"] == expected and len(result["xyz"]) == 168, "CLI divergence")
    return dict(rate=result["fps"], ticks=result["ticks"], sha256=result["state_sha256"])


def all_rates(native, oracle, first):
    # 额外隔离一秒定姿、减风和带扭转的恢复过程。不是原始动作，结果不能与原片段合并。
    stream = (cloth.Pose * 241)()
    for i in range(len(stream)):
        stream[i] = first
        stream[i].wind[0] = 8. * math.sin(math.pi * min(1., i / 90.))
        stream[i].roll = .3 * math.sin(math.pi * min(1., i / 120.))
    result = audit.episode(native, oracle, stream, tuple(range(30, 241)))
    require(len(result["cadence"]["compared"]) == 211, "incomplete integer cadence coverage")
    return result


def summary(rows):
    validation = [r["validation"] for r in rows]
    report = {}
    for key in ("queries", "discarded", "polynomial", "splits", "intersections", "undecided"):
        report[key] = sum(data[key] for data in validation)
    for key in ("landmarks", "rotation"):
        report[key] = max(data[key] for data in validation)
    minima = (r["minimum"] for r in validation if r["minimum"] is not None)
    report["min_squared_endpoint_narrow_phase"] = min(minima)
    for key in ("microsteps", "projections", "anchor_projection_passes", "local_recoveries"):
        report[key] = sum(r[key] for r in rows)
    report["max_strain"] = {key: max(r["strain_max"][key] for r in rows) for key in audit.METRICS}
    report["min_terminal_chord_m"] = min(r["min_chord_m"] for r in rows)
    report["cadence_bit_exact"] = all(r["cadence"]["cadence_bit_exact"] for r in rows)
    report["hanging_relative"] = max(r["cadence"]["hanging_relative"] for r in rows)
    report["max_key_error"] = max(r["key_error"] for r in rows)
    report["compared"] = {str(hz): sum(r["cadence"]["compared"][str(hz)] for r in rows) for hz in audit.RATES}
    report["clips"] = len(rows)
    meta = [r["source"] for r in rows]
    report["keys"] = sum(r["frames"] for r in meta)
    report["same_names"] = sum(r["full_name_match"] for r in meta)
    report["without_links"] = sum(not r["explicit_link_table"] for r in meta)
    report["nonfinite_outside_chains"] = sum(r["nonfinite_outside_selected"] for r in meta)
    report["outside_affected_clips"] = sum(r["nonfinite_outside_selected"] > 0 for r in meta)
    digest = hashlib.sha256()
    for record in rows:
        digest.update(bytes.fromhex(record["end_digest"]))
    report["terminal_sha256"] = digest.hexdigest()
    return report


def replay(api, output, path, helper):
    native = api.library
    bones, clips, hashes = audit.load(path)
    oracle = ct.CDLL(str(helper))
    audit.signatures(native, oracle)
    records = []
    rooms = {}
    proof = dict(skeleton_hashes=hashes, rooms=rooms)
    count = native.kpu_live()
    for owner, row in clips:
        poses, meta = cloth.original(path, owner, row, bones[owner])
        current = audit.episode(native, oracle, poses)
        current["key_error"] = audit.source_error(path, row, bones[owner], poses)
        current["source"] = meta
        if not records:
            proof["controls"] = audit.rejection(native, oracle, poses)
            proof["integer_rates"] = all_rates(native, oracle, poses[0])
            proof["cli"] = cli(api, poses, current["end_digest"])
        if owner not in rooms and len(poses) >= 241:
            rooms[owner] = audit.coupled(native, poses)
            rooms[owner]["source_sha256"] = row["sha256"]
        records.append(current)
    require(set(rooms) == set(audit.OWNERS) and native.kpu_live() == count, "room coverage or lifetime")
    write(output / "episodes.json", records)
    proof["episodes"] = sha(output / "episodes.json")
    proof["real_motion"] = summary(records)
    return proof


def measure_episode(native, poses, rate, timings, batches, bindings):
    stamp = time.perf_counter_ns()
    handle = native.kpu_fabric_create(poses[0])
    bindings.append(time.perf_counter_ns() - stamp)
    require(handle, "timed actor missing")
    previous = 0
    try:
        stops = audit.cadence(len(poses) - 1, rate)
        for frame, tick in enumerate(stops, start=1):
            count = tick - previous
            pointer = ct.cast(ct.byref(poses, (previous + 1) * ct.sizeof(cloth.Pose)), ct.POINTER(cloth.Pose))
            due = native.kpu_fabric_due(handle, frame, rate)
            require(min(due, len(poses) - 1 - previous) == count, "real presentation cadence differs")
            start = time.perf_counter_ns()
            status = native.kpu_fabric_advance(handle, pointer, count)
            timings.append(time.perf_counter_ns() - start)
            require(status == 1, "timed batch rejected")
            batches.append(count)
            previous = tick
        state = cloth.read(native, handle)
        require(state.tick == len(poses) - 1, "timed episode truncated")
        return hashlib.sha256(bytes(state)).digest()
    finally:
        native.kpu_fabric_release(handle)


def measure(library, path, rate):
    native = bind(library).library
    cloth.configure(native)
    bones, clips, _ = audit.load(path)
    durations, batches, sizes, bindings = [], [], [], []
    digest = hashlib.sha256()
    for owner, row in clips:
        poses, _ = cloth.original(path, owner, row, bones[owner])
        start = len(durations)
        digest.update(measure_episode(native, poses, rate, durations, batches, bindings))
        sizes.append(len(durations) - start)
    data = timing(durations)
    data.update(
        rate=rate, sha256=digest.hexdigest(), batches=batches, episodes=sizes,
        over_budget=sum(value >= 120000 for value in durations), binding=timing(bindings),
    )
    return data


def binding_cost(runs):
    tables = []
    for row in runs:
        data = row["binding"]
        samples = data["samples_ns"]
        require(len(samples) == 179 and min(samples) > 0, "missing binding samples")
        require(data["pid"] == row["pid"], "different binding process")
        calculated = timing(samples)["percentiles_ns"]
        require(data["percentiles_ns"] == calculated, "wrong binding percentile")
        tables.append(calculated)
    return {key: sorted(r[key] for r in tables) for key in tables[0]}


def quantiles(runs, metrics, rate):
    tables = []
    for row in runs:
        samples = row["samples_ns"]
        require(len(samples) == metrics["compared"][str(rate)] and min(samples) > 0, "sample count")
        require(len(row["episodes"]) == 179 and sum(row["episodes"]) == len(samples), "timed clips")
        require(row["sha256"] == metrics["terminal_sha256"], "different timed trajectory")
        require(row["rate"] == rate and sum(row["batches"]) == metrics["microsteps"], "cadence differs")
        require(all(1 <= k <= 8 for k in row["batches"]) and len(row["batches"]) == len(samples), "bad window")
        ordered = sorted(samples)
        expected = {str(p): ordered[math.ceil(p * len(samples) / 100) - 1] for p in (50, 95, 99, 100)}
        require(row["percentiles_ns"] == expected, "wrong percentile")
        require(row["over_budget"] == sum(x >= 120000 for x in samples), "incorrect misses")
        tables.append(expected)
    require(len({r["pid"] for r in runs}) == 3, "expected 3 independent cold runs")
    result = dict(over_budget=[r["over_budget"] for r in runs], per_run=len(runs[0]["samples_ns"]))
    for key in tables[0]:
        values = [r[key] for r in tables]
        result[key] = [min(values), statistics.median(values), max(values)]
    result["binding_ns"] = binding_cost(runs)
    return result


def timed(output, library, path, metrics):
    records = {}
    hashes = {}
    for rate in audit.RATES:
        runs = []
        for index in range(1, 4):
            command = [
                sys.executable, "-B", TESTS / "fabric_check.py", "--measure", str(rate),
                "--library", library, "--selection", path,
            ]
            name = f"cold-{rate}-{index}"
            runs.append(json.loads(invoke(output, command, name)))
            hashes[name] = sha(output / (name + ".stdout"))
        records[str(rate)] = quantiles(runs, metrics, rate)
    return dict(samples_sha256=hashes, wall_ns=records)


def contact_controls(output):
    binary = output / "fabric_support"
    command = [
        "g++", *FLAGS, *STRICT, "-I", ENGINE, "-I", ROOT / "zenith" / "physics",
        TESTS / "fabric_oracle.cpp", TESTS / "fabric_support_check.cpp", "-o", binary,
    ]
    invoke(output, command, "build-support")
    report = json.loads(invoke(output, [binary], "run-support"))
    require(report["seeds"] == report["negative"] == 10000, "negative controls missing")
    require(report["boxes"] == 140000 and report["links"] == 595, "incomplete topology")
    require(report["collapses"] == 20000 and report["feasible"] > 0, "insufficient witness coverage")
    require(report["sample_surplus"] <= 1.e-12 and report["angle_error"] <= 2.e-16, "numeric drift")
    require(report["retained"] < report["boxes"] and report["pruned_ratio"] >= 0.30, "broadphase pruning degraded")
    require(report["zero_hit_witness_ok"] is True, "broadphase zero-hit witness failed")
    report["binary_sha256"] = sha(binary)
    return report


def gates(result):
    real = result["replay"]["real_motion"]
    recovery = result["replay"]["integer_rates"]
    cleared = not real["intersections"] and not real["undecided"]
    validation = recovery["validation"]
    return dict(
        sources=result["unchanged"],
        support=result["contact"]["negative"] == 10000,
        complete=real["clips"] == 179 and real["keys"] == 7512 and real["microsteps"] == 58664,
        cadence=(
            real["cadence_bit_exact"] is True
            and recovery["cadence"]["cadence_bit_exact"] is True
            and real["hanging_relative"] == 0.0
            and recovery["cadence"]["hanging_relative"] == 0.0
            and real["min_terminal_chord_m"] > 0.0
        ),
        original_keys=real["max_key_error"] < 1.e-12,
        continuous=cleared and not validation["intersections"] and not validation["undecided"],
        budget=all(row["100"][2] < 120000 for row in result["cold"]["wall_ns"].values()),
    )


def run(cold, path, output):
    source = provenance()
    library, original_exit = executable(cold, source)
    helper = output / "fabric_oracle.so"
    command = [
        "g++", *FLAGS, *STRICT, "-fPIC", "-shared", "-I", ENGINE,
        TESTS / "fabric_oracle.cpp", "-o", helper,
    ]
    invoke(output, command, "oracle")
    data = dict(
        library=sha(library), cold_exit=original_exit, original_receipt=sha(cold / "receipt.json"),
        oracle=sha(helper), sources=source, selection=sha(path), native_game=False,
        original_garment=False, stock_skins=False, mixed_material_mesh=False,
    )
    data["contact"] = contact_controls(output)
    data["replay"] = replay(bind(library), output, path, helper)
    write(output / "correctness.json", data["replay"])
    data["cold"] = timed(output, library, path, data["replay"]["real_motion"])
    assets_intact = sha(path) == data["selection"] and sha(library) == data["library"]
    data["unchanged"] = source == provenance() and assets_intact
    data["gates"] = gates(data)
    data["exit"] = int(not all(data["gates"].values()))
    write(output / "receipt.json", data)
    print(json.dumps(dict(gates=data["gates"], sha256=sha(output / "receipt.json")), indent=2))
    return data["exit"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--cold", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--measure", type=int, choices=audit.RATES)
    parser.add_argument("--library", type=Path)
    args = parser.parse_args()
    path = args.selection.resolve()
    if args.measure and args.library:
        print(json.dumps(measure(args.library.resolve(), path, args.measure), allow_nan=False))
        return 0
    if not args.cold or not args.output:
        parser.error("supply --cold and --output")
    output = args.output.resolve()
    if output.is_relative_to(ROOT) or any(ch.isspace() for ch in str(output)):
        parser.error("fresh external output required without spaces")
    output.mkdir(parents=True)
    work = output / "tmp"
    work.mkdir()
    os.environ.update(TMPDIR=str(work), PYTHONDONTWRITEBYTECODE="1")
    return run(args.cold.resolve(), path, output)


if __name__ == "__main__":
    raise SystemExit(main())
