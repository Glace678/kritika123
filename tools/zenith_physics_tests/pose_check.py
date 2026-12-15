# 【模块职责】对二十个回正关节做独立力矩、能量、真实标记、跨服饰桥及完整房间对照。
# 【上游入口与下游输出】从指定冷编目录和授权清单复核；只输出残差、计数、应变与轨迹散列。
# 【线程模型与不变量】每个样本独占新建角色；无扰动对照、附加角扰动及冷进程性能分开记录。
# 【安全修改指南（供人类与轻量 AI 阅读）】应用于自有显示层。原始动作为测量载体，扰动和等效惯量均是自有输入。
import argparse
from collections import Counter
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import sys

import numpy as np

from verify import ENGINE, FLAGS, ROOT, STRICT, TESTS, distribution, invoke, provenance, sha, write

sys.path.insert(0, str(ROOT / "tools"))
from fabric_check import executable
import fabric_oracle as fabric
from measure import timing
import pose_inputs as inputs
import pose_oracle as oracle
from zenith_physics import bind, dispatch, register
from zenith_physics_capture import require
import zenith_physics_cloth as cloth
import zenith_physics_pose as rig


def cloth_input(states):
    poses = (cloth.Pose * len(states))()
    for index, value in enumerate(states):
        poses[index] = value.driven
    return poses


def routing(api, config, samples, states, final):
    parser = argparse.ArgumentParser()
    register(parser.add_subparsers(required=True))
    args = parser.parse_args(("physics", "cloth", "--library", api.library._name))
    poses = []
    for sample in samples:
        points = [list(x) for x in sample.source.landmarks]
        orientations = [list(q) for q in sample.wxyz]
        pushes = []
        for joint, entry in enumerate(sample.impulse):
            if any(entry):
                pushes.append(dict(joint=joint, world=list(entry)))
        poses.append(dict(landmarks=points, wxyz=orientations, impulses=pushes))
    response = dict(
        inertia=list(config.inertia), angular_rate=config.angular_rate, damping_ratio=config.damping_ratio,
    )
    data = dict(poses=poses, fps=144, response=response)
    result = dispatch(api, json.loads(json.dumps(data, allow_nan=False)), args)
    trace = hashlib.sha256()
    for index in range(1, len(states)):
        trace.update(bytes(states[index]))
    require(result["response"]["sha256"] == trace.hexdigest(), "joint CLI drift")
    require(result["state_sha256"] == hashlib.sha256(bytes(final)).hexdigest(), "garment CLI drift")
    return dict(ticks=result["ticks"], joints=trace.hexdigest(), garment=result["state_sha256"])


def pose_stream(native, path, owner, row, bones, seed):
    samples, meta = rig.source(path, owner, row, bones)
    config = inputs.parameters(seed % 5)
    plain = inputs.stream(native, config, samples)
    positions = oracle.block(samples, "source", 3)
    neutral = oracle.block(plain, "driven", 3)
    require(np.array_equal(positions, neutral), "neutral pose differs from markers")
    original = cloth_input(plain)
    base = fabric.source_error(path, row, bones, original)
    inputs.disturb(samples, config, seed)
    states = inputs.stream(native, config, samples)
    changed = np.any(oracle.block(states, "driven", 3) != neutral, axis=(1, 2))
    record = dict(
        source=meta, seed=seed, key_error=base, microsteps=len(samples) - 1, changed=int(changed.sum()),
        metrics=inputs.compare(config, samples, states), sha256=hashlib.sha256(bytes(states)).hexdigest(),
    )
    return samples, states, config, record


def review(api, output, path, helper):
    native = api.library
    rig.setup(native)
    independent = ct.CDLL(str(helper))
    fabric.signatures(native, independent)
    bones, clips, hashes = fabric.load(path)
    records = []
    rooms = {}
    cases = dict(rigs=hashes, rooms=rooms)
    for seed, pair in enumerate(clips, 1):
        owner, row = pair
        samples, states, config, record = pose_stream(native, path, owner, row, bones[owner], seed)
        adjusted = cloth_input(states)
        try:
            proof = fabric.reference(native, independent, adjusted, (240,))
        except ValueError as error:
            record["rejected_garment"] = str(error)
            records.append(record)
            continue
        _, final, _, peaks, check = proof
        record.update(strain=peaks, clearance=check, recoveries=final.recoveries)
        if owner not in rooms and len(states) >= 241:
            rooms[owner] = fabric.coupled(native, adjusted)
        if "dispatch" not in cases:
            cases["dispatch"] = routing(api, config, samples, states, final)
            cases["rejections"] = inputs.rejected(native, samples[0])
            cases["random"] = inputs.seeds(native, samples[0])
            cases["recovery"] = inputs.settling(native, samples[0])
        records.append(record)
    write(output / "episodes.json", records)
    cases["episodes"] = sha(output / "episodes.json")
    cases["motion"] = summary(records)
    return cases


