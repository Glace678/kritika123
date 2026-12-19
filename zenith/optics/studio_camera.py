"""【模块职责】将已定格的工坊网格和浏览器机位投影为有界的八千像素快门三角形。
【上游入口与下游输出】前端与诊断快门共用焦距、机位和旋转语义；这里裁剪并给出像素、深度及原三角编号。
【线程模型与不变量】机位不可变；先在除法之前裁剪六个平面，不引用实时场景或重新读取原版素材。
【安全修改指南（供人类与轻量 AI 阅读）】光照与材质仍为诊断色；改变坐标轴时必须更新 WebGL 对照回归。
"""

from dataclasses import dataclass
from math import isfinite

import numpy as np

NEAR, FAR = .08, 12.
ORBIT = 1.6
HALF_SENSOR = 18.


@dataclass(frozen=True)
class StudioCamera:
    focal: float
    x: float
    y: float
    z: float
    yaw: float
    pitch: float
    roll: float

    @classmethod
    def parse(cls, raw):
        bounds = dict(focal=(16, 135), x=(-.7, .7), y=(-.7, .7), z=(-.5, .8),
                      yaw=(-180, 180), pitch=(-80, 80), roll=(-180, 180))
        if not isinstance(raw, dict) or raw.keys() != bounds.keys():
            raise ValueError("Unsupported studio camera")
        for name, (low, high) in bounds.items():
            value = raw[name]
            if type(value) not in (int, float) or not low <= value <= high or not isfinite(value):
                raise ValueError("Studio camera outside physical preview controls")
        return cls(**raw)

    def view(self, framing, vertices):
        center = (framing.min(axis=0) + framing.max(axis=0)) * .5
        scale = np.linalg.norm(np.ptp(framing, axis=0))
        if not isfinite(scale) or scale <= 0:
            raise ValueError("Invalid studio framing scale")
        # Match GeometryViewport's binary32 packed canonical mesh before rotation.
        points = np.asarray((vertices - center) / scale, dtype=np.float32).astype(np.float64)
        points -= [self.x, self.y, -self.z]
        return rotated_view(points, self.yaw, self.pitch, self.roll)


@dataclass(frozen=True)
class StudioAperture:
    focus: float
    radius: float

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict) or raw.keys() != {"focus", "radius"}:
            raise ValueError("Invalid thin-lens controls")
        focus, radius = raw["focus"], raw["radius"]
        if type(focus) not in (int, float) or not .2 <= focus <= 8.:
            raise ValueError("Studio focus outside normalized working distance")
        if type(radius) not in (int, float) or not .001 <= radius <= .048:
            raise ValueError("Studio aperture radius outside normalized bounds")
        return cls(focus, radius)


def aperture_view(view, offset, focus):
    # 横向移动孔径并倾斜投影轨迹：焦平面 z=focus 的投影仍保持同一位置。
    result = view.copy()
    result[:, :2] += (result[:, 2:3] / focus - 1.) * offset
    return result


def rotated_view(points, yaw, pitch, roll):
    yaw, pitch, roll = np.deg2rad([yaw, pitch, roll])
    turn, tilt, bank = np.cos([yaw, pitch, roll])
    around, up, roll_sine = np.sin([yaw, pitch, roll])
    x, y, z = points.T
    right, back = turn * x + around * z, turn * z - around * x
    vertical, forward = tilt * y - up * back, tilt * back + up * y
    return np.column_stack((bank * right - roll_sine * vertical,
                            roll_sine * right + bank * vertical, ORBIT - forward))


def frustum(scale, aspect):
    return np.asarray([[0, 0, 1, -NEAR], [0, 0, -1, FAR],
                       [scale, 0, 1, 0], [-scale, 0, 1, 0],
                       [0, aspect * scale, 1, 0], [0, -aspect * scale, 1, 0]])


def cut_polygon(poly, plane):
    norm, offset = plane[:3], plane[3]
    heights = poly @ norm + offset
    out = []
    for i, current in enumerate(poly):
        first, second = heights[i - 1], heights[i]
        if (first >= 0) != (second >= 0):
            previous = poly[i - 1]
            out.append(previous + (current - previous) * (first / (first - second)))
        if second >= 0:
            out.append(current)
    return np.asarray(out)


def triangulate(view, faces, planes, allow_empty=False):
    values = view @ planes[:, :3].T + planes[:, 3]
    result, order = [], []
    for tag, ids in enumerate(faces):
        side = values[ids]
        if np.any((side < 0).all(axis=0)):
            continue
        poly = view[ids]
        for plane in planes[(side < 0).any(axis=0)]:
            poly = cut_polygon(poly, plane)
            if len(poly) < 3:
                break
        for i in range(1, len(poly) - 1):
            result.append((poly[0], poly[i], poly[i + 1]))
            order.append(tag)
    if not result and allow_empty:
        return np.empty((0, 3, 3)), np.empty(0, dtype=int)
    if not result:
        raise ValueError("The studio camera does not see this mesh")
    return np.asarray(result), np.asarray(order)


def pixels(triangles, width, height, scale):
    x, y, depth = np.moveaxis(triangles, -1, 0)
    if not np.isfinite(triangles).all() or np.min(depth) < NEAR - 1e-12:
        raise ValueError("Invalid clipped studio depth")
    # Orthographic display has fixed vertical scale; perspective must instead
    # retain one horizontal film gate and let output aspect set vertical crop.
    pixel_x = .5 * (width + width * scale * (x / depth))
    pixel_y = .5 * (height + width * scale * (y / depth))
    z = FAR / (FAR - NEAR) * (1. - NEAR / depth)
    return np.stack((pixel_x, pixel_y, z), axis=-1)


def project(camera, framing, vertices, faces, width, height):
    scale = camera.focal / HALF_SENSOR
    view = camera.view(framing, vertices)
    return project_view(view, faces, width, height, scale)


def project_view(view, faces, width, height, scale, allow_empty=False):
    triangles, order = triangulate(view, faces, frustum(scale, width / height), allow_empty)
    if not len(order):
        return triangles, order
    return pixels(triangles, width, height, scale), order


def project_aperture(camera, aperture, framing, vertices, faces, width, height):
    view = camera.view(framing, vertices)
    scale = camera.focal / HALF_SENSOR
    points = np.asarray([[1., 0.], [0., 1.], [-1., 0.], [0., -1.]]) * aperture.radius
    views = tuple(project_view(aperture_view(view, offset, aperture.focus), faces, width, height, scale, True)
                  for offset in points)
    if not any(len(order) for _, order in views):
        raise ValueError("The aperture does not see this mesh")
    return views
