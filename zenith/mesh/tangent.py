"""【模块职责】以 UV 导数重建正交切线基，将焊接描边法线另外打包为切线空间 Oct16。
【上游入口与下游输出】离线编译器使用经验证的顶点、UV、分裂表面法线和物体空间描边向量。
【线程模型与不变量】保留左右手 UV 定向；不可恢复的 UV 基只标记，不虚构认证切线。
【安全修改指南（供人类与轻量 AI 阅读）】观察同一接缝两侧的反变换误差；默认查看器仍用共用物体码避免裂缝。
"""

import numpy as np

from .oct import decode, degrees, encode, unit


def tangent_sources(points, faces, uv):
    points = np.asarray(points, dtype=np.float64)
    uv = np.asarray(uv, dtype=np.float64)
    if not (np.isfinite(points).all() and np.isfinite(uv).all()):
        raise ValueError("Expected finite mesh coordinates and UV")
    triangles = points[faces]
    texture = uv[faces]
    first, second = triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
    u_axis, v_axis = texture[:, 1] - texture[:, 0], texture[:, 2] - texture[:, 0]
    determinant = u_axis[:, 0] * v_axis[:, 1] - u_axis[:, 1] * v_axis[:, 0]
    uv_scale = np.linalg.norm(u_axis, axis=1) * np.linalg.norm(v_axis, axis=1)
    good = np.abs(determinant) > np.maximum(1e-12, uv_scale * 1e-8)
    areas = np.linalg.norm(np.cross(first, second), axis=1)
    good &= areas > 1e-14
    sign = np.where(determinant >= 0.0, 1.0, -1.0)
    raw_t = (first * v_axis[:, 1:2] - second * u_axis[:, 1:2]) * sign[:, None]
    raw_b = (second * u_axis[:, :1] - first * v_axis[:, :1]) * sign[:, None]
    t_len = np.linalg.norm(raw_t, axis=1)
    b_len = np.linalg.norm(raw_b, axis=1)
    good &= (t_len > 1e-14) & (b_len > 1e-14)
    forward = (raw_t[good] / t_len[good, None]) * areas[good, None]
    upward = (raw_b[good] / b_len[good, None]) * areas[good, None]
    tangents = np.zeros_like(points)
    binormals = np.zeros_like(points)
    for corner in range(3):
        np.add.at(tangents, faces[good, corner], forward)
        np.add.at(binormals, faces[good, corner], upward)
    return tangents, binormals, good


def bake(surface, object_codes):
    positions = surface.positions
    normals = unit(surface.normals)
    direction = decode(object_codes)
    if direction.shape != positions.shape:
        raise ValueError("An outline code is needed per vertex")
    tangents, binormals, good_faces = tangent_sources(positions, surface.faces, surface.uv)
    t_norm = np.linalg.norm(tangents, axis=1)
    ortho = tangents - np.einsum("ij,ij->i", tangents, normals)[:, None] * normals
    good = np.linalg.norm(ortho, axis=1) > np.maximum(1e-12, t_norm * 1e-6)
    if not np.any(good):
        raise ValueError("No valid UV orientation")
    normal = normals[good]
    tangent = unit(ortho[good])
    tangent = unit(tangent - np.einsum("ij,ij->i", tangent, normal)[:, None] * normal)
    raw_bitangent = unit(np.cross(normal, tangent))
    orientation = np.einsum("ij,ij->i", raw_bitangent, binormals[good])
    dominant = np.abs(orientation) > 1e-12
    valid = np.flatnonzero(good)[dominant]
    if not len(valid):
        raise ValueError("No certified UV handedness")
    tangent = tangent[dominant]
    normal = normal[dominant]
    handedness = np.where(orientation[dominant] < 0.0, -1.0, 1.0)
    bitangent = raw_bitangent[dominant] * handedness[:, None]
    frame = np.stack((tangent, bitangent, normal), axis=1)
    target = direction[valid]
    projected = np.einsum("nij,nj->ni", frame, target)
    compact = encode(projected)
    decoded = np.einsum("nji,nj->ni", frame, decode(compact))
    errors = degrees(target, decoded)
    original_errors = np.max(np.abs(frame @ np.swapaxes(frame, 1, 2) - np.eye(3)), initial=0.0)
    codes = np.full((len(positions), 2), -32768, dtype="<i2")
    codes[valid] = compact
    tangents4 = np.zeros((len(positions), 4), dtype=np.float64)
    tangents4[valid, :3] = tangent
    tangents4[valid, 3] = handedness
    report = {"verticesMeasured": len(valid), "failedBasisVertices": len(positions) - len(valid),
              "uvDegenerateFaces": int(np.count_nonzero(~good_faces)),
              "tbnOrthogonalityError": float(original_errors), "maxReconstructionDegrees": float(np.max(errors)),
              "leftHandedMeasured": int(np.count_nonzero(handedness < 0.0))}
    return codes, tangents4, report
