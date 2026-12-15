# 【模块职责】在随机薄柱和死角中独立复核镜头扫掠、16 束方向、连续臂长、双目标透视和消隐覆盖。
# 【上游入口与下游输出】camera_check.py 传入真实 C 桥，逐种子保留几何违例、保护触发、镜头运动及数值误差。
# 【线程模型与不变量】以线段到闭长方体的分段二次最小距离复核，不复用生产包围树或三角面求交。
# 【安全修改指南（供人类与轻量 AI 阅读）】硬截断和常规阻尼分开统计；漏掉的帧和无解帧都不计入几何成功。
from collections import Counter
import ctypes as ct
import hashlib
import json
import math
import random
import time

from verify import write
from zenith_physics_camera import Control, Frame, Pose, Probe, Triplet, geometry


def require(value, message):
    if not value:
        raise ValueError(message)


def boxes(bounds):
    vertices = []
    triangles = []
    for limits in bounds:
        start = len(vertices)
        for code in range(8):
            vertices.append([limits[axis][(code >> axis) & 1] for axis in range(3)])
        for mask in (1, 2, 4):
            a, b = [item for item in (1, 2, 4) if item != mask]
            for face in (start, start + mask):
                triangles.append((face, face + a, face + b))
                triangles.append((face + a, face + b, face + a + b))
    return dict(positions=vertices, triangles=triangles)


def squared(start, end, bounds):
    # 在每个坐标与区间两端相交的参数点处分段；每段内到长方体距离的平方是一个二次函数。
    variables = tuple((u, v - u, a, b) for u, v, (a, b) in zip(start, end, bounds))
    times = {0., 1.}
    for base, rate, low, high in variables:
        if rate:
            for target in (low, high):
                t = (target - base) / rate
                if 0 < t < 1:
                    times.add(t)
    times = sorted(times)
    best = math.inf
    for first, last in zip(times, times[1:]):
        midpoint = (first + last) * .5
        active = []
        for base, rate, low, high in variables:
            position = base + rate * midpoint
            if position < low or position > high:
                nearest = low if position < low else high
                active.append((base - nearest, rate))
        if not active:
            return 0.
        curvature = sum(rate * rate for _, rate in active)
        slope = sum(base * rate for base, rate in active)
        t = max(first, min(last, -slope / curvature)) if curvature else first
        best = min(best, sum((value + rate * t) ** 2 for value, rate in active))
    return best


def corner(seed):
    randomizer = random.Random(seed)
    side = randomizer.uniform(.46, 2.9)
    back = randomizer.uniform(.45, 2.4)
    x = randomizer.uniform(.12, 1.45)
    z = -randomizer.uniform(.55, 2.95)
    radius = randomizer.uniform(.005, .12)
    vertical = (-3., 6.)
    bounds = (
        ((-side - .08, -side), vertical, (-6., 6.)),
        ((-6., 6.), vertical, (-back - .1, -back)),
        ((x - radius, x + radius), vertical, (z - radius, z + radius)),
    )
    fps = randomizer.choice((30, 60, 120, 144, 240))
    rate = randomizer.uniform(2, 6.5) * (1 if seed % 2 else -1)
    yaw = randomizer.uniform(-math.pi, math.pi)
    pitch = randomizer.uniform(-.45, .35)
    control = Control(Triplet(0, 1.5, 0), Triplet(), yaw, pitch, 4.5, .1, 12, 1.35, 16 / 9, 0, 1 / fps, 0)
    return bounds, control, rate


def spin(native, seed, count, trace=None, timings=None):
    bounds, entry, rate = corner(seed)
    room = native.kpu_camera_create(geometry(boxes(bounds)))
    require(room, "rejected boxes")
    pose = Pose()
    frame = Frame()
    stats = Counter()
    least = math.inf
    try:
        for index in range(count):
            prior = pose.eye[:] if pose.live else None
            entry.yaw += rate * entry.seconds
            before = time.perf_counter_ns()
            status = native.kpu_camera_step(room, entry, pose, frame)
            elapsed = time.perf_counter_ns() - before
            if timings is not None:
                timings.append(elapsed)
            if trace is not None:
                trace.update(bytes(pose))
                trace.update(bytes(frame))
            if status != 1:
                stats[f"rejected_{status}"] += 1
                continue
            stats["accepted"] += 1
            stats["clip"] += bool(frame.flags & 4)
            stats["bend"] += bool(frame.flags & 32)
            stats["steer"] += abs(frame.avoidance) > 1.e-8
            stats["fade"] += frame.opacity < 1.
            stats["limited"] += bool(frame.flags & 1)
            stats["casts"] += frame.casts
            stats["triangles"] += frame.tests
            require(frame.casts >= 18, "missing probes")
            require(all(0. <= d <= entry.length for d in frame.whiskers), "whisker error")
            require(abs(math.dist(pose.eye, entry.first) - pose.length) < 1.e-11, "arm length drift")
            if timings is None:
                segments = (entry.first, prior) if prior else (entry.first,)
                distances = (squared(a, pose.eye, box) for a in segments for box in bounds)
                current = math.sqrt(min(distances))
                least = min(least, current)
                stats["breach"] += current < .28 - 1.e-9
    finally:
        native.kpu_camera_release(room)
    return stats, least


def corners(native, output, seeds=10000, frames=12):
    runs = []
    totals = Counter()
    worst = math.inf
    trace = hashlib.sha256()
    for seed in range(1, seeds + 1):
        row, closest = spin(native, seed, frames, trace)
        totals.update(row)
        worst = min(worst, closest)
        runs.append(dict(seed=seed, minimum=closest, counts=row))
    write(output / "corners.json", runs)
    return dict(expected=frames * seeds, observed=totals, minimum=worst, sha256=trace.hexdigest())


def controls(native):
    off_axis = ((.19, .205), (-1., 1.), (-1., -.98))
    data = geometry(boxes((off_axis,)))
    room = native.kpu_camera_create(data)
    require(room, "missing column scene")
    probe = Probe()
    start = Triplet(0, 0, 0)
    end = Triplet(0, 0, -3)
    try:
        require(native.kpu_camera_cast(room, start, end, 0., probe) == 0, "ray control hit")
        require(native.kpu_camera_cast(room, start, end, .28, probe) == 1, "off-axis miss")
        expected = (.98 - math.sqrt(.28 ** 2 - .19 ** 2)) / 3
        require(abs(probe.fraction - expected) < 1.e-12, "column time")
        entry = Control(Triplet(.19, 0, -.98), Triplet(), 0, 0, 4, .2, 8, 1, 1.5, 0, 1 / 60, 0)
        pose = Pose()
        frame = Frame()
        state = bytes(pose)
        require(native.kpu_camera_step(room, entry, pose, frame) == -2, "occupied pivot accepted")
        entry.yaw = math.nan
        require(native.kpu_camera_step(room, entry, pose, frame) == -1, "NaN accepted")
        require(bytes(pose) == state, "failed step committed")
    finally:
        native.kpu_camera_release(room)
    data.triangles[0] = data.vertex_count
    require(not native.kpu_camera_create(data), "bad face accepted")
    return dict(ray_missed=True, sphere_first=probe.fraction, analytic=expected, invalid_rejected=3)
