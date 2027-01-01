"""【模块职责】使用位置、法线、UV 构建 9×9 齐次二次型，并分级简化带骨骼网格。
【上游入口与下游输出】接入 P9 半边、几何采样和序列化守卫；新打分决定边收缩，返回四级实际达到的面数。
【线程模型与不变量】每次提交前验证 3D/UV 朝向、拓扑；钉扎 UV、材质及锐边端点不被删除或移动。
【安全修改指南（供人类与轻量 AI 阅读）】不可为了达到 12% 放宽任何守卫；改属性尺度后复跑正反例。
"""

from collections import defaultdict

import numpy as np
from p10_assets_topology import split_bowties, triangle_normals
from p9_qem import Placement, QEM

from .oct import unit

ATTRIBUTE_NORMAL = .20
ATTRIBUTE_UV = .35
LOCK_WEIGHT = 100_000.0
CREASE_DEGREES = 52.0
UV_SAFE_LIMIT = 1e6
QR_RANK_TOLERANCE = 1e-12


def plane_quadrics(points):
    points = np.asarray(points, dtype=np.float64)
    if points.ndim != 3 or points.shape[1:] != (3, 8) or not np.isfinite(points).all():
        raise ValueError("Expected finite (N, 3, 8) 8D triangles")
    if len(points) == 0:
        return np.zeros((0, 9, 9), dtype=np.float64)
    tangent = np.moveaxis(points[:, 1:] - points[:, :1], 1, 2)
    if not np.isfinite(tangent).all():
        raise ValueError("Non-finite 8D triangle tangent")
    max_tangent_norm = np.max(np.linalg.norm(tangent, axis=1), axis=1)
    if not np.isfinite(max_tangent_norm).all() or np.any(max_tangent_norm <= 0.0):
        raise ValueError("Degenerate 8D triangle")
    basis, upper = np.linalg.qr(tangent, mode="reduced")
    if not (np.isfinite(basis).all() and np.isfinite(upper).all()):
        raise ValueError("Non-finite QR decomposition for 8D triangle")
    threshold = max_tangent_norm * QR_RANK_TOLERANCE
    diag0 = np.abs(upper[:, 0, 0])
    diag1 = np.abs(upper[:, 1, 1])
    if np.any((diag0 <= 0.0) | (diag1 <= 0.0) | (diag0 <= threshold) | (diag1 <= threshold)):
        raise ValueError("Rank-deficient 8D triangle")
    planes = np.eye(8) - basis @ np.swapaxes(basis, 1, 2)
    matrices = homogeneous(planes, points[:, 0])
    if not np.isfinite(matrices).all():
        raise ValueError("Non-finite 8D plane quadrics")
    return matrices


def homogeneous(projector, start):
    count = len(projector)
    matrices = np.zeros((count, 9, 9), dtype=np.float64)
    matrices[:, :8, :8] = projector
    linear = -np.einsum("nij,nj->ni", projector, start)
    matrices[:, :8, 8] = linear
    matrices[:, 8, :8] = linear
    matrices[:, 8, 8] = -np.einsum("ni,ni->n", linear, start)
    return matrices


def crease_edges(points, geometry):
    faces = np.asarray(geometry.faces, dtype=np.int64)
    normals = unit(triangle_normals(points[faces]))
    threshold = np.cos(np.radians(CREASE_DEGREES))
    result = set()
    for edge, index in geometry.edges.items():
        here = geometry.halfedges[index]
        if here.twin >= 0:
            other = geometry.halfedges[here.twin]
            if np.dot(normals[here.face], normals[other.face]) < threshold:
                result.add(edge)
    return result


