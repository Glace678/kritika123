"""【模块职责】以四档精确原骨权和明确作者刚性矩阵生成绑定姿势序列。
【上游入口与下游输出】读取已核网格/绑定 SHA 的作者数据；输出只读预览位置与法线。
【线程模型与不变量】每个档位使用自身保留权重，LOD不重采样或猜测任一骨 ID。
【安全修改指南】只支持离线作者刚体，不把预烘焙坐标变为联网角色或原版动画。
"""
from dataclasses import replace
import json

import numpy as np

from .native import Surface


def authored_transforms(raw, mesh, bind, identities):
    try:
        data = json.loads(raw)
    except (TypeError, ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise ValueError("Invalid author LOD pose JSON") from exc
    fields = {"format", "meshSha256", "bindSha256", "boneIds", "frames"}
    if not isinstance(data, dict) or data.keys() - {"timesMs", "jointAngleLimitsDegrees"} != fields:
        raise ValueError("Author LOD pose format")
    kind = "zenith-author-lod-rigid-v1"
    if "timesMs" in data:
        kind = "zenith-author-lod-timed-rigid-v1"
    if data["format"] != kind or data["meshSha256"] != mesh or data["bindSha256"] != bind:
        raise ValueError("Author LOD pose does not bind to this mesh and rig")
    if not identities or data["boneIds"] != identities:
        raise ValueError("Author LOD pose joint order differs from original boneIds")
    try:
        values = np.asarray(data["frames"], dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError("Author LOD expects numeric 4x4 rigid transforms") from exc
    if values.ndim != 4 or values.shape[1:] != (len(identities), 4, 4) or not 2 <= len(values) <= 4:
        raise ValueError("Author LOD expects 2..4 frames of model-space 4x4 rigid transforms")
    if not np.isfinite(values).all() or np.max(abs(values[:, :, :3, 3])) > 10:
        raise ValueError("Author LOD pose translation outside preview range")
    if "jointAngleLimitsDegrees" in data:
        verify_joint_limits(values, identities, data["jointAngleLimitsDegrees"], "timesMs" in data)
    elif "timesMs" not in data:
        from .dqs import rigid_palette

        for joint in range(values.shape[1]):
            rigid_palette(values[:, joint])
    if "timesMs" not in data:
        return values, None
    timings = data["timesMs"]
    if not is_clock(timings, 2, 4) or len(timings) != len(values):
        raise ValueError("Author timing needs exact increasing milliseconds for each input pose")
    return tween_transforms(values, timings)


def verify_joint_limits(values, identities, limits, timed):
    from .dqs import rigid_palette

    if not isinstance(limits, list) or len(limits) != len(identities):
        raise ValueError("Provide one joint rotation limit per original boneId")
    if any(type(limit) not in (int, float) or not 0 <= limit <= 180 for limit in limits):
        raise ValueError("Author joint rotation limits must be finite degrees in 0..180")
    for index, (bone, limit) in enumerate(zip(identities, limits, strict=True)):
        quaternions, _, _ = rigid_palette(values[:, index])
        widest = excursion_degrees(quaternions, timed)
        if widest > limit + 1.e-8:
            raise ValueError(f"Author boneId {bone}: rotation excursion {widest:.6g} exceeds {limit:g} degrees")


def excursion_degrees(quaternions, timed):
    scalar = quaternions[:, 3]
    vector_length = np.linalg.norm(quaternions[:, :3], axis=1)
    widest = float(np.rad2deg(2. * np.max(np.arctan2(vector_length, abs(scalar)))))
    if not timed:
        return widest
    adjacent = np.sum(quaternions[:-1] * quaternions[1:], axis=1)
    aligned_next = scalar[1:] * np.where(adjacent < 0, -1., 1.)
    # The shortest spherical arc has nonnegative coefficients whose sum is >= 1.
    # Same-sign scalars cannot approach zero beyond their endpoint minimum; opposite signs cross zero.
    if np.any(scalar[:-1] * aligned_next <= 0.):
        return 180.
    return widest


def is_clock(times, minimum, maximum):
    return (isinstance(times, list) and minimum <= len(times) <= maximum
            and all(type(ms) is int for ms in times) and times[0] == 0
            and 100 <= times[-1] <= 1200 and all(x < y for x, y in zip(times, times[1:])))


def tween_transforms(matrices, timings):
    from scipy.spatial.transform import Rotation, Slerp

    from .dqs import rigid_palette

    times = sorted(set(timings) | set(range(0, timings[-1], 50)))
    output = np.broadcast_to(np.eye(4), (len(times), matrices.shape[1], 4, 4)).copy()
    for joint in range(matrices.shape[1]):
        original = matrices[:, joint]
        orientations, _, _ = rigid_palette(original)
        if np.any(abs(np.sum(orientations[:-1] * orientations[1:], axis=1)) <= 1.e-6):
            raise ValueError("Ambiguous half-turn author pose; explicitly add an intermediate key")
        output[:, joint, :3, :3] = Slerp(timings, Rotation.from_quat(orientations))(times).as_matrix()
        for axis in range(3):
            output[:, joint, axis, 3] = np.interp(times, timings, original[:, axis, 3])
    for index, time in enumerate(timings):
        output[times.index(time)] = matrices[index]
    return output, times


def bake_poses(levels, transforms):
    from .dqs import deform

    subjects = []
    for _, data, _ in levels:
        faces = data["indices"]
        bones = np.arange(len(data["boneIds"]), dtype=np.int64)
        subject = Surface("author", "", data["positions"], data["normals"], faces, data["uv"],
                          data["skinWeights"], bones, np.zeros(len(faces)), True)
        subjects.append(subject)
    return [one_pose(subjects, frame, deform) for frame in transforms]


def pose_arrays(model):
    return dict(positions=model.positions.tolist(), normals=model.normals.tolist())


def restore_poses(models, frames, timed=False):
    maximum = 28 if timed else 4
    if not isinstance(frames, list) or not 2 <= len(frames) <= maximum:
        raise ValueError("Author LOD derived pose count")
    return [one_restored_pose(models, frame) for frame in frames]


def restore_surface(model, row):
    if not isinstance(row, dict) or row.keys() != {"positions", "normals"}:
        raise ValueError("Author LOD pose geometry fields")
    try:
        points = np.asarray(row["positions"], dtype=np.float64)
        normals = np.asarray(row["normals"], dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError("Author LOD pose geometry must be numeric arrays") from exc
    if points.shape != model.positions.shape or normals.shape != points.shape:
        raise ValueError("Pose must preserve LOD vertex indexing")
    if not np.isfinite(points).all() or np.max(abs(points - model.positions)) > 200_010:
        raise ValueError("Nonfinite or excessive pose coordinates")
    if not np.isfinite(normals).all() or not np.allclose(np.linalg.norm(normals, axis=1), 1., rtol=0, atol=1.e-5):
        raise ValueError("Author LOD pose normals are not unit vectors")
    return replace(model, positions=points, normals=normals)


def one_pose(subjects, frame, deform):
    return [pose_arrays(deform(subject, frame)[0]) for subject in subjects]


def one_restored_pose(models, frame):
    if not isinstance(frame, list) or len(frame) != len(models):
        raise ValueError("Author LOD pose frame must match LOD level count")
    return [restore_surface(model, row) for model, row in zip(models, frame, strict=True)]
