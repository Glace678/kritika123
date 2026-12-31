"""【模块职责】按同一原生双焦点成功帧绘制可证的相对攻击范围。
【上游入口与下游输出】DuelCamera 已发布镜位与投影点；输出通过视口和碰撞检查的线段。
【线程模型与不变量】SDL 同线程，屏幕锚先复核，不查询未来坐标；整组失败保持徽章。
【安全修改指南】不往未知裁剪、场景或失败相机补帧；勿把相对范围当完整攻击轨迹。
"""
from math import cos, dist, hypot, sin, tan, tau

from zenith_physics_camera import Probe, Triplet


def dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


class Perspective:
    def __init__(self, frame, aspect):
        yaw, pitch = frame["yaw"], frame["pitch"]
        # Native dual_focus_framing.hpp View::from and Framing::project.
        x, z, y, flat = sin(yaw), cos(yaw), sin(pitch), cos(pitch)
        self.eye = tuple(frame["eye"])
        self.forward = (x * flat, y, z * flat)
        self.right = (z, 0., -x)
        self.up = (-x * y, flat, -z * y)
        self.tx = tan(frame["fov_x"] * .5)
        self.ty = self.tx / aspect

    def project(self, point):
        local = tuple(a - b for a, b in zip(point, self.eye, strict=True))
        depth = dot(local, self.forward)
        if depth <= .01:
            return None
        return (.5 + .5 * dot(local, self.right) / (depth * self.tx),
                .5 - .5 * dot(local, self.up) / (depth * self.ty))


UNIT_RING = tuple((cos(n * tau / 32), sin(n * tau / 32)) for n in range(32))


def edges(center, limits):
    x, y, z = center
    radius, half = limits
    rim = [(x + radius * u, z + radius * v) for u, v in UNIT_RING]
    rings = []
    for height in (y - half, y + half):
        rings.append([(a, height, b) for a, b in rim])
    result = []
    for ring in rings:
        result.extend(zip(ring, ring[1:] + ring[:1], strict=True))
    result.extend((rings[0][i], rings[1][i]) for i in (0, 8, 16, 24))
    return result


def matches(projector, camera, frame, actors):
    for label, actor in zip(("primary", "secondary"), actors, strict=True):
        actual = projector.project(camera.locate(actor))
        if actual is None or dist(actual, frame[label]) > 1.e-9:
            return False
    return True


def unobstructed(camera, projector, a, b):
    center = Triplet(*((x + y) * .5 for x, y in zip(a, b, strict=True)))
    # The eye-to-midpoint swept sphere encloses every eye-to-line ray, not just sampled rays.
    displacement = tuple(x - y for x, y in zip(a, b, strict=True))
    radius = .5 * hypot(*displacement)
    return camera.native.kpu_camera_cast(camera.scene, Triplet(*projector.eye), center, radius, Probe()) == 0


def visible_edges(camera, frame, snapshot, limits, size):
    if frame["status"] != 1 or camera.presenter is not None or frame["tick"] != snapshot["tick"]:
        return ()
    projector = Perspective(frame, camera.options["aspect"])
    if not matches(projector, camera, frame, snapshot["actors"]):
        return ()
    result = []
    projected = {}
    for a, b in edges(camera.locate(snapshot["actors"][1]), limits):
        start = pixel(projector, a, size, projected)
        end = pixel(projector, b, size, projected)
        if start is None or end is None or not unobstructed(camera, projector, a, b):
            return ()
        result.append((start, end))
    return result


def pixel(projector, point, size, projected):
    if point not in projected:
        screen = projector.project(point)
        value = None
        if screen is not None and all(0 <= v <= 1 for v in screen):
            value = tuple(round(v * s) for v, s in zip(screen, size, strict=True))
        projected[point] = value
    return projected[point]


def scene_edges(positions, triangles):
    if len(triangles) > 96:
        raise ValueError("live camera wire supports at most 96 authored faces")
    pairs = set()
    for a, b, c in triangles:
        pairs.update(tuple(sorted(pair)) for pair in ((a, b), (b, c), (c, a)))
    return tuple((positions[a], positions[b]) for a, b in sorted(pairs) if a != b)


def frustum_distances(camera, point):
    local = tuple(a - b for a, b in zip(point, camera.eye, strict=True))
    depth = dot(local, camera.forward)
    x, y = dot(local, camera.right), dot(local, camera.up)
    horizontal, vertical = depth * camera.tx, depth * camera.ty
    # Keep the wire's near plane strictly ahead of Perspective.project's rejection plane.
    return depth - .02, horizontal + x, horizontal - x, vertical + y, vertical - y


def clip_segment(camera, a, b):
    start, end = 0., 1.
    sides = zip(frustum_distances(camera, a), frustum_distances(camera, b), strict=True)
    for first, last in sides:
        if max(first, last) < 0:
            return None
        if first < 0:
            start = max(start, first / (first - last))
        if last < 0:
            end = min(end, first / (first - last))
    if start > end:
        return None
    return tuple(tuple(x + t * (y - x) for x, y in zip(a, b, strict=True)) for t in (start, end))


def wire_pixels(camera, segments, size):
    result = []
    for a, b in segments:
        clipped = clip_segment(camera, a, b)
        if clipped is None:
            continue
        pair = [camera.project(point) for point in clipped]
        if any(point is None for point in pair):
            continue
        result.append(tuple(tuple(round(max(0., min(1., v)) * (s - 1))
                                  for v, s in zip(point, size, strict=True)) for point in pair))
    return result


def visible_anchor(camera, projector, actor):
    probe = Probe()
    result = camera.native.kpu_camera_cast(camera.scene, Triplet(*projector.eye),
                                           Triplet(*camera.locate(actor)), 0., probe)
    # A floor hit exactly at the actor's anchor is not an intervening wall.
    return result == 0 or (result == 1 and probe.fraction >= 1. - 1.e-7)



def audio_obstruction(camera, projector, point):
    probe = Probe()
    result = camera.native.kpu_camera_cast(
        camera.scene, Triplet(*projector.eye), Triplet(*point), 0., probe
    )
    if result == 0:
        return False
    if result != 1 or not 0. <= probe.fraction <= 1.:
        return None
    # A contact at the emitter is not an intervening reflector or wall.
    return probe.fraction < 1. - 1.e-7
