#!/usr/bin/env python3
# 【模块职责】冷启动执行 Ultra 多场耦合双轮回放，收集原始时延及确定性状态。
# 【上游入口与下游输出】ctypes 启动已构建本地库，可安装胶囊笼并输出计时、度量和散列。
# 【线程模型与不变量】各 world 分开初始化；区分墙钟和 CPU 样本，不把双轮哈希当游戏实况。
# 【安全修改指南（供人类与轻量 AI 阅读）】改采样保留原始样本和双轮对照，在隔离目录重新冷跑。
"""Run cold twin full-coupling trials, including checks of the actual native state."""

import argparse
import ctypes as c
import hashlib
import json
import math
import platform
import time
from pathlib import Path


def default_library():
    name = {"Windows": "kritika_physics_next.dll", "Darwin": "libkritika_physics_next.dylib"}
    return Path(__file__).with_name(name.get(platform.system(), "libkritika_physics_next.so"))


def load(path=None):
    library = default_library() if path is None else Path(path)
    lib = c.CDLL(str(library.resolve(strict=True)))
    P, I, L, F = c.c_void_p, c.c_int, c.c_uint64, c.c_float
    for name, out, types in [
        ("create", P, [c.c_uint32]),
        ("release", None, [P]),
        ("step", I, [P]),
        ("valid", I, [P]),
        ("live", I, []),
        ("metric", L, [P, I]),
        ("snapshot", c.c_size_t, [P, P, c.c_size_t]),
        ("cage", I, [P, P, I]),
        ("wall", I, [F, F, F, P]),
    ]:
        f = getattr(lib, "kpu_" + name)
        f.restype = out
        f.argtypes = types
    return lib


CHECKPOINT_TICKS = (15, 22, 41, 64, 81, 109, 135, 204)
METRIC_NAMES = (
    "spray", "landings", "contacts", "manifold4", "gjk", "epa", "unresolved", "immersed",
    "warm", "sleepTicks", "awake", "fragments", "volumeMicrolitres", "selfPairs",
    "clothWet", "crestHits", "wetCells",
)


def install_cage(lib, world, cage):
    if not cage:
        return
    tubes = json.loads(cage.read_text(encoding="utf-8"))["tubes"]
    parameters = []
    for tube in tubes:
        parameters.extend(float(value) for value in tube)
    if len(parameters) != 7 * len(tubes):
        raise ValueError("invalid PCA tubes")
    parameter_array = (c.c_float * len(parameters))(*parameters)
    if not lib.kpu_cage(world, parameter_array, len(tubes)):
        raise ValueError("invalid PCA tubes")


def snapshot(lib, world, buffer):
    if not lib.kpu_valid(world):
        raise ValueError("invalid state")
    if lib.kpu_snapshot(world, buffer, len(buffer)) != len(buffer):
        raise RuntimeError("snapshot sizing")
    return buffer.raw


