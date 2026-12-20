"""【模块职责】从一个显式作者三角形推导单次早期镜面反射。
【上游入口与下游输出】同一 native 相机及已确认的源点，输出来向和总传播距离。
【线程模型与不变量】每次命中最多两条独立有限线段；只在选择有效时消费。
【安全修改指南】拒绝非同侧、三角形外及遮挡；勿将近似反射称为原版声场。
"""
from math import dist, hypot

from zenith_pad_projection import dot
from zenith_physics_camera import Probe, Triplet


def minus(a, b):
    return tuple(x - y for x, y in zip(a, b, strict=True))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def point_on_face(eye, source, triangle):
    a, b, c = triangle
    edge_a, edge_b = minus(b, a), minus(c, a)
    normal = cross(edge_a, edge_b)
    length = hypot(*normal)
    if length <= 1.e-8:
        return None
    n = tuple(component / length for component in normal)
    front = dot(minus(eye, a), n)
    back = dot(minus(source, a), n)
    if abs(front) < .01 or abs(back) < .01 or front * back <= 0:
        return None
    image = tuple(value - 2 * back * axis for value, axis in zip(source, n, strict=True))
    t = front / (front + back)
    bounce = tuple(x + t * (y - x) for x, y in zip(eye, image, strict=True))
    offset = minus(bounce, a)
    # 同向叉积给三条有向边的半平面；略离边界，避免把浮点擦边误判成反射。
    sides = (dot(cross(edge_a, offset), n),
             dot(cross(minus(c, b), minus(bounce, b)), n),
             dot(cross(minus(a, c), minus(bounce, c)), n))
    if min(sides) <= length * 1.e-7:
        return None
    return bounce


def clears(camera, origin, bounce, face):
    probe = Probe()
    result = camera.native.kpu_camera_cast(camera.scene, Triplet(*origin), Triplet(*bounce), 0., probe)
    return result == 0 or (result == 1 and probe.face == face and 1. - 1.e-7 <= probe.fraction <= 1.)


def reflection(camera, projector, point, face):
    triangles = camera.options["triangles"]
    if not 0 <= face < len(triangles):
        return None
    positions = camera.options["positions"]
    triangle = tuple(positions[index] for index in triangles[face])
    bounce = point_on_face(projector.eye, point, triangle)
    if (bounce is None or not clears(camera, projector.eye, bounce, face)
            or not clears(camera, point, bounce, face)):
        return None
    length = dist(projector.eye, bounce) + dist(point, bounce)
    if not .25 <= length <= 90. or length <= dist(projector.eye, point) + .01:
        return None
    offset = minus(bounce, projector.eye)
    direction = [dot(offset, projector.forward), -dot(offset, projector.right), dot(offset, projector.up)]
    return dict(direction=direction, meters=length, bounce=bounce)
