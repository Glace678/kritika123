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
    data = json.loads(raw)
    if not isinstance(data, dict) or data.keys() != {"format", "meshSha256", "bindSha256", "boneIds", "frames"}:
        raise ValueError("Author LOD pose format")
    if data["format"] != "zenith-author-lod-rigid-v1" or data["meshSha256"] != mesh or data["bindSha256"] != bind:
        raise ValueError("Author LOD pose does not bind to this mesh and rig")
    if not identities or data["boneIds"] != identities:
        raise ValueError("Author LOD pose joint order differs from original boneIds")
    values = np.asarray(data["frames"], dtype=np.float64)
    if values.ndim != 4 or values.shape[1:] != (len(identities), 4, 4) or not 2 <= len(values) <= 4:
        raise ValueError("Author LOD expects 2..4 frames of model-space 4x4 rigid transforms")
    if not np.isfinite(values).all() or np.max(abs(values[:, :, :3, 3])) > 10:
        raise ValueError("Author LOD pose translation outside preview range")
    return values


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


def restore_poses(models, frames):
    if not isinstance(frames, list) or not 2 <= len(frames) <= 4:
        raise ValueError("Author LOD derived pose count")
    return [one_restored_pose(models, frame) for frame in frames]


def restore_surface(model, row):
    if not isinstance(row, dict) or row.keys() != {"positions", "normals"}:
        raise ValueError("Author LOD pose geometry fields")
    points, normals = (np.asarray(row[key], dtype=np.float64) for key in ("positions", "normals"))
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
    return [restore_surface(model, row) for model, row in zip(models, frame, strict=True)]
