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
    triangle = dict(positions=((0., 0., 0.), (2., 0., 0.), (0., 2., 0.)), triangles=((0, 1, 2),))
    triangle["positions"] = list(map(list, triangle["positions"]))
    room = native.kpu_camera_create(geometry(triangle))
    require(room, "single triangle rejected")
    try:
        flat = Probe()
        a, b = Triplet(-1, .25, 0), Triplet(1, .25, 0)
        require(native.kpu_camera_cast(room, a, b, 0., flat) == 1, "coplanar gap missed")
        require(flat.fraction == .5, "coplanar earliest root")
        a, b = Triplet(1.9, 1.9, -1), Triplet(1.9, 1.9, 1)
        require(native.kpu_camera_cast(room, a, b, .28, flat) == 0, "AABB false positive")
    finally:
        native.kpu_camera_release(room)
    data.triangles[0] = data.vertex_count
    require(not native.kpu_camera_create(data), "bad face accepted")
    return dict(
        ray_missed=True, sphere_first=probe.fraction, analytic=expected,
        invalid_rejected=3, coplanar=True, hollow=True,
    )


def project(point, pose, fov, aspect):
    # 独立的先偏航、再俯仰坐标旋转；不读取生产代码给出的 forward。
    x, y, z = (a - b for a, b in zip(point, pose.eye))
    side = x * math.cos(pose.yaw) - z * math.sin(pose.yaw)
    depth = z * math.cos(pose.yaw) + x * math.sin(pose.yaw)
    vertical = y * math.cos(pose.pitch) - depth * math.sin(pose.pitch)
    ahead = depth * math.cos(pose.pitch) + y * math.sin(pose.pitch)
    if ahead <= .01:
        return (-1., -1.)
    scale = .5 / (math.tan(fov / 2) * ahead)
    return (.5 + scale * side, .5 - scale * vertical * aspect)


def visible(pixel):
    return .16 <= pixel[0] <= .84 and .18 <= pixel[1] <= .82


def movement(index, giant, fps, focus, aspect=16 / 9):
    t = index / fps
    if giant:
        # 1.8 秒起落，横移 8 米，峰值上抬 6 米。前后保留正常姿态，所有过渡帧都在分母内。
        u = max(0., min(1., (t - .35) / 1.8))
        reach = math.sin(math.pi * u) ** 2
        a = Triplet(0, 1.4, 0)
        b = Triplet(-4. + u * 8, 2.6 + reach * 6., 4. - 7. * u)
        air = b[1] - 1.
    else:
        phase = t * (15. * math.pi / 5.)
        lift = math.sin(math.pi * t / 5.) ** 2
        a = Triplet(-1 - .4 * math.cos(t), 1.4 + 5 * lift, .5 * math.sin(t))
        b = Triplet(2.5 + math.sin(t), 1.8 + 5.5 * lift + 1.4 * math.sin(phase) ** 2, 1 - .4 * math.cos(t))
        air = a[1] - 1.
    yaw = .24 * math.sin(2.1 * t)
    return Control(a, b, yaw, -.17, 4.5, .25, 25., 1.4, aspect, focus, 1 / fps, air)


def duel_frame(native, scene, pose, entry, frame):
    require(native.kpu_camera_step(scene, entry, pose, frame) == 1, "free framing failed")
    mix = tuple(a + (b - a) * entry.focus for a, b in zip(entry.first, entry.second))
    require(math.dist(mix, frame.pivot) < 1.e-12, "wrong weighted pivot")
    require(entry.fov_x <= frame.fov_x <= entry.fov_x + math.radians(8) + 1.e-12, "zoom excursion")
    a = project(entry.first, pose, frame.fov_x, entry.aspect)
    b = project(entry.second, pose, frame.fov_x, entry.aspect)
    error = max(math.dist(a, frame.primary), math.dist(b, frame.secondary))
    require(error < 1.e-10, "projection error")
    inside = visible(a) and visible(b)
    require(bool(frame.flags & 8) == inside, "unreliable safety flag")
    return dict(
        inside=inside, error=error, first=a, second=b, arm=pose.length, speed=pose.velocity,
        target=frame.desired, clipped=bool(frame.flags & 4), delta_fov=frame.fov_x - entry.fov_x,
    )