def summary(records):
    statistics = oracle.aggregate([r["metrics"] for r in records])
    verified = [r for r in records if "clearance" in r]
    geometry = Counter()
    for record in verified:
        for field in ("queries", "intersections", "undecided", "splits"):
            geometry[field] += record["clearance"][field]
        geometry["recoveries"] += record["recoveries"]
    source = [r["source"] for r in records]
    return dict(
        clips=len(source), keys=sum(m["frames"] for m in source), changed=sum(r["changed"] for r in records),
        key_error=max(r["key_error"] for r in records), microsteps=sum(r["microsteps"] for r in records),
        off_chain_nonfinite=sum(m["nonfinite_outside_selected"] for m in source), metrics=statistics,
        min_scale=min(m["min_scale"] for m in source), max_scale=max(m["max_scale"] for m in source),
        accepted_garments=len(verified), rejected_garments=len(source) - len(verified), geometry=geometry,
        strain={key: max((r["strain"][key] for r in verified), default=None) for key in fabric.METRICS},
    )


def measure(library, path):
    native = bind(library).library
    rig.setup(native)
    bones, clips, _ = fabric.load(path)
    times = []
    digest = hashlib.sha256()
    for seed, pair in enumerate(clips, 1):
        owner, row = pair
        samples, _ = rig.source(path, owner, row, bones[owner])
        config = inputs.parameters(seed % 5)
        inputs.disturb(samples, config, seed)
        length = min(len(samples), 1001 - len(times))
        states = inputs.stream(native, config, inputs.segment(samples, 0, length), timing=times)
        digest.update(bytes(states))
        if len(times) == 1000:
            break
    return dict(**timing(times), sha256=digest.hexdigest())


def timed(output, library, selection):
    runs = []
    for index in range(1, 4):
        command = [
            sys.executable, "-B", TESTS / "pose_check.py", "--measure", library, "--selection", selection,
        ]
        runs.append(json.loads(invoke(output, command, f"cold-{index}")))
    write(output / "timings.json", runs)
    return dict(wall_ns=distribution(runs), raw=sha(output / "timings.json"))


def gates(data):
    proof = data["proof"]
    result = proof["motion"]
    controls = proof["random"]
    geometry = result["geometry"]
    settled = all(oracle.passed(r["metrics"]) and r["ratio"] < 1.e-12 for r in proof["recovery"])
    return dict(
        sources=data["unchanged"], real_pose=oracle.passed(result["metrics"]),
        original=result["keys"] == 7512 and result["microsteps"] == 58664 and result["key_error"] < 1.e-12,
        independent=oracle.passed(controls["metrics"]) and controls["reversed_against_first"] == 200000,
        room=set(proof["rooms"]) == set(fabric.OWNERS), recovery=settled,
        integrated=result["accepted_garments"] == 179 and not result["rejected_garments"],
        continuous=not geometry["intersections"] and not geometry["undecided"],
    )


def run(output, directory, selection):
    source = provenance()
    library, previous = executable(directory, source)
    helper = output / "fabric_oracle.so"
    command = [
        "g++", *FLAGS, *STRICT, "-shared", "-fPIC", "-I", ENGINE,
        TESTS / "fabric_oracle.cpp", "-o", helper,
    ]
    invoke(output, command, "oracle")
    result = dict(
        library=sha(library), original_receipt=sha(directory / "receipt.json"), cold_exit=previous,
        sources=source,
        selection=sha(selection), oracle=sha(helper), full_character=False, stock_client=False,
        perturbation="self-authored neutral angular disturbances only", gameplay_contacts=False,
    )
    result["proof"] = review(bind(library), output, selection, helper)
    result["timed"] = timed(output, library, selection)
    result["unchanged"] = source == provenance() and result["selection"] == sha(selection)
    result["gates"] = gates(result)
    result["exit"] = int(not all(result["gates"].values()))
    write(output / "receipt.json", result)
    print(json.dumps(dict(gates=result["gates"], sha256=sha(output / "receipt.json"))))
    return result["exit"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--cold", type=Path)
    parser.add_argument("--measure", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    selection = args.selection.resolve()
    if args.measure:
        print(json.dumps(measure(args.measure.resolve(), selection), allow_nan=False))
        return 0
    if not args.cold or not args.output:
        parser.error("provide --cold and --output")
    output = args.output.resolve()
    require(not output.is_relative_to(ROOT), "fresh external path required")
    (output / "tmp").mkdir(parents=True)
    require(len(list(output.iterdir())) == 1, "nonempty destination")
    os.environ.update(TMPDIR=str(output / "tmp"), PYTHONDONTWRITEBYTECODE="1")
    return run(output, args.cold.resolve(), selection)


if __name__ == "__main__":
    raise SystemExit(main())
