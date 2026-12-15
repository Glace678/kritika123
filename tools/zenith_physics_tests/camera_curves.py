# 【模块职责】以独立旋转群库重算球面四元样条，交叉核对时长、投影视轴、角速度和三阶导数。
# 【上游入口与下游输出】camera_check 传入新编译的原生库，按 10000 个种子保留逐段测量和故意失配的对照组。
# 【线程模型与不变量】分批独立计算单位四元数，世界角速度、体角速度和起点对数图表三个口径同时检查。
# 【安全修改指南（供人类与轻量 AI 阅读）】离散采样仅是对照，不得把它当连续上界证明或四小时人体舒适度认证。
import ctypes as ct
import hashlib
import math
import time

import numpy as np
from scipy.spatial.transform import Rotation

from camera_oracle import boxes, require
from measure import timing
from verify import write
from zenith_physics_camera import Image, Plan, Real, Schedule, Triplet, geometry, shot_api


def build(keys, seconds):
    raw = (Real * 16)(*np.roll(keys, 1, axis=1).reshape(-1))
    return Plan(raw, Triplet(0, 1.5, 0), 3., seconds)


def keys_for(seed, span=1.6):
    rng = np.random.default_rng(seed)
    origin = Rotation.random(random_state=rng)
    keys = [origin.as_quat()]
    for _ in range(3):
        direction = rng.standard_normal(3)
        angle = rng.uniform(.01, span)
        origin = origin * Rotation.from_rotvec(direction * (angle / np.linalg.norm(direction)))
        keys.append(origin.as_quat() * rng.choice((-1., 1.)))
    return np.asarray(keys), float(rng.uniform(.1, .65))


def create(native, room, plan, check=1):
    schedule = Schedule()
    handle = ct.c_void_p()
    status = native.kpu_camera_shot(room, plan, ct.byref(handle), schedule)
    require(status == check, f"wrong shot decision: expected {check}, got {status}")
    if check != 1:
        require(not handle.value and schedule.seconds == 0., "rejected shot published")
        return None, None
    require(plan.requested <= schedule.seconds <= 120, "unsafe duration")
    require(schedule.probes == 128 and 0 <= schedule.jerk_bound <= 180., "invalid curve bound")
    return handle, schedule


def negative(native, scene):
    keys = np.tile((0., 0., 0., 1.), (4, 1))
    shot = build(keys, .4)
    block = ((-.8, .8), (.5, 2.5), (-1.1, -1.))
    room = native.kpu_camera_create(geometry(boxes((block,))))
    require(room, "invalid blocker")
    try:
        create(native, room, shot, -3)
    finally:
        native.kpu_camera_release(room)
    shot.wxyz[0] = math.nan
    create(native, scene, shot, -1)
    keys[2] = (1., 0., 0., 0.)
    create(native, scene, build(keys, .4), -1)
    keys[2] = (0., 0., 0., -1.)
    handle, schedule = create(native, scene, build(keys, .4))
    try:
        frame = Image()
        for timepoint in (-1., 1., math.nan):
            require(not native.kpu_camera_sample(handle, timepoint, frame), "invalid sample accepted")
        require(native.kpu_camera_sample(handle, schedule.seconds, frame), "antipodal representation refused")
        require(frame.wxyz[:] == [1., 0., 0., 0.], "antipodal representation flipped axis")
    finally:
        native.kpu_camera_cut(handle)
    return dict(blocked=True, bad_plan=2, bad_times=3, antipode_equivalent=True)


def tangent(before, at, after):
    left = (at.inv() * before).as_rotvec()
    right = (at.inv() * after).as_rotvec()
    return at * Rotation.from_rotvec(-.25 * (left + right))


def slerp(a, b, steps):
    turn = (a.inv() * b).as_rotvec()
    return a * Rotation.from_rotvec(turn * steps[:, None])


def independent(knots, samples):
    paths = [Rotation.from_quat(np.repeat(knots[:, i], samples, axis=0)) for i in range(4)]
    p, a, b, q = paths
    one = tangent(p, a, b)
    two = tangent(a, b, q)
    t = np.tile(np.linspace(0., 1., samples), len(knots))
    phase = (35. - 84. * t + 70. * t ** 2 - 20. * t ** 3) * t ** 4
    interpolated = slerp(a, b, phase)
    auxiliary = slerp(one, two, phase)
    return slerp(interpolated, auxiliary, 2. * phase * (1. - phase)), a


def difference(data, n, count, order, step):
    samples = data.reshape((n, count, 3))
    difference = np.diff(samples, n=order, axis=1)
    return np.linalg.norm(difference, axis=2).max(axis=1) / step ** 3


def angular(measured, start, n, samples, step):
    chart = (start.inv() * measured).as_rotvec()
    before = measured.as_quat().reshape((n, samples, 4))[:, :-1]
    after = measured.as_quat().reshape((n, samples, 4))[:, 1:]
    p = Rotation.from_quat(before.reshape((-1, 4)))
    q = Rotation.from_quat(after.reshape((-1, 4)))
    body = (p.inv() * q).as_rotvec()
    world = (q * p.inv()).as_rotvec()
    return (
        difference(chart, n, samples, 3, step),
        difference(body, n, samples - 1, 2, step),
        difference(world, n, samples - 1, 2, step),
    )


