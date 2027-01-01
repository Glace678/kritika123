"""【模块职责】用原面网格的连接分量分离镜像复用 UV 的两片主要皮肤图，不修改原坐标。
【上游入口与下游输出】读取实际面部位置、索引、UV 和法线；返回两图的逐方向 SDF 真值及范围摘要。
【线程模型与不变量】不把其它附属 UV 图或单面扫描称作完整角色；逐独立图拒绝冲突像素。
【安全修改指南（供人类与轻量 AI 阅读）】禁止按任意深度覆盖冲突图；改变分组须重新证明两图的镜像几何。
"""

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree
from scipy.spatial.distance import cdist

from .rig import require

EXACT_ASSIGNMENT_LIMIT = 2048


def topology_charts(surface):
    indices = surface.faces
    first, second = indices.ravel(), np.roll(indices, -1, axis=1).ravel()
    graph = coo_matrix((np.ones(len(first)), (first, second)), shape=(len(surface.positions),) * 2)
    total, per_vertex = connected_components(graph, directed=False)
    face_charts = per_vertex[indices]
    require(np.all(face_charts == face_charts[:, :1]), "Triangle spans incompatible topology charts")
    return int(total), per_vertex, face_charts[:, 0]


def opposite_sides(positions, group_a, group_b):
    a, b = positions[group_a], positions[group_b]
    require(len(a) == len(b) and len(a) > 0, "Paired charts must have equal non-empty sizes")
    require(np.isfinite(a).all() and np.isfinite(b).all(), "Expected finite positions")
    span = float(np.linalg.norm(np.ptp(positions, axis=0)))
    require(np.isfinite(span) and span > 0.0, "Degenerate mesh span")
    epsilon = span * 1e-5
    require(a[:, 0].max() <= epsilon and b[:, 0].min() >= -epsilon, "Charts cross declared mirror plane")
    require(a[:, 0].min() < -epsilon and b[:, 0].max() > epsilon, "No clearly opposed sides")
    mirrored = a * np.asarray([-1.0, 1.0, 1.0])
    if len(a) <= EXACT_ASSIGNMENT_LIMIT:
        costs = cdist(mirrored, b)
        row_index, column_index = linear_sum_assignment(costs)
        error = float(costs[row_index, column_index].max())
    else:
        distances, column_index = cKDTree(b).query(mirrored, k=1)
        row_index = np.arange(len(a), dtype=np.intp)
        column_index = np.asarray(column_index, dtype=np.intp)
        require(len(np.unique(column_index)) == len(a), "Paired charts do not form a one-to-one mirror match")
        error = float(np.max(distances))
    require(np.isfinite(error) and error <= .03 * span, "Paired charts do not pass the mirror check")
    return row_index, column_index, error, span


def primary_pair(surface):
    require(np.isfinite(surface.positions).all() and np.isfinite(surface.uv).all(), "Expected finite positions and UV")
    total, per_vertex, per_face = topology_charts(surface)
    sizes = np.bincount(per_vertex)
    by_size = np.argsort(-sizes, kind="stable")
    require(total >= 3 and sizes[by_size[0]] == sizes[by_size[1]], "No pair of equal dominant charts")
    require(sizes[by_size[1]] >= sizes[by_size[2]] * 2, "Primary charts are ambiguous")
    groups = [np.flatnonzero(per_vertex == index) for index in by_size[:2]]
    direction = np.asarray([surface.positions[index, 0].mean() for index in groups])
    sequence = np.argsort(direction)
    a, b = [groups[index] for index in sequence]
    left, right, error, span = opposite_sides(surface.positions, a, b)
    output = [surface.faces[per_face == by_size[index]] for index in sequence]
    uv_error = float(np.abs(surface.uv[a[left]] - surface.uv[b[right]]).max())
    report = {"allTopologicalCharts": total, "verticesOnPrimaryCharts": [len(a), len(b)],
              "primaryChartTriangles": [len(group) for group in output], "symmetryPlane": "rest mesh x=0",
              "matchedVertices": len(left), "maxMirrorErrorSourceUnits": error,
              "maxMirrorRelativeToSpan": error / span, "maxPairedUvDelta": uv_error,
              "facesOutsidePrimaryCharts": len(surface.faces) - sum(map(len, output))}
    return output, report