class QEM8(QEM):
    def __init__(self, mesh, normals, materials=None, protected=None, shape_guard=True):
        super().__init__(mesh, materials, enforce_phase9_budgets=shape_guard)
        normals_array = np.asarray(normals, dtype=np.float64)
        if normals_array.ndim != 2 or normals_array.shape != (len(mesh[0]), 3):
            raise ValueError("Expected per-vertex 3D normals")
        normals = unit(normals_array)
        ids = np.arange(len(mesh[0]), dtype=np.int64)[:, None]
        indexed, _ = split_bowties((mesh[0], mesh[1], mesh[2], ids))
        source_ids = indexed[3].ravel()
        if len(source_ids) != len(self.positions) or not np.array_equal(indexed[1], self.faces):
            raise ValueError("Unresolved chart wedge order")
        self.normals = normals[source_ids].copy()
        self._init_uv_scaling()
        self.embedding = np.concatenate((self.positions, self.normals * ATTRIBUTE_NORMAL,
                                         self._embed_uv(self.texture_uv)), axis=1)
        self.crease = crease_edges(self.positions, self.geometry)
        self.lock_edges = set(self.features) | self.crease
        self.locked = set().union(*self.lock_edges)
        self.groups_to_wedges = defaultdict(list)
        for wedge, group in enumerate(self.groups):
            self.groups_to_wedges[int(group)].append(wedge)
        self.locked.update(group for group, vertices in self.groups_to_wedges.items() if len(vertices) > 1)
        if protected is not None:
            mask = np.asarray(protected, dtype=bool)
            if mask.shape != (len(mesh[0]),):
                raise ValueError("Expected per-vertex protected-feature mask")
            self.locked.update(self.groups[mask[source_ids]].tolist())
        self.original_feature_points = self.world[sorted(self.locked)].copy()
        self.quadrics8 = self.construction()

    def _init_uv_scaling(self):
        if not np.isfinite(self.texture_uv).all():
            raise ValueError("UV coordinates must be finite")
        if float(np.max(np.abs(self.texture_uv))) <= UV_SAFE_LIMIT:
            self.uv_origin = np.zeros(2, dtype=np.float64)
            self.uv_scale = 1.0
            return
        uv_min = np.min(self.texture_uv, axis=0)
        uv_max = np.max(self.texture_uv, axis=0)
        span_vec = uv_max - uv_min
        if np.isfinite(span_vec).all():
            self.uv_origin = uv_min.astype(np.float64, copy=True)
            uv_span = float(np.hypot(span_vec[0], span_vec[1]))
        else:
            self.uv_origin = (0.5 * uv_min + 0.5 * uv_max).astype(np.float64, copy=True)
            uv_span = float(np.max(np.abs(uv_max - self.uv_origin)))
        if np.isfinite(uv_span) and uv_span > 0.0:
            self.uv_scale = uv_span
        else:
            self.uv_scale = 1.0

    def _embed_uv(self, uv):
        if self.uv_scale == 1.0 and not np.any(self.uv_origin):
            return uv * ATTRIBUTE_UV
        return ((uv - self.uv_origin) / self.uv_scale) * ATTRIBUTE_UV

    def construction(self):
        triangles = self.embedding[self.faces]
        matrices = plane_quadrics(triangles)
        areas = np.linalg.norm(triangle_normals(self.positions[self.faces]), axis=1) * .5
        weights = matrices * areas[:, None, None]
        quadrics = np.zeros((len(self.positions), 9, 9))
        for corner in range(3):
            np.add.at(quadrics, self.groups[self.faces[:, corner]], weights)
        if self.lock_edges:
            edges = np.asarray(sorted(self.lock_edges), dtype=np.int64)
            first, second = self.embedding[edges[:, 0]], self.embedding[edges[:, 1]]
            delta = second - first
            length = np.linalg.norm(delta, axis=1)
            if not np.isfinite(length).all() or np.any(length <= 0.0):
                raise ValueError("Degenerate or non-finite locked edge")
            tangent = delta / length[:, None]
            projector = np.eye(8) - tangent[:, :, None] * tangent[:, None, :]
            constraints = homogeneous(projector, first) * (LOCK_WEIGHT * length[:, None, None]**2)
            for column in range(2):
                np.add.at(quadrics, edges[:, column], constraints)
        if not np.isfinite(quadrics).all():
            raise ValueError("Non-finite 8D quadrics")
        return quadrics

    def candidates(self):
        pool = [self.direct(edge) for edge in sorted(self.geometry.edges)]
        choices = np.asarray([choice for choice in pool if choice is not None], dtype=np.int64)
        if not len(choices):
            return []
        source, destination = choices.T
        left, right = self.embedding[source], self.embedding[destination]
        segment = right - left
        summed = self.quadrics8[source] + self.quadrics8[destination]
        full_left = np.pad(left, ((0, 0), (0, 1)), constant_values=1.0)
        full_delta = np.pad(segment, ((0, 0), (0, 1)))
        linear = np.einsum("ni,nij,nj->n", full_delta, summed, full_left)
        quadratic = np.einsum("ni,nij,nj->n", full_delta, summed, full_delta)
        if not (np.isfinite(linear).all() and np.isfinite(quadratic).all()):
            raise ValueError("Non-finite candidate quadric terms")
        fraction = np.full(len(source), .5)
        np.divide(-linear, quadratic, out=fraction, where=quadratic > 1e-14)
        fraction = np.clip(fraction, 0.0, 1.0)
        locked = np.isin(destination, sorted(self.locked))
        fraction[locked] = 1.0
        return self.score(choices, full_left, full_delta, summed, fraction, locked)

    def direct(self, edge):
        first, second = edge
        if first in self.locked and second in self.locked:
            return None
        if first in self.locked:
            return second, first
        return first, second

    def score(self, choices, left, delta, quadric, optimum, locked):
        streams = []
        for fractions in (optimum, np.full(len(choices), .5), np.ones(len(choices)), np.zeros(len(choices))):
            fractions[locked] = 1.0
            homogeneous_point = left + fractions[:, None] * delta
            costs = np.einsum("ni,nij,nj->n", homogeneous_point, quadric, homogeneous_point)
            costs = np.maximum(costs, 0.0) + 1e-14 * np.sum(delta[:, :3]**2, axis=1)
            if not np.isfinite(costs).all():
                raise ValueError("Non-finite candidate collapse cost")
            streams.extend(zip(costs.tolist(), choices.tolist(), fractions.tolist()))
        ranked = sorted(set((cost, first, second, fraction) for cost, (first, second), fraction in streams))
        return ranked

    def step(self, target):
        deferred = []
        for _, source, destination, fraction in self.candidates():
            point = self.positions[source] * (1 - fraction) + self.positions[destination] * fraction
            candidate = Placement(source, destination, point, fraction)
            removed = len(self.geometry.fans[source] & self.geometry.fans[destination])
            if len(self.faces) - removed < target:
                deferred.append(candidate)
            elif self.try_placement(candidate):
                return True
        return any(self.try_placement(candidate) for candidate in deferred)

    def plan(self, candidate):
        collapse = super().plan(candidate)
        if collapse is not None and not self.lock_edges.issubset(collapse.geometry.edges):
            self.rejections["lockedEdge"] += 1
            return None
        return collapse

    def commit(self, candidate, collapse):
        source, destination = candidate.source, candidate.destination
        if destination not in self.locked:
            normal = self.blend(self.normals, source, destination, candidate)
            if np.linalg.norm(normal) > 1e-12:
                self.normals[destination] = unit(normal)
        super().commit(candidate, collapse)
        self.quadrics8[destination] += self.quadrics8[source]
        row = self.embedding[destination]
        row[:3] = self.positions[destination]
        row[3:6] = self.normals[destination] * ATTRIBUTE_NORMAL
        row[6:] = self._embed_uv(self.texture_uv[destination])

    def reduce(self, target):
        mesh, info = super().reduce(target)
        unchanged = np.array_equal(self.original_feature_points, self.world[sorted(self.locked)])
        if not unchanged or not self.lock_edges.issubset(self.geometry.edges):
            raise ValueError("Locked feature drifted")
        topology = self.geometry.summary()
        bound = max(1, 2 * len(self.locked) - 2 * topology["euler"] - topology["boundaryEdges"])
        info["fixedTopologyFaceLowerBound"] = bound
        info.update(quadricDimensions=9, normalScale=ATTRIBUTE_NORMAL, uvScale=ATTRIBUTE_UV,
                    featurePenalty=LOCK_WEIGHT, lockedVertices=len(self.locked), lockedEdges=len(self.lock_edges),
                    hardCreases=len(self.crease), exactPinnedPositions=True)
        normals = self.normals[np.unique(self.faces)]
        return mesh, normals, info