def framing(native, room, output):
    summary = {}
    for giant in (False, True):
        rows = []
        worst = 1.
        for focus in (.22, .3, .38):
            for fps in (30, 60, 120, 144, 240):
                camera = Pose()
                frame = Frame()
                count = 3 * fps if giant else 5 * fps
                hits = 0
                for i in range(count):
                    request = movement(i, giant, fps, focus)
                    state = duel_frame(native, room, camera, request, frame)
                    state.update(i=i, focus=focus, fps=fps)
                    hits += state["inside"]
                    rows.append(state)
                worst = min(worst, hits / count)
        key = "giant" if giant else "aerial"
        if output:
            write(output / f"{key}.json", rows)
        summary[key] = dict(
            frames=len(rows), safe=sum(r["inside"] for r in rows), clipped=sum(r["clipped"] for r in rows),
            worst_group=worst, ratio=sum(r["inside"] for r in rows) / len(rows),
            projection_error=max(r["error"] for r in rows),
            fov_degree=max(math.degrees(r["delta_fov"]) for r in rows),
        )
    return summary


def spring_case(native, scene, start, end, fps):
    omega = 42. if end < start else 5.5
    command = Control(Triplet(), Triplet(), 0., 0., start, .2, 20., 1.4, 1.5, 0, 1 / fps, 0)
    pose = Pose()
    frame = Frame()
    require(native.kpu_camera_step(scene, command, pose, frame) == 1, "spring initial")
    command.length = end
    position_error = 0.
    velocity_error = 0.
    for i in range(1, 2 * fps + 1):
        require(native.kpu_camera_step(scene, command, pose, frame) == 1, "spring rejected")
        t = i / fps
        factor = (start - end) * math.exp(-omega * t)
        actual = end + factor * (1. + omega * t)
        speed = -factor * omega ** 2 * t
        position_error = max(position_error, abs(actual - pose.length))
        velocity_error = max(velocity_error, abs(speed - pose.velocity))
        require(not (frame.flags & 4), "hard clipping despite free space")
    return dict(
        start=start, end=end, fps=fps, time_constant_ms=1000 / omega, duration=2.,
        position_error=position_error, velocity_error=velocity_error,
    )


def switching(native, scene):
    # 给非零初始速度，正好经过一次误差零点。用全段闭式转移核对两侧速度及不同步长的合成性。
    target = 5.
    speed = -42.
    start = 5.5
    event = .5 / 21.
    velocity = -21. * math.exp(-42. * event)
    final = .2
    remainder = final - event
    exact = target + remainder * velocity * math.exp(-5.5 * remainder)
    derivative = velocity * (1. - 5.5 * remainder) * math.exp(-5.5 * remainder)
    peak = 0.
    for pieces in (1, 2, 4, 6, 12, 18, 36, 48):
        command = Control(Triplet(), Triplet(), 0, 0, target, .2, 20, 1.4, 1.5, 0, final / pieces, 0)
        pose = Pose(Triplet(0, 0, -start), start, speed, 0., 0., 0., 1)
        frame = Frame()
        for _ in range(pieces):
            require(native.kpu_camera_step(scene, command, pose, frame) == 1, "spring crossing failed")
        peak = max(peak, abs(pose.length - exact), abs(pose.velocity - derivative))
    return dict(time=event, speed=velocity, combined_error=peak)


def dynamics(native, output):
    scene = native.kpu_camera_create(geometry({}))
    require(scene, "empty scene")
    try:
        cases = []
        for fps in (30, 60, 120, 144, 240):
            for start, end in ((6., 2.), (2., 6.)):
                cases.append(spring_case(native, scene, start, end, fps))
        require(max(max(c["position_error"], c["velocity_error"]) for c in cases) < 1.e-10, "spring drift")
        crossing = switching(native, scene)
        require(crossing["combined_error"] < 1.e-10, "lost stiffness switch")
        return dict(spring=cases, crossing=crossing, framing=framing(native, scene, output))
    finally:
        native.kpu_camera_release(scene)
