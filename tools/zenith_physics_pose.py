# 【模块职责】将关节等效惯量、身体标记和世界旋转连接到 240Hz 共旋回正，再供同一角色服饰求解。
# 【上游入口与下游输出】physics cloth 可选 response；原始动作驱动在本机只读提取选中骨架的正交旋转。
# 【线程模型与不变量】同一角色固定父序，姿态只在原生提交成功后更新，不用末帧补缺失的旋转。
# 【安全修改指南（供人类与轻量 AI 阅读）】只处理自有显示层和获准的关节，不推断真实角色的惯量或装备。
import ctypes as ct
import hashlib

from zenith_physics import integer, number, vector
from zenith_physics_cloth import Pose, Real, Triplet, Wide, Word


PARENTS = (-1, 0, 1, 2, 3, 4, 4, 6, 7, 8, 4, 10, 11, 12, 1, 14, 15, 1, 17, 18)
Quat = Real * 4
Joints = Triplet * 20
Rotations = Quat * 20


class Config(ct.Structure):
    _fields_ = [("inertia", Real * 20), ("angular_rate", Real), ("damping_ratio", Real)]


class Sample(ct.Structure):
    _fields_ = [("source", Pose), ("wxyz", Rotations), ("impulse", Joints)]


class Snapshot(ct.Structure):
    _fields_ = [
        ("tick", Wide), ("driven", Pose), ("wxyz", Rotations), ("offset", Rotations),
        ("relative", Joints), ("world_torque", Joints), ("applied", Joints), ("energy", Real * 20),
    ]


def setup(native):
    native.kpu_rig_create.argtypes = [ct.POINTER(Config), ct.POINTER(Sample)]
    native.kpu_rig_create.restype = ct.c_void_p
    native.kpu_rig_step.argtypes = [ct.c_void_p, ct.POINTER(Sample), ct.POINTER(Snapshot), Word]
    native.kpu_rig_step.restype = ct.c_int
    native.kpu_rig_release.argtypes = [ct.c_void_p]
    native.kpu_rig_release.restype = None


def source(path, owner, row, skeleton):
    import numpy as np
    from scipy.spatial.transform import Rotation
    from zenith_physics_capture import LANDMARKS, capture, payload, require

    names, world, meta = capture(payload(path.parent, row), skeleton, 240)
    order = [names.index("Bip01 " + name) for name in LANDMARKS]
    parents = skeleton[2]
    for index, bone in enumerate(order):
        parent = parents[bone]
        if PARENTS[index] < 0:
            require(parent not in order, "root misbound")
        else:
            require(parent == order[PARENTS[index]], "unexpected skeleton chain")
    matrices = world[:, order]
    basis = matrices[:, :, :3, :3]
    left, scales, right = np.linalg.svd(basis)
    nearest = left @ right
    require(np.linalg.det(nearest).min() > .999999 and scales.min() > 1.e-6, "invalid joint polar factor")
    rotation = Rotation.from_matrix(nearest.reshape((-1, 3, 3)))
    data = np.zeros((len(matrices), 204), dtype=np.float64)
    data[:, :60] = matrices[:, :, :3, 3].reshape((-1, 60))
    data[:, 64:144] = np.roll(rotation.as_quat(), 1, axis=1).reshape((-1, 80))
    require(ct.sizeof(Sample) == data.shape[1] * 8, "unexpected rig ABI")
    meta.update(owner=owner, sha256=row["sha256"], min_scale=float(scales.min()), max_scale=float(scales.max()))
    return (Sample * len(matrices)).from_buffer_copy(data), meta


def input_pose(item, marker):
    rotations = item["wxyz"]
    if len(rotations) != 20:
        raise ValueError("expected twenty orientations")
    world = Rotations(*(vector(q, 4) for q in rotations))
    result = Sample(marker, world, Joints())
    assigned = set()
    for entry in item.get("impulses", []):
        index = integer(entry["joint"], 0, 19)
        if index in assigned:
            raise ValueError("duplicate joint input")
        result.impulse[index] = vector(entry["world"], 3)
        assigned.add(index)
    return result


def drive(native, poses, data):
    setup(native)
    raw = data["response"]
    config = Config(vector(raw["inertia"], 20), number(raw["angular_rate"]), number(raw["damping_ratio"]))
    initial = input_pose(data["poses"][0], poses[0])
    actor = native.kpu_rig_create(config, initial)
    if not actor:
        raise ValueError("rig binding failed")
    adjusted = (Pose * len(poses))()
    adjusted[0] = poses[0]
    trace = hashlib.sha256()
    state = Snapshot()
    try:
        for tick in range(1, len(poses)):
            sample = input_pose(data["poses"][tick], poses[tick])
            status = native.kpu_rig_step(actor, sample, state, ct.sizeof(state))
            if status != 1 or state.tick != tick:
                raise ValueError(f"rig rejected tick {tick} with status {status}")
            adjusted[tick] = state.driven
            trace.update(bytes(state))
        info = dict(
            ticks=state.tick, sha256=trace.hexdigest(), energy=list(state.energy),
            wxyz=[list(q) for q in state.wxyz], landmarks=[list(point) for point in state.driven.landmarks],
        )
        return adjusted, info
    finally:
        native.kpu_rig_release(actor)