def measure_steps(lib, world, n, dest, buffer):
    hashes = []
    wall_samples = []
    cpu_samples = []
    for tick in range(1, n + 1):
        cpu_start = time.thread_time_ns()
        wall_start = time.perf_counter_ns()
        success = lib.kpu_step(world)
        elapsed = (time.perf_counter_ns() - wall_start) / 1e6
        cpu_samples.append((time.thread_time_ns() - cpu_start) / 1e6)
        if not success:
            raise RuntimeError(("step", tick))
        wall_samples.append(elapsed)
        if dest and tick in CHECKPOINT_TICKS:
            (dest / f"ultra_{tick:04d}.bin").write_bytes(snapshot(lib, world, buffer))
        if tick % (n // 100) == 0:
            hashes.append(hashlib.sha256(snapshot(lib, world, buffer)).hexdigest())
    return hashes, wall_samples, cpu_samples


def read_metrics(lib, world):
    metrics = {name: lib.kpu_metric(world, index + 2) for index, name in enumerate(METRIC_NAMES)}
    if metrics["fragments"] != 20 or abs(metrics["volumeMicrolitres"] - 884736) > 20:
        raise AssertionError("fracture volume")
    if not all(
        metrics[name] > 0
        for name in ("spray", "contacts", "manifold4", "warm", "gjk", "epa", "landings", "immersed")
    ):
        raise AssertionError("coverage")
    return metrics


def summarize_timing(lib, world, n, wall_samples, cpu_samples):
    wall_sorted = sorted(wall_samples)
    summary = {
        f"p{percentile}Ms": wall_sorted[math.ceil(n * percentile / 100) - 1]
        for percentile in (50, 90, 95, 99)
    }
    summary.update(
        cpuP99Ms=sorted(cpu_samples)[math.ceil(n * 0.99) - 1],
        cpuMeanMs=sum(cpu_samples) / n,
        meanMs=sum(wall_samples) / n,
        maxMs=max(wall_samples),
        nativeMeanMs=lib.kpu_metric(world, 1) / n / 1e6,
    )
    return summary


def run(lib, seed, n, dest, cage):
    world = lib.kpu_create(seed)
    if not world:
        raise RuntimeError("arena creation")
    try:
        install_cage(lib, world, cage)
        buffer = c.create_string_buffer(lib.kpu_snapshot(world, None, 0))
        hashes, wall_samples, cpu_samples = measure_steps(lib, world, n, dest, buffer)
        final = hashlib.sha256(snapshot(lib, world, buffer)).hexdigest()
        metrics = read_metrics(lib, world)
        timing = summarize_timing(lib, world, n, wall_samples, cpu_samples)
        return dict(
            ticks=n,
            finiteCheckpoints=len(hashes),
            sha256=hashes,
            final=final,
            snapshotBytes=len(buffer),
            counters=metrics,
            timing=timing,
            underBudget=timing["p99Ms"] < 2.5 and timing["meanMs"] < 1.2,
        )
    finally:
        lib.kpu_release(world)
        if lib.kpu_live():
            raise RuntimeError("native room leak")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("output", type=Path)
    ap.add_argument("--seed", default=6326, type=int)
    ap.add_argument("--steps", default=10000, type=int)
    ap.add_argument("--snapshots", type=Path)
    ap.add_argument("--cage", type=Path)
    ap.add_argument("--library", type=Path, default=default_library(),
                    help="Exact Ultra library built by this project")
    a = ap.parse_args()
    if not 100 <= a.steps <= 1000000 or a.steps % 100:
        ap.error("--steps must be a multiple of 100 in 100..1000000")
    library = a.library.resolve(strict=True)
    lib = load(library)
    pos = c.c_float()
    if a.snapshots:
        a.snapshots.mkdir(exist_ok=True, parents=True)
    for i in range(1000):
        d = 1 if i % 2 else -1
        r = 0.01 + 0.002 * (i % 81)
        start = -d * (0.23 + 0.36 * (i % 109) / 109)
        if lib.kpu_wall(start, d * 100, r, c.byref(pos)) != 1 or d * pos.value > -0.025 - r + 0.000002:
            raise AssertionError(i)
    x, y = [run(lib, a.seed, a.steps, o, a.cage) for o in (a.snapshots, None)]
    equal = x["sha256"] == y["sha256"] and x["final"] == y["final"]
    report = dict(
        seed=a.seed,
        library=library.name,
        library_sha256=hashlib.sha256(library.read_bytes()).hexdigest(),
        ccd=dict(trials=1000, speed=100, thickness=0.05, missed=0),
        twinCheckpointsEqual=equal,
        underBudget=x["underBudget"] and y["underBudget"],
        runs=[x, y],
        liveWorlds=lib.kpu_live(),
        pcaSource=a.cage.name if a.cage else None,
    )
    a.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("bit-exact", equal, x["final"], "counters", x["counters"])
    for v in (x, y):
        print(v["timing"])
    if not equal or not report["underBudget"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
