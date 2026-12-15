# 【模块职责】构造自有惯性扰动和真实世界姿态组合，保留方向对照、恢复状态及非法批次的原子性校验。
# 【上游入口与下游输出】姿态验证器提交首帧和完整世界旋转；输出单步轨迹统计，不输出关节原始位姿。
# 【线程模型与不变量】每一随机样本从中立姿态新建控制器；种子独立，禁止沿用上例速度或材料参数。
# 【安全修改指南（供人类与轻量 AI 阅读）】扰动仅为方向性和惯性检验，不代表真实角色或装备参数。
import ctypes as ct
import hashlib
import math
import time

import numpy as np

import pose_oracle as oracle
from zenith_physics_capture import require
import zenith_physics_pose as rig


def parameters(group=0):
    values = tuple(.015 + .007 * ((i + group) % 17) for i in range(20))
    return rig.Config((rig.Real * 20)(*values), 12. + 6. * group, .35 + .29 * group)


def segment(values, index, length):
    count = values._type_ * length
    return count.from_buffer(values, index * ct.sizeof(values._type_))


def one(native, handle, sample, frame, timing=None):
    size = ct.sizeof(frame)
    if timing is None:
        status = native.kpu_rig_step(handle, sample, frame, size)
    else:
        start = time.perf_counter_ns()
        status = native.kpu_rig_step(handle, sample, frame, size)
        timing.append(time.perf_counter_ns() - start)
    require(status == 1, f"pose integration failed with {status}")


def probes(initial, config, start, size):
    samples = (rig.Sample * size)()
    opposite = (rig.Sample * size)()
    quiet = (rig.Sample * size)()
    values = oracle.block(samples, "impulse", 3)
    mass = np.asarray(config.inertia)[:, None]
    for i in range(size):
        seed = start + i
        generator = np.random.default_rng(seed)
        samples[i] = initial
        q = oracle.block(samples, "wxyz", 4)[i]
        q *= generator.choice((-1., 1.), size=(20, 1))
        quiet[i] = samples[i]
        direction = generator.normal(size=(20, 3))
        axis = direction / np.linalg.norm(direction, axis=1)[:, None]
        values[i] = mass * axis * generator.uniform(.025, 3., size=(20, 1))
        opposite[i] = samples[i]
    oracle.block(opposite, "impulse", 3)[:] *= -1.
    return samples, opposite, quiet


def simulated(native, initial, config, samples, quiet):
    count = len(samples)
    result = (rig.Snapshot * count)()
    recovery = (rig.Snapshot * count)()
    for index, sample in enumerate(samples):
        handle = native.kpu_rig_create(config, initial)
        require(handle, "new rig missing")
        try:
            one(native, handle, sample, result[index])
            one(native, handle, quiet[index], recovery[index])
            require(result[index].tick == 1 and recovery[index].tick == 2, "invalid fresh timeline")
        finally:
            native.kpu_rig_release(handle)
    return result, recovery


def seeds(native, initial):
    evidence = []
    reversed_count = 0
    digest = hashlib.sha256()
    for start in range(1, 10001, 200):
        config = parameters((start - 1) // 2000)
        samples, opposite, quiet = probes(initial, config, start, 200)
        actual, recovered = simulated(native, initial, config, samples, quiet)
        negative, stopped = simulated(native, initial, config, opposite, quiet)
        for inputs, first, second in ((samples, actual, recovered), (opposite, negative, stopped)):
            evidence.append(oracle.inspect(inputs, first, first, config, sequence=False))
            evidence.append(oracle.inspect(quiet, second, first, config))
            digest.update(bytes(first))
            digest.update(bytes(second))
        reference = oracle.block(samples, "impulse", 3)
        reverted = oracle.block(negative, "applied", 3)
        reversed_count += int(np.count_nonzero(np.sum(reference * reverted, axis=-1) < 0))
    return dict(
        metrics=oracle.aggregate(evidence), seeds=10000, reversed_against_first=reversed_count,
        states_sha256=digest.hexdigest(),
    )


def rejected(native, initial):
    config = parameters()
    for field, value in (("angular_rate", 50.), ("damping_ratio", .24), ("angular_rate", math.nan)):
        bad = rig.Config.from_buffer_copy(config)
        setattr(bad, field, value)
        require(not native.kpu_rig_create(bad, initial), "invalid controller accepted")
    sample = rig.Sample.from_buffer_copy(initial)
    sample.impulse[0][1] = .001
    require(not native.kpu_rig_create(config, sample), "impulse accepted on binding")
    actor = native.kpu_rig_create(config, initial)
    require(actor, "neutral controller failed")
    frame = rig.Snapshot()
    ct.memset(ct.byref(frame), 0xab, ct.sizeof(frame))
    expected = bytes(frame)
    try:
        for key in ("impulse", "wxyz", "landmarks", "size", "speed"):
            invalid = rig.Sample.from_buffer_copy(initial)
            if key == "impulse":
                invalid.impulse[16][0] = math.nan
            if key == "wxyz":
                invalid.wxyz[3][:] = (0., 0., 0., 0.)
            if key == "landmarks":
                invalid.source.landmarks[4][:] = invalid.source.landmarks[0][:]
            if key == "speed":
                invalid.impulse[18][0] = 61. * config.inertia[18]
            status = native.kpu_rig_step(actor, invalid, frame, ct.sizeof(frame) - int(key == "size"))
            require(status < 0 and bytes(frame) == expected, "rejected pose published")
        one(native, actor, initial, frame)
        require(frame.tick == 1 and bytes(frame.driven) == bytes(initial.source), "non-atomic pose revision")
    finally:
        native.kpu_rig_release(actor)
    return dict(configuration=3, initial=1, steps=5)


def disturb(samples, config, seed):
    # 温和的有限矢量：每个脉冲只进入一个关节，在其后释放并观察恢复。
    values = oracle.block(samples, "impulse", 3)
    rng = np.random.default_rng(seed)
    for i in range(1, len(samples), 72):
        joint = int(rng.integers(20))
        direction = rng.normal(size=3)
        magnitude = config.inertia[joint] * rng.uniform(.35, 1.4)
        values[i, joint] = direction * (magnitude / np.linalg.norm(direction))


def stream(native, config, samples, timing=None):
    actor = native.kpu_rig_create(config, samples[0])
    require(actor, "initial pose invalid")
    states = (rig.Snapshot * len(samples))()
    states[0].driven = samples[0].source
    states[0].wxyz = samples[0].wxyz
    for item in states[0].offset:
        item[0] = 1.
    try:
        for i in range(1, len(samples)):
            one(native, actor, samples[i], states[i], timing)
            require(states[i].tick == i, "missing pose step")
        return states
    finally:
        native.kpu_rig_release(actor)


def compare(config, samples, states):
    count = len(samples) - 1
    inputs = segment(samples, 1, count)
    actual = segment(states, 1, count)
    previous = segment(states, 0, count)
    return oracle.inspect(inputs, actual, previous, config)


def settling(native, initial):
    profiles = []
    for index in range(5):
        config = parameters(index)
        samples = (rig.Sample * 1201)()
        for i in range(len(samples)):
            samples[i] = initial
        first, _, _ = probes(initial, config, 21001 + index, 1)
        samples[1] = first[0]
        states = stream(native, config, samples)
        energy = oracle.block(states, "energy", 1)
        ratio = float(np.max(energy[-1] / energy[1]))
        profiles.append(dict(rate=config.angular_rate, ratio=ratio, metrics=compare(config, samples, states)))
    return profiles
