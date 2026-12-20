"""【模块职责】在真实防守课程预警期间，沿可信作者地面绘制固定计时环。
【上游入口与下游输出】当前已接受的教练位置、同帧相机与已显示的预警时间；输出 SDL 线段。
【线程模型与不变量】只读房间和碰撞场景；完整轮廓的地面或视线不可复验就只留现有徽章。
【安全修改指南】是平地或明确允许的作者缓坡计时提示，不是攻击范围、地面材质、GPU SDF 或技能权威。
"""
from math import cos, hypot, isfinite, radians, sin, tau

from zenith_pad_bot import WARNING_TICKS
from zenith_pad_projection import Perspective, matches
from zenith_physics_camera import Probe, Triplet

PARTS = 20
RADIUS = .44
FLOOR_DEPTH = 1.8
MIN_SLOPE_NORMAL_Y = cos(radians(25))
SURFACE_LIFT = .009
RING = (229, 156, 43)
PROGRESS = (255, 247, 129)


def floor(camera, center, slopes):
    x, y, z = center
    start = Triplet(x, y + .18, z)
    end = Triplet(x, y + .18 - FLOOR_DEPTH, z)
    result = Probe()
    status = camera.native.kpu_camera_cast(camera.scene, start, end, 0., result)
    if status != 1 or not 0. <= result.fraction < 1.:
        return None
    normal = tuple(result.normal)
    if slopes:
        sane = all(isfinite(value) for value in normal) and abs(hypot(*normal) - 1.) <= 1e-6
        if not sane or normal[1] < MIN_SLOPE_NORMAL_Y:
            return None
    elif normal[1] < .9999:
        return None
    height = start[1] - FLOOR_DEPTH * result.fraction
    return (x, height, z), result.face, normal


def same_face_point(hit, support, slopes):
    if hit is None or hit[1] != support[1]:
        return None
    point, _, normal = hit
    origin, _, center_normal = support
    if not slopes:
        if abs(point[1] - origin[1]) > .001:
            return None
        return point[0], origin[1] + SURFACE_LIFT, point[2]
    difference = [value - start for value, start in zip(point, origin, strict=True)]
    error = sum(axis * component for axis, component in zip(difference, center_normal, strict=True))
    if abs(error) > 1e-6 or any(abs(a - b) > 1e-6 for a, b in zip(normal, center_normal, strict=True)):
        return None
    return tuple(value + SURFACE_LIFT * axis for value, axis in zip(point, normal, strict=True))


def floor_ring(camera, center, slopes=False):
    support = floor(camera, center, slopes)
    if support is None:
        return ()
    points = []
    for step in range(PARTS):
        angle = tau * step / PARTS
        x = center[0] + RADIUS * cos(angle)
        z = center[2] + RADIUS * sin(angle)
        sample = floor(camera, (x, center[1], z), slopes)
        point = same_face_point(sample, support, slopes)
        if point is None:
            return ()
        # The 20 vertices and their segments share a single convex authored triangle.
        points.append(point)
    return points


def screen_ring(camera, snapshot, frame, size, slopes=False):
    if frame["status"] != 1 or frame["tick"] != snapshot["tick"] or camera.presenter is not None:
        return ()
    actors = snapshot["actors"]
    if not actors[1]["fields"]["hp"]:
        return ()
    perspective = Perspective(frame, camera.options["aspect"])
    if not matches(perspective, camera, frame, actors):
        return ()
    eye = Triplet(*perspective.eye)
    pixels = []
    for point in floor_ring(camera, camera.locate(actors[1]), slopes):
        pair = perspective.project(point)
        if pair is None or not all(0 <= item < 1 for item in pair):
            return ()
        if camera.native.kpu_camera_cast(camera.scene, eye, Triplet(*point), 0., Probe()) != 0:
            return ()
        pixels.append(tuple(round(item * (side - 1)) for item, side in zip(pair, size, strict=True)))
    return pixels


def draw(view, snapshot, frame):
    if frame is None or view.warning_camera is None or view.bot.visible_tick is None:
        return
    slopes = getattr(view, "ground_cue_slopes", False)
    pixels = screen_ring(view.warning_camera, snapshot, frame, view.size(), slopes)
    if not pixels:
        return
    elapsed = max(0, min(WARNING_TICKS, snapshot["tick"] - view.bot.visible_tick))
    progress = PARTS * elapsed // WARNING_TICKS
    for index, (start, end) in enumerate(zip(pixels, pixels[1:] + pixels[:1], strict=True)):
        view.color(PROGRESS if index < progress else RING)
        view.line(start, end)
