"""【模块职责】从真实几何 UV 三角按像素重心采样顶点法线，产生方向遮光掩码并精确烘焙距离。
【上游入口与下游输出】输入本机授权网格的实际 UV1 和法线，不使用缺失的美术材质；输出像素覆盖证据。
【线程模型与不变量】无写原件；不把多层冲突 UV 当作确定法线，不填造完全无光或无阴影的 SDF。
【安全修改指南（供人类与轻量 AI 阅读）】UV 采样方向或阈值改变时复跑顶点插值、重盖拒绝和全像素距离真值。
"""

import numpy as np

from .edt import signed
from .oct import unit


class AmbiguousAtlas(ValueError):
    def __init__(self, metrics):
        super().__init__("No confidently covered atlas pixels")
        self.metrics = metrics


MAX_UV_EDGE_SCALE = 1e6


def barycentric(pixels, triangle):
    pixels = np.asarray(pixels, dtype=np.float64)
    triangle = np.asarray(triangle, dtype=np.float64)
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        first = triangle[1] - triangle[0]
        second = triangle[2] - triangle[0]
        edge_scale = float(max(np.max(np.abs(first)), np.max(np.abs(second))))
        if not np.isfinite(edge_scale) or edge_scale <= 0.0 or edge_scale > MAX_UV_EDGE_SCALE:
            return None
        det = float(first[0] * second[1] - first[1] * second[0])
        if not np.isfinite(det) or abs(det) < 1e-14:
            return None
        controls = pixels - triangle[0]
        left = (controls[..., 0] * second[1] - controls[..., 1] * second[0]) / det
        right = (first[0] * controls[..., 1] - first[1] * controls[..., 0]) / det
        weights = np.stack((1.0 - left - right, left, right), axis=-1)
    if not np.isfinite(weights).all():
        return None
    return weights


def scene_atlas(coords, faces, normals, size):
    vertices = np.asarray(coords, dtype=np.float64)
    normals = unit(normals)
    faces = np.asarray(faces)
    shape_ok = (
        type(size) is int
        and 16 <= size <= 512
        and normals.ndim == 2
        and vertices.shape == (len(normals), 2)
    )
    if not shape_ok or not np.isfinite(vertices).all():
        raise ValueError("Need real finite UV coordinates and one normal for each vertex")
    if faces.ndim != 2 or faces.shape[1] != 3 or not len(faces) or not np.issubdtype(faces.dtype, np.integer):
        raise ValueError("Atlas faces must use integer triangles")
    if faces.min() < 0 or faces.max() >= len(vertices):
        raise ValueError("Atlas input has invalid faces")
    raster = NormalRaster(size)
    for winding in faces:
        raster.draw(vertices[winding], normals[winding])
    return raster.finish()


class NormalRaster:
    def __init__(self, size):
        self.size = size
        self.normals = np.zeros((size, size, 3), dtype=np.float64)
        self.coverage = np.zeros((size, size), dtype=np.uint32)
        self.ambiguous = np.zeros((size, size), dtype=bool)
        self.faces = 0
        self.in_atlas_faces = 0
        self.degenerate = 0
        self.outside = 0

    def draw(self, triangle, directions):
        self.faces += 1
        low = triangle.min(axis=0)
        high = triangle.max(axis=0)
        if np.any(low > 1.0) or np.any(high < 0.0):
            self.outside += 1
            return
        lower = np.floor(np.clip(np.clip(low, 0.0, 1.0) * self.size - .5, 0, self.size - 1)).astype(int)
        upper = np.ceil(np.clip(np.clip(high, 0.0, 1.0) * self.size - .5, 0, self.size - 1)).astype(int)
        horizontal = np.arange(lower[0], upper[0] + 1)
        vertical = np.arange(lower[1], upper[1] + 1)
        xx, yy = np.meshgrid(horizontal, vertical)
        uv = (np.stack((xx, yy), axis=-1) + .5) / self.size
        weights = barycentric(uv, triangle)
        if weights is None:
            self.degenerate += 1
            return
        inside = np.min(weights, axis=2) >= -1e-12
        if not np.any(inside):
            return
        self.in_atlas_faces += 1
        transform = weights[inside] @ directions
        available = np.linalg.norm(transform, axis=1) > 1e-12
        self.ambiguous[yy[inside][~available], xx[inside][~available]] = True
        self.samples(yy[inside][available], xx[inside][available], unit(transform[available]))

    def samples(self, rows, columns, normals):
        used = self.coverage[rows, columns] > 0
        self.coverage[rows, columns] += 1
        if np.any(used):
            prior = self.normals[rows[used], columns[used]]
            similarity = np.einsum("ij,ij->i", prior, normals[used])
            different = similarity < (1.0 - 1e-8)
            self.ambiguous[rows[used][different], columns[used][different]] = True
        fresh = ~used
        self.normals[rows[fresh], columns[fresh]] = normals[fresh]

    def finish(self):
        valid = (self.coverage > 0) & ~self.ambiguous
        measures = {"faces": self.faces, "coveredFaces": self.in_atlas_faces, "degenerateUvFaces": self.degenerate,
                    "fullyOffAtlasFaces": self.outside, "pixels": int(valid.sum()),
                    "overlapPixels": int(np.count_nonzero(self.coverage > 1)),
                    "ambiguousNormalPixels": int(self.ambiguous.sum()), "maxCoverage": int(self.coverage.max())}
        if not np.any(valid):
            raise AmbiguousAtlas(measures)
        return self.normals, valid, measures


def directional_shadows(normals, valid, angles=24):
    normals = np.asarray(normals, dtype=np.float64)
    valid = np.asarray(valid)
    count_ok = type(angles) is int and 16 <= angles <= 32
    shape_ok = valid.ndim == 2 and valid.dtype == bool and normals.shape == valid.shape + (3,)
    if not shape_ok or not np.any(valid) or not count_ok:
        raise ValueError("Unexpected atlas geometry or azimuth sampling")
    active = normals[valid]
    if not np.isfinite(active).all():
        raise ValueError("Expected finite normals on valid atlas pixels")
    steps = []
    phases = np.arange(angles) * 2 * np.pi / angles
    for angle in phases:
        light = unit((np.sin(angle), .25, np.cos(angle)))
        lit = np.zeros(valid.shape, dtype=bool)
        lit[valid] = (active @ light) > 0
        steps.append(lit)
    return np.asarray(steps)


def bake_directional(shadows):
    masks = np.asarray(shadows)
    if masks.ndim != 3 or masks.dtype != bool or not 16 <= len(masks) <= 32:
        raise ValueError("Expected a Boolean direction set")
    atlas = {}
    unsupported = []
    for index, mask in enumerate(masks):
        if not np.any(mask) or np.all(mask):
            unsupported.append(index)
        else:
            atlas[index] = signed(mask)
    return atlas, unsupported