def computed(keys, records, durations):
    n, samples, _ = records.shape
    reference, start = independent(keys, samples)
    quaternions = np.roll(records[:, :, :4], -1, axis=2)
    actual = Rotation.from_quat(quaternions.reshape((-1, 4)))
    errors = (actual.inv() * reference).magnitude().reshape((n, samples))
    forward = reference.apply((0., 0., 1.)).reshape((n, samples, 3))
    up = reference.apply((0., 1., 0.)).reshape((n, samples, 3))
    eyes = np.array([0., 1.5, 0.]) - 3. * forward
    pose_error = np.max(np.abs(records[:, :, 4:7] - eyes), axis=(1, 2))
    forward_error = np.max(np.abs(records[:, :, 7:10] - forward), axis=(1, 2))
    up_error = np.max(np.abs(records[:, :, 10:13] - up), axis=(1, 2))
    axis_error = np.maximum.reduce((pose_error, forward_error, up_error))
    derivatives = angular(actual, start, n, samples, durations / (samples - 1))
    return np.maximum(errors.max(axis=1), axis_error), *derivatives


def batch(native, scene, seeds, intervals, trace):
    keys = []
    records = []
    rows = []
    for seed in seeds:
        rotations, requested = keys_for(seed)
        plan = build(rotations, requested)
        handle, schedule = create(native, scene, plan)
        try:
            frames = (Image * (intervals + 1))()
            for i in range(intervals + 1):
                instant = (i / intervals) * schedule.seconds
                require(native.kpu_camera_sample(handle, instant, frames[i]), "sample failed")
            trace.update(bytes(frames))
            rows.append(dict(seed=seed, requested=requested, actual=schedule.seconds, bound=schedule.jerk_bound))
            keys.append(rotations)
            records.append(np.frombuffer(bytes(frames), dtype=np.float64).reshape((intervals + 1, 13)))
        finally:
            native.kpu_camera_cut(handle)
    durations = np.asarray([r["actual"] for r in rows])
    errors, chart, body, world = computed(np.asarray(keys), np.asarray(records), durations)
    for i, record in enumerate(rows):
        observed = max(chart[i], body[i], world[i])
        raw = observed * (record["actual"] / record["requested"]) ** 3
        record.update(
            error=float(errors[i]), chart=float(chart[i]), body=float(body[i]),
            world=float(world[i]), unretimed=float(raw),
        )
    return rows


def series(native, output, count=10000, intervals=64):
    shot_api(native)
    room = native.kpu_camera_create(geometry({}))
    require(room, "missing free space")
    trace = hashlib.sha256()
    rows = []
    try:
        controls = negative(native, room)
        for index in range(0, count, 100):
            seeds = range(index + 1, min(count, index + 100) + 1)
            rows.extend(batch(native, room, seeds, intervals, trace))
    finally:
        native.kpu_camera_release(room)
    if output:
        write(output / "curves.json", rows)
    return dict(
        segments=count, samples=count * (intervals + 1), controls=controls, sha256=trace.hexdigest(),
        max_error=max(r["error"] for r in rows), max_certificate=max(r["bound"] for r in rows),
        max_world=max(r["world"] for r in rows), max_body=max(r["body"] for r in rows),
        max_chart=max(r["chart"] for r in rows),
        counterexamples_without_retiming=sum(int(r["unretimed"] > 180.) for r in rows),
        above_bound=sum(int(max(r["world"], r["body"], r["chart"]) > r["bound"] + 1.e-5) for r in rows),
        longest=max(r["actual"] for r in rows), human_comfort_tested=False,
    )


def cold_curve(native):
    shot_api(native)
    room = native.kpu_camera_create(geometry({}))
    require(room, "missing curve scene")
    samples = []
    trace = hashlib.sha256()
    frame = Image()
    try:
        for seed in range(1, 101):
            keys, requested = keys_for(seed)
            handle, schedule = create(native, room, build(keys, requested))
            try:
                for i in range(10):
                    instant = schedule.seconds * (i / 10)
                    before = time.perf_counter_ns()
                    status = native.kpu_camera_sample(handle, instant, frame)
                    samples.append(time.perf_counter_ns() - before)
                    trace.update(bytes(frame))
                    require(status, "curve sample unavailable")
            finally:
                native.kpu_camera_cut(handle)
    finally:
        native.kpu_camera_release(room)
    return dict(**timing(samples), sha256=trace.hexdigest())


def cold_schedule(native):
    shot_api(native)
    room = native.kpu_camera_create(geometry({}))
    require(room, "missing schedule scene")
    samples = []
    trace = hashlib.sha256()
    try:
        for seed in range(1, 1001):
            keys, requested = keys_for(seed)
            plan = build(keys, requested)
            schedule = Schedule()
            handle = ct.c_void_p()
            begin = time.perf_counter_ns()
            status = native.kpu_camera_shot(room, plan, ct.byref(handle), schedule)
            samples.append(time.perf_counter_ns() - begin)
            try:
                require(status == 1 and handle.value and schedule.probes == 128, "schedule construction failed")
                require(requested <= schedule.seconds <= 120. and schedule.jerk_bound <= 180., "unsafe timing")
                trace.update(bytes(schedule))
            finally:
                native.kpu_camera_cut(handle)
    finally:
        native.kpu_camera_release(room)
    return dict(**timing(samples), sha256=trace.hexdigest())
