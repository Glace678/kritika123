"""【模块职责】以 UV 导数重建正交切线基，将焊接描边法线另外打包为切线空间 Oct16。
【上游入口与下游输出】离线编译器使用经验证的顶点、UV、分裂表面法线和物体空间描边向量。
【线程模型与不变量】保留左右手 UV 定向；不可恢复的 UV 基只标记，不虚构认证切线。
【安全修改指南（供人类与轻量 AI 阅读）】观察同一接缝两侧的反变换误差；默认查看器仍用共用物体码避免裂缝。
"""

import numpy as np

from .oct import decode, degrees, encode, unit


def _validate_tangent_inputs(points, faces, uv):
    points = np.asarray(points, dtype=np.float64)
    uv = np.asarray(uv, dtype=np.float64)
    faces = np.asarray(faces)
    if not (np.isfinite(points).all() and np.isfinite(uv).all()):
        raise ValueError("Expected finite mesh coordinates and UV")
    if points.ndim != 2 or points.shape[1] != 3 or len(points) == 0:
        raise ValueError("Expected 2D mesh coordinates with shape (N, 3)")
    if uv.ndim != 2 or uv.shape != (len(points), 2):
        raise ValueError("Expected 2D UV coordinates matching mesh vertex count")
    if faces.ndim != 2 or faces.shape[1] != 3 or len(faces) == 0:
        raise ValueError("Expected non-empty indexed triangle faces with shape (F, 3)")
    if not np.issubdtype(faces.dtype, np.integer):
        raise ValueError("Expected integer triangle face indices")
    if faces.min() < 0 or faces.max() >= len(points):
        raise ValueError("Face index out of bounds for mesh vertices")
    return points, faces, uv


def _normalize_positions(points):
    with np.errstate(over="ignore", invalid="ignore"):
        center = 0.5 * points.min(axis=0) + 0.5 * points.max(axis=0)
        centered = points - center
        if not np.isfinite(centered).all():
            raise ValueError("Mesh coordinates overflow during normalization")
        span = float(np.max(np.abs(centered)))
        if span == 0.0:
            return None
        scaled = centered / span
    if not np.isfinite(scaled).all():
        raise ValueError("Mesh coordinates overflow during normalization")
    return scaled


def _tangent_sources_scaled(points, faces, uv):
    points, faces, uv = _validate_tangent_inputs(points, faces, uv)
    scaled = _normalize_positions(points)
    tangents = np.zeros_like(points)
    binormals = np.zeros_like(points)
    area_weights = np.zeros(len(points), dtype=np.float64)
    if scaled is None:
        return tangents, binormals, np.zeros(len(faces), dtype=bool), area_weights
    triangles = scaled[faces]
    texture = uv[faces]
    first, second = triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
    u_axis, v_axis = texture[:, 1] - texture[:, 0], texture[:, 2] - texture[:, 0]
    with np.errstate(over="ignore", invalid="ignore"):
        determinant = u_axis[:, 0] * v_axis[:, 1] - u_axis[:, 1] * v_axis[:, 0]
        uv_scale = np.linalg.norm(u_axis, axis=1) * np.linalg.norm(v_axis, axis=1)
        good = (
            np.isfinite(determinant)
            & np.isfinite(uv_scale)
            & (np.abs(determinant) > np.maximum(1e-12, uv_scale * 1e-8))
        )
        areas = np.linalg.norm(np.cross(first, second), axis=1)
        good &= np.isfinite(areas) & (areas > 1e-14)
        sign = np.where(determinant >= 0.0, 1.0, -1.0)
        raw_t = (first * v_axis[:, 1:2] - second * u_axis[:, 1:2]) * sign[:, None]
        raw_b = (second * u_axis[:, :1] - first * v_axis[:, :1]) * sign[:, None]
        t_len = np.linalg.norm(raw_t, axis=1)
        b_len = np.linalg.norm(raw_b, axis=1)
        good &= np.isfinite(t_len) & np.isfinite(b_len) & (t_len > 1e-14) & (b_len > 1e-14)
    if not np.any(good):
        return tangents, binormals, good, area_weights
    face_areas = areas[good]
    forward = (raw_t[good] / t_len[good, None]) * face_areas[:, None]
    upward = (raw_b[good] / b_len[good, None]) * face_areas[:, None]
    for corner in range(3):
        corners = faces[good, corner]
        np.add.at(tangents, corners, forward)
        np.add.at(binormals, corners, upward)
        np.add.at(area_weights, corners, face_areas)
    return tangents, binormals, good, area_weights


def tangent_sources(points, faces, uv):
    tangents, binormals, good, _ = _tangent_sources_scaled(points, faces, uv)
    return tangents, binormals, good


def bake(surface, object_codes):
    positions = surface.positions
    normals = unit(surface.normals)
    direction = decode(object_codes)
    if direction.shape != positions.shape:
        raise ValueError("An outline code is needed per vertex")
    tangents, binormals, good_faces, area_weights = _tangent_sources_scaled(
        positions, surface.faces, surface.uv
    )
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
    b_norm = np.linalg.norm(binormals[good], axis=1)
    min_handedness = np.maximum(1e-12, area_weights[good] * 1e-6)
    dominant = (np.abs(orientation) > min_handedness) & (b_norm > min_handedness)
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
    if not np.isfinite(tangents4).all():
        raise ValueError("Non-finite tangent basis output")
    report = {"verticesMeasured": len(valid), "failedBasisVertices": len(positions) - len(valid),
              "uvDegenerateFaces": int(np.count_nonzero(~good_faces)),
              "tbnOrthogonalityError": float(original_errors), "maxReconstructionDegrees": float(np.max(errors)),
              "leftHandedMeasured": int(np.count_nonzero(handedness < 0.0))}
    return codes, tangents4, report
