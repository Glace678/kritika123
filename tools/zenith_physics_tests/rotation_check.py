# 【模块职责】对导出旋转步进执行十万步守恒、网格细化、非法值拒绝与随机反向积分。
# 【上游入口与下游输出】verify.py 调用；独立读取共享库与高精度参考，输出原始轨迹和验收量。
# 【线程模型与不变量】在独立进程内执行，不把输出动量重置到起始值，不修改渲染状态。
# 【安全修改指南（供人类与轻量 AI 阅读）】运行本文件并传入共享库和新建 JSON 路径。
import ctypes as ct
import json
import math
from pathlib import Path
import random
import sys

from gauss_reference import INERTIA, INITIAL, MOMENTUM, reference

State = ct.c_double * 7
Axes = ct.c_double * 3


def bind(library):
    native = ct.CDLL(str(library.resolve()))
    advance = native.kpu_rotation_step
    advance.argtypes = (ct.POINTER(ct.c_double), ct.POINTER(ct.c_double), ct.c_double)
    advance.restype = ct.c_int
    return advance


def matrix(state):
    scalar, x, y, z = state[:4]
    return (
        (1 - 2 * (y * y + z * z), 2 * (x * y - z * scalar), 2 * (x * z + y * scalar)),
        (2 * (x * y + z * scalar), 1 - 2 * (x * x + z * z), 2 * (y * z - x * scalar)),
        (2 * (x * z - y * scalar), 2 * (y * z + x * scalar), 1 - 2 * (x * x + y * y)),
    )


def dot(first, second):
    return first[0] * second[0] + first[1] * second[1] + first[2] * second[2]


def invariant_run(advance):
    state = State(*INITIAL)
    inertia = Axes(*INERTIA)
    peak = orthogonal = 0
    history = []
    for tick in range(1, 100001):
        if not advance(state, inertia, 1 / 120):
            raise ArithmeticError(("Newton failure", tick))
        rotation = matrix(state)
        defect2 = 0
        for row, left in enumerate(rotation):
            for column, right in enumerate(rotation):
                defect2 += (dot(left, right) - (row == column)) ** 2
        world = tuple(dot(row, state[4:]) for row in rotation)
        drift = math.dist(world, MOMENTUM) / math.hypot(*MOMENTUM)
        if not math.isfinite(defect2 + drift):
            raise ArithmeticError(("invalid trajectory", tick))
        peak = max(peak, drift)
        orthogonal = max(orthogonal, math.sqrt(defect2))
        if tick % 5000 == 0:
            history.append(dict(tick=tick, state=state[:], max_drift=peak, max_orthogonality=orthogonal))
    return dict(steps=100000, max_world_momentum_drift=peak, max_orthogonality=orthogonal, checkpoints=history)


def observed_order(advance, truth):
    rows = []
    inertia = Axes(*INERTIA)
    for scale in (1, 2, 4):
        state = State(*INITIAL)
        step = 1 / (16 * scale)
        samples = []
        errors = []
        for expected in truth["fine_states"]:
            for _ in range(scale):
                if not advance(state, inertia, step):
                    raise ArithmeticError("reference trajectory step rejected")
            samples.append(state[:])
            errors.append(math.dist(state[:], [float(v) for v in expected]))
        rows.append(dict(seconds=step, max_error=max(errors), errors=errors, samples=samples))
    slopes = [math.log2(a["max_error"] / b["max_error"]) for a, b in zip(rows, rows[1:])]
    return dict(rows=rows, orders=slopes)


def invalid_inputs(advance):
    state = State(*INITIAL)
    original = bytes(state)
    invalid = [
        (Axes(1, 1, 3), 0.01), (Axes(1, 0, 1), 0.01), (Axes(1, math.nan, 1), 0.01),
        (Axes(*INERTIA), math.inf), (Axes(*INERTIA), 1.1), (None, 0.1),
    ]
    for principal, seconds in invalid:
        if advance(state, principal, seconds) or bytes(state) != original:
            raise ArithmeticError("invalid rotation was committed")
    if advance(None, Axes(*INERTIA), 0.1) or advance(State(), Axes(*INERTIA), 0.1):
        raise ArithmeticError("null or invalid quaternion accepted")
    return len(invalid) + 2


def random_invariants(advance):
    maximum = 0
    counts = {"zero": 0, "taylor": 0, "ordinary": 0}
    for seed in range(10000):
        rng = random.Random(seed)
        lengths = [rng.uniform(.25, 2.5) ** 2 for _ in range(3)]
        inertia = Axes(*(sum(lengths) - axis for axis in lengths))
        speed = rng.uniform(.1, 3)
        if seed % 4 == 0:
            speed = 0
        elif seed % 4 == 1:
            speed = 10 ** rng.uniform(-15, -5)
        momentum = [axis * speed * rng.uniform(-1, 1) for axis in inertia]
        state = State(1, 0, 0, 0, *momentum)
        initial = state[:]
        step = rng.uniform(.0001, .045)
        if not advance(state, inertia, step) or not advance(state, inertia, -step):
            raise ArithmeticError(("reverse rejected", seed))
        error = math.dist(state[:], initial) / max(1, math.hypot(*momentum))
        if not math.isfinite(error):
            raise ArithmeticError(("nonfinite", seed))
        maximum = max(error, maximum)
        if speed == 0:
            counts["zero"] += 1
        elif speed < 1.e-4:
            counts["taylor"] += 1
        else:
            counts["ordinary"] += 1
    return dict(seeds=10000, max_reverse_error=maximum, partitions=counts)


def run(library):
    advance = bind(library)
    result = invariant_run(advance)
    result.update(random_invariants(advance))
    result["invalid_rejected"] = invalid_inputs(advance)
    result["oracle"] = reference()
    result.update(observed_order(advance, result["oracle"]))
    return result


if __name__ == "__main__":
    report = run(Path(sys.argv[1]))
    with Path(sys.argv[2]).open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, allow_nan=False)
    for key in ("orders", "max_reverse_error", "max_world_momentum_drift", "max_orthogonality"):
        print(key, report[key])
    if min(report["orders"]) < 1.98 or report["max_world_momentum_drift"] >= 1.e-12:
        raise SystemExit(1)
    if report["max_orthogonality"] >= 1.e-13 or report["max_reverse_error"] >= 1.e-11:
        raise SystemExit(1)
