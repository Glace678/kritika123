"""【模块职责】把离线三角流实际重定位到 16 位索引与最多 58 根骨的独立绘制分块。
【上游入口与下游输出】使用有源索引和归一化权重；输出本地索引、原顶点号、骨骼表及四把权重。
【线程模型与不变量】不改输入；顺序确定；三角不重排不漏失；跨分区边只能复制，不能移动。
【安全修改指南（供人类与轻量 AI 阅读）】这些是离线中间件而非 D3D9 提交，变更需验证完整回映。
"""

from dataclasses import dataclass

import numpy as np

MAX_VERTICES = 65535
MAX_BONES = 58


@dataclass(frozen=True, slots=True)
class DrawBatch:
    first: int
    vertices: np.ndarray
    triangles: np.ndarray
    palette: np.ndarray
    slots: np.ndarray
    weights: np.ndarray


def prepare(faces, weights, bones):
    corners = np.asarray(faces)
    source = np.asarray(weights, dtype=np.float64)
    labels = np.asarray(bones)
    if corners.ndim != 2 or corners.shape[1] != 3 or not len(corners) or corners.dtype.kind not in "iu":
        raise ValueError("Nonempty indexed triangle array needed")
    if source.ndim != 2 or not len(source) or not 1 <= source.shape[1] <= 512:
        raise ValueError("Known source weight table needed")
    if int(corners.min()) < 0 or int(corners.max()) >= len(source) or len(source) > 2**32:
        raise ValueError("Triangle references unknown source vertex")
    if labels.ndim != 1 or labels.dtype.kind not in "iu" or len(labels) not in (0, source.shape[1]):
        raise ValueError("Mismatched source bone labels")
    if len(labels) and (int(labels.min()) < 0 or int(labels.max()) >= 2**32):
        raise ValueError("Bone label outside unsigned 32-bit space")
    if len(np.unique(labels)) != len(labels):
        raise ValueError("Duplicate labels are ambiguous")
    if not np.isfinite(source).all() or np.any(source < 0) or np.any(np.count_nonzero(source, axis=1) > 4):
        raise ValueError("Each source vertex needs at most four finite nonnegative weights")
    if not np.allclose(source.sum(axis=1), 1.0, rtol=0.0, atol=1e-12):
        raise ValueError("Unnormalized source weights")
    if not len(labels) and source.shape[1] != 1:
        raise ValueError("Static geometry cannot impersonate a rig")
    return corners, source, labels


class GreedyBatch:
    def __init__(self, first):
        self.first = first
        self.vertices = {}
        self.bones = set()
        self.triangles = []

    def accept(self, triangle, joints):
        local = []
        for vertex in triangle:
            local.append(self.vertices.setdefault(vertex, len(self.vertices)))
        self.bones.update(joints)
        self.triangles.append(local)

    def fits(self, triangle, joints, vertices_limit, bones_limit):
        new_vertices = set(triangle).difference(self.vertices)
        new_bones = joints.difference(self.bones)
        vertex_fit = len(self.vertices) + len(new_vertices) <= vertices_limit
        return vertex_fit and len(self.bones) + len(new_bones) <= bones_limit

    def finish(self, source, labels, active):
        vertex_ids = np.fromiter(self.vertices, dtype="<u4")
        eyes = np.asarray(sorted(self.bones), dtype=np.intp)
        lookup = {int(bone): index for index, bone in enumerate(eyes)}
        slots = np.zeros((len(vertex_ids), 4), dtype=np.uint8)
        weights = np.zeros((len(vertex_ids), 4), dtype=np.float64)
        if not len(labels):
            weights[:, 0] = 1.0
        else:
            for local_vertex, global_vertex in enumerate(vertex_ids):
                for arm, bone in enumerate(active[global_vertex]):
                    slots[local_vertex, arm] = lookup[bone]
                    weights[local_vertex, arm] = source[global_vertex, bone]
        return DrawBatch(self.first, vertex_ids, np.asarray(self.triangles, dtype="<u2"),
                         labels[eyes].astype("<u4"), slots, weights)


def batches(faces, weights, bones, vertices_limit=MAX_VERTICES, bones_limit=MAX_BONES):
    corners, source, labels = prepare(faces, weights, bones)
    integer_bounds = type(vertices_limit) is int and type(bones_limit) is int
    if not integer_bounds or not 3 <= vertices_limit <= MAX_VERTICES or not 1 <= bones_limit <= MAX_BONES:
        raise ValueError("Unsafe local index or palette limit")
    active = [set(np.flatnonzero(row)) for row in source] if len(labels) else [frozenset()] * len(source)
    ordered = [tuple(sorted(row)) for row in active]
    current = GreedyBatch(0)
    for index, face in enumerate(corners):
        joints = set.union(set(), active[face[0]], active[face[1]], active[face[2]])
        if not current.fits(face, joints, vertices_limit, bones_limit):
            if not current.triangles or len(joints) > bones_limit:
                raise ValueError("Single triangle exceeds a local palette")
            yield current.finish(source, labels, ordered)
            current = GreedyBatch(index)
        current.accept(face, joints)
    yield current.finish(source, labels, ordered)


def audit(batches_out, faces, weights, bones):
    references = 0
    running = 0
    sizes = []
    vertices = []
    face_counts = []
    columns = {int(bone): index for index, bone in enumerate(bones)}
    for output in batches_out:
        count = len(output.triangles)
        raw = output.vertices[output.triangles]
        if output.first != running or not np.array_equal(raw, faces[running:running + count]):
            raise ValueError("Local index reconstruction changes triangle stream")
        target = weights[output.vertices]
        if len(bones):
            local_columns = [columns[int(bone)] for bone in output.palette]
            restored = np.zeros_like(target)
            vertices_range = np.arange(len(output.vertices))
            indexed = np.asarray(local_columns, dtype=np.intp)[output.slots]
            for slot in range(4):
                restored[vertices_range, indexed[:, slot]] += output.weights[:, slot]
        else:
            restored = output.weights[:, :1]
        if not np.array_equal(restored, target):
            raise ValueError("Local palette changed an original weight")
        sizes.append(len(output.palette))
        vertices.append(len(output.vertices))
        face_counts.append(count)
        running += count
        references += len(output.vertices)
    if running != len(faces):
        raise ValueError("Lost source triangles")
    return {"count": len(sizes), "paletteSizes": sizes, "faceCounts": face_counts, "verticesPerBatch": vertices,
            "maxBones": max(sizes), "maxVertices": max(vertices), "reconstructedTriangles": running,
            "copiedBoundaryVertices": references - len(np.unique(faces)), "globalWeightMismatch": 0}
