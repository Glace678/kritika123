# 【模块职责】用独立 SO(3) 矩阵组合和能量差核对全部关节、父系力矩、相对角速度及保持长度的前向位置。
# 【上游入口与下游输出】接收姿态流与原生快照；真实动作和自有扰动分别输出残差、方向样本与耗散上界。
# 【线程模型与不变量】计算只在调用者拥有的临时数组进行。能量单调性仅对无外扰关节的相邻两时刻检查。
# 【安全修改指南（供人类与轻量 AI 阅读）】不得将虚拟惯性扰动改写成真实场景证据；不持久化身体关节的原始坐标。
import ctypes as ct
import math

import numpy as np
from scipy.spatial.transform import Rotation

from zenith_physics_capture import require
import zenith_physics_pose as rig


def block(data, field, width, count=20):
    offset = getattr(data._type_, field).offset
    stride = ct.sizeof(data._type_)
    shape = (len(data), count, width)
    strides = (stride, width * 8, 8)
    return np.ndarray(shape, np.float64, data, offset, strides)


def rotations(q):
    xyzw = np.roll(q, -1, axis=-1).reshape((-1, 4))
    return Rotation.from_quat(xyzw).as_matrix().reshape((-1, 20, 3, 3))


def angles(matrix):
    return Rotation.from_matrix(matrix.reshape((-1, 3, 3))).as_rotvec().reshape((-1, 20, 3))


def transpose(matrix):
    return np.swapaxes(matrix, -1, -2)


def parent(matrix):
    result = matrix[:, rig.PARENTS]
    result[:, 0] = np.eye(3)
    return result


def transform(matrix, v):
    return (matrix @ v[..., None])[..., 0]


def peak(value):
    if not value.size:
        return 0.
    return float(np.max(np.abs(value)))


def skeleton(samples, frames):
    target = rotations(block(samples, "wxyz", 4))
    actual = rotations(block(frames, "wxyz", 4))
    delta = rotations(block(frames, "offset", 4))
    parent_motion = parent(actual)
    correction = parent_motion @ transpose(parent(target))
    composed = parent_motion @ delta @ transpose(parent(target)) @ target
    source = block(samples, "source", 3)
    result = block(frames, "driven", 3)
    links = source - source[:, rig.PARENTS]
    moved = result - result[:, rig.PARENTS]
    expected = result[:, rig.PARENTS] + transform(correction, links)
    expected[:, 0] = source[:, 0]
    lengths = np.linalg.norm(links[:, 1:], axis=-1)
    observed = np.linalg.norm(moved[:, 1:], axis=-1)
    metrics = dict(
        length=peak(lengths - observed), position=peak(expected - result), orientation=peak(composed - actual),
        unit=peak(np.linalg.norm(block(frames, "wxyz", 4), axis=-1) - 1.),
    )
    return parent_motion, delta, metrics


def prior(frames, sequence):
    if sequence:
        velocity = block(frames, "relative", 3)
        rotation = rotations(block(frames, "offset", 4))
        energy = block(frames, "energy", 1)
        return velocity, rotation, energy
    count = len(frames)
    identity = np.broadcast_to(np.eye(3), (count, 20, 3, 3))
    return np.zeros((count, 20, 3)), identity, np.zeros((count, 20, 1))


def combine(metrics, key, value):
    require(math.isfinite(value), "nonfinite pose statistic")
    metrics[key] = max(metrics.get(key, 0.), value)


def direction(push, reconstructed, metrics):
    distance = np.linalg.norm(push, axis=-1)
    selected = distance > 1.e-12
    given = push[selected]
    recovered = reconstructed[selected]
    count = int(np.count_nonzero(selected))
    dots = np.sum(given * recovered, axis=-1)
    cross = np.linalg.norm(np.cross(given, recovered), axis=-1)
    error = np.arctan2(cross, dots)
    combine(metrics, "angle_rad", peak(error))
    metrics["impulses"] = count
    metrics["aligned"] = int(np.count_nonzero((dots > 0.) & (error < 1.e-10)))


def inspect(samples, frames, prior_frames, config, sequence=True):
    # samples、frames 和 prior_frames 可以是无拷贝分批索引；每一行都是独立、相邻的一次推进。
    basis, delta, metrics = skeleton(samples, frames)
    earlier, initial, previous_energy = prior(prior_frames, sequence)
    velocity = block(frames, "relative", 3)
    stored_energy = block(frames, "energy", 1)
    step = 1. / 240.
    inertia = np.asarray(config.inertia).reshape((1, 20, 1))
    rate2 = config.angular_rate ** 2
    damping = 2. * config.angular_rate * config.damping_ratio
    torque = inertia * (rate2 * angles(transpose(initial)) - damping * velocity)
    applied = transform(basis, inertia * (velocity - earlier) - step * torque)
    push = block(samples, "impulse", 3)
    direction(push, applied, metrics)
    combine(metrics, "moment", peak(push - applied))
    combine(metrics, "observed", peak(block(frames, "applied", 3) - applied))
    combine(metrics, "torque", peak(block(frames, "world_torque", 3) - transform(basis, torque)))
    integrated = angles(delta @ transpose(initial))
    combine(metrics, "integral", peak(integrated - velocity * step))
    speed2 = np.sum(velocity ** 2, axis=-1, keepdims=True)
    radians2 = np.sum(angles(delta) ** 2, axis=-1, keepdims=True)
    energy = .5 * inertia * (speed2 + rate2 * radians2)
    combine(metrics, "energy", peak(energy - stored_energy))
    restored = np.all(push == 0., axis=-1, keepdims=True)
    residual = energy - previous_energy + inertia * step * (damping - .5 * rate2 * step) * speed2
    combine(metrics, "gain", float(np.max(residual, where=restored, initial=0.)))
    metrics["unforced"] = int(np.count_nonzero(restored))
    metrics["joints"] = len(frames) * 20
    return metrics


def aggregate(rows):
    result = {}
    for row in rows:
        for key, value in row.items():
            if key in ("joints", "unforced", "impulses", "aligned"):
                result[key] = result.get(key, 0) + value
            else:
                combine(result, key, value)
    return result


def passed(row):
    match = row["aligned"] == row["impulses"] and row["impulses"] > 0
    complete = row["unforced"] + row["impulses"] == row["joints"]
    keys = ("position", "length", "orientation", "unit", "integral")
    keys += ("moment", "observed", "torque", "energy", "gain")
    return complete and match and max(row[key] for key in keys) < 1.e-10
