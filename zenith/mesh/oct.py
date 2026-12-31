"""【模块职责】将单位法线映射为双 16 位八面体码，并为 UV/法线重复顶点烘焙角权重外扩方向。
【上游入口与下游输出】模型查看器与离线编译器传入三角面、位置；输出 2×SNORM16 和独立焊接诊断。
【线程模型与不变量】纯数组操作；相同位置的同一外扩方向只编码一次，不替代原表面着色法线。
【安全修改指南（供人类与轻量 AI 阅读）】若改坐标轴、舍入或通道位宽，复跑 zenith_mesh_verify.py。
"""

import numpy as np

MAX_CODE = 32767


def unit(vectors):
    vectors = np.asarray(vectors, dtype=np.float64)
    if vectors.shape[-1:] != (3,) or not np.isfinite(vectors).all():
        raise ValueError("Expected finite 3D directions")
    scale = np.max(np.abs(vectors), axis=-1, keepdims=True)
    if np.any(scale == 0):
        raise ValueError("The zero vector has no direction")
    scaled = vectors / scale
    return scaled / np.linalg.norm(scaled, axis=-1, keepdims=True)


def sign_positive_zero(values):
    return np.where(values < 0.0, -1.0, 1.0)


def encode(vectors):
    directions = unit(vectors)
    projected = directions[..., :2] / np.sum(np.abs(directions), axis=-1, keepdims=True)
    outer = (1.0 - np.abs(projected[..., ::-1])) * sign_positive_zero(projected)
    folded = np.where(directions[..., 2:3] < 0, outer, projected)
    return np.rint(np.clip(folded, -1.0, 1.0) * MAX_CODE).astype("<i2")


def decode(codes):
    units = np.asarray(codes)
    if units.shape[-1:] != (2,) or not np.issubdtype(units.dtype, np.integer):
        raise ValueError("Octahedral codes require signed integer pairs")
    if np.any(units < -MAX_CODE) or np.any(units > MAX_CODE):
        raise ValueError("The SNORM16 sentinel is not a direction")
    xy = units.astype(np.float64) / MAX_CODE
    height = 1.0 - np.sum(np.abs(xy), axis=-1, keepdims=True)
    corrected = xy - np.maximum(-height, 0.0) * sign_positive_zero(xy)
    return unit(np.concatenate((corrected, height), axis=-1))


def degrees(first, second):
    first, second = unit(first), unit(second)
    cosine = (first * second).sum(axis=-1)
    sine = np.linalg.norm(np.cross(first, second), axis=-1)
    return np.degrees(np.arctan2(sine, cosine))


def triangle_directions(positions, faces):
    points = positions[faces]
    first = points[:, 1] - points[:, 0]
    second = points[:, 2] - points[:, 0]
    scale = np.maximum(np.max(np.abs(first), axis=1), np.max(np.abs(second), axis=1))
    area = np.zeros(first.shape, dtype=np.float64)
    nonzero = (scale > 0.0) & np.isfinite(scale)
    if np.any(nonzero):
        divisor = scale[nonzero, None]
        area[nonzero] = np.cross(first[nonzero] / divisor, second[nonzero] / divisor)
    good = np.linalg.norm(area, axis=1) > 0.0
    return points, area, good


def outline(positions, faces, normals=None):
    points = np.asarray(positions, dtype=np.float64)
    faces = np.asarray(faces)
    if points.ndim != 2 or points.shape[1:] != (3,) or not np.isfinite(points).all():
        raise ValueError("Invalid mesh coordinates")
    if faces.ndim != 2 or faces.shape[1:] != (3,) or len(faces) == 0:
        raise ValueError("Expected indexed triangles")
    if not np.issubdtype(faces.dtype, np.integer) or faces.min() < 0 or faces.max() >= len(points):
        raise ValueError("Face references a missing vertex")
    vertices, groups, counts = np.unique(points, axis=0, return_inverse=True, return_counts=True)
    groups = groups.ravel()
    triangles, areas, good = triangle_directions(points, faces)
    if not np.any(good):
        raise ValueError("No nondegenerate triangles for outline")
    normal = unit(areas[good])
    totals = angle_weighted(triangles[good], groups[faces[good]], normal, len(vertices))
    invalid = np.linalg.norm(totals, axis=1) <= 1e-12
    if np.any(invalid):
        fill_missing(totals, invalid, groups, normals)
    direction = unit(totals)
    codes = encode(direction)[groups]
    report = {"vertices": len(points), "clusters": len(vertices), "duplicates": int(sum(counts - 1)),
              "degenerateFaces": int(sum(~good)), "normalFallbackClusters": int(sum(invalid)),
              "unit": "2xSNORM16_object_space", "weld": "exact_position",
              "maxDegrees": float(np.max(degrees(direction, decode(encode(direction)))))}
    return codes, report


def angle_weighted(triangles, groups, normal, count):
    totals = np.zeros((count, 3), dtype=np.float64)
    for corner in range(3):
        left = unit(triangles[:, (corner + 1) % 3] - triangles[:, corner])
        right = unit(triangles[:, (corner + 2) % 3] - triangles[:, corner])
        sine = np.linalg.norm(np.cross(left, right), axis=1)
        cosine = (left * right).sum(axis=1)
        angle = np.arctan2(sine, cosine)
        np.add.at(totals, groups[:, corner], normal * angle[:, None])
    return totals


def fill_missing(totals, invalid, groups, normals):
    if normals is None or np.shape(normals) != (len(groups), 3):
        raise ValueError("Unresolved isolated or canceling outline cluster")
    reference = unit(normals)
    aggregate = np.zeros_like(totals)
    np.add.at(aggregate, groups, reference)
    if np.any(np.linalg.norm(aggregate[invalid], axis=1) <= 1e-12):
        raise ValueError("A welded orientation is ambiguous")
    totals[invalid] = aggregate[invalid]
