"""【模块职责】为已验证的原生刚性骨骼矩阵提供半球对齐、单位对偶四元数蒙皮。
【上游入口与下游输出】输入已校验的列变换和最多四权重的离线 Surface，返回姿势和数值残差。
【线程模型与不变量】不把缩放或反射偷偷变成刚体；非法骨骼应拒绝，不改变原文件或线上蒙皮。
【安全修改指南（供人类与轻量 AI 阅读）】每次改符号、乘法或单位化须复验一骨、异号与 160° 扭转。
"""

from dataclasses import replace
import numpy as np
from scipy.spatial.transform import Rotation

from .oct import unit

ORTHOGONAL_LIMIT = 2e-5


def mul(left, right):
    a, aw = left[..., :3], left[..., 3:4]
    b, bw = right[..., :3], right[..., 3:4]
    vector = aw * b + bw * a + np.cross(a, b)
    scalar = aw * bw - np.sum(a * b, axis=-1, keepdims=True)
    return np.concatenate((vector, scalar), axis=-1)


def conjugate(values):
    return values * np.asarray((-1., -1., -1., 1.))


def rigid_palette(transform):
    if transform.ndim != 3 or transform.shape[1:] != (4, 4) or not np.isfinite(transform).all():
        raise ValueError("DQS needs finite model-space transformation rows")
    if not np.allclose(transform[:, 3], [0, 0, 0, 1], rtol=0, atol=1e-6):
        raise ValueError("DQS rejects nonaffine transforms")
    left, scale, right = np.linalg.svd(transform[:, :3, :3])
    matrix = left @ right
    deviation = float(np.max(np.abs(scale - 1.0)))
    if deviation > ORTHOGONAL_LIMIT or np.any(np.linalg.det(matrix) <= 0.0):
        raise ValueError("A nonrigid transform cannot be silently projected to DQS")
    real = Rotation.from_matrix(matrix).as_quat()
    translation = np.pad(transform[:, :3, 3], ((0, 0), (0, 1)))
    dual = mul(0.5 * translation, real)
    if not np.isfinite(real).all() or not np.isfinite(dual).all():
        raise ValueError("DQS produced nonfinite dual quaternion palette")
    return real, dual, deviation


def weighted_rotation(weights, real, dual):
    if weights.ndim != 2 or real.shape != dual.shape or len(real) != weights.shape[1]:
        raise ValueError("Inconsistent dual palette")
    if not np.isfinite(weights).all() or np.any(weights < 0):
        raise ValueError("Expected nonnegative finite weights")
    if not np.isfinite(real).all() or not np.isfinite(dual).all():
        raise ValueError("Expected finite dual quaternion palette")
    if np.any(np.count_nonzero(weights, axis=1) > 4) or not np.allclose(weights.sum(axis=1), 1.0):
        raise ValueError("At most four unit-sum weights per vertex")
    strongest = real[np.argmax(weights, axis=1)]
    hemisphere = np.where(strongest @ real.T < 0.0, -1.0, 1.0)
    signed = weights * hemisphere
    present = signed @ real
    scale = np.linalg.norm(present, axis=1, keepdims=True)
    if not np.isfinite(scale).all() or np.any(scale <= 1e-12):
        raise ValueError("Degenerate weighted quaternion")
    real_result = present / scale
    dual_result = (signed @ dual) / scale
    dual_result -= np.sum(real_result * dual_result, axis=1, keepdims=True) * real_result
    if not np.isfinite(real_result).all() or not np.isfinite(dual_result).all():
        raise ValueError("Nonfinite weighted dual quaternion")
    return real_result, dual_result


def rotate(points, orientation):
    cross = 2.0 * np.cross(orientation[:, :3], points)
    return points + orientation[:, 3:4] * cross + np.cross(orientation[:, :3], cross)


def deform(surface, transforms):
    if (
        not surface.has_skin
        or not len(surface.bones)
        or surface.bones.min() < 0
        or surface.bones.max() >= len(transforms)
    ):
        raise ValueError("Skin-compatible native transform required")
    if not np.isfinite(surface.positions).all():
        raise ValueError("Expected finite mesh positions")
    real, dual, deviation = rigid_palette(transforms[surface.bones])
    orientation, translation = weighted_rotation(surface.weights, real, dual)
    transfer = 2.0 * mul(translation, conjugate(orientation))[:, :3]
    positions = rotate(surface.positions, orientation) + transfer
    normals = unit(rotate(surface.normals, orientation))
    checks = {"maxBoundMatrixScaleDeviation": deviation,
              "maxDualOrthogonalityError": float(np.max(np.abs(np.sum(orientation * translation, axis=1)))),
              "maxQuaternionUnitError": float(np.max(np.abs(np.linalg.norm(orientation, axis=1) - 1.0)))}
    if (
        not np.isfinite(positions).all()
        or not np.isfinite(normals).all()
        or not all(np.isfinite(value) for value in checks.values())
    ):
        raise ValueError("DQS deformation produced nonfinite output")
    return replace(surface, positions=positions, normals=normals), checks
