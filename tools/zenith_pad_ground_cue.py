"""【模块职责】在真实防守课程预警期间，沿可信作者地面绘制固定计时环。
【上游入口与下游输出】当前已接受的教练位置、同帧相机与已显示的预警时间；输出 SDL 线段。
【线程模型与不变量】只读房间和碰撞场景；完整轮廓的地面或视线不可复验就只留现有徽章。
【安全修改指南】这是平地计时提示，不是攻击范围、地面材质、GPU SDF 或技能权威。
"""
from math import cos, sin, tau

from zenith_pad_bot import WARNING_TICKS
from zenith_pad_projection import Perspective, matches
from zenith_physics_camera import Probe, Triplet

PARTS = 20
RADIUS = .44
FLOOR_DEPTH = 1.8
RING = (229, 156, 43)
PROGRESS = (255, 247, 129)


def floor(camera, center):
    x, y, z = center
    start = Triplet(x, y + .18, z)
    end = Triplet(x, y + .18 - FLOOR_DEPTH, z)
    result = Probe()
    status = camera.native.kpu_camera_cast(camera.scene, start, end, 0., result)
    if status != 1 or result.normal[1] < .9999 or not 0. <= result.fraction < 1.:
        return None
    return start[1] - FLOOR_DEPTH * result.fraction, result.face


def floor_ring(camera, center):
    support = floor(camera, center)
    if support is None:
        return ()
    height, face = support
    points = []
    for step in range(PARTS):
        angle = tau * step / PARTS
        x = center[0] + RADIUS * cos(angle)
        z = center[2] + RADIUS * sin(angle)
        sample = floor(camera, (x, center[1], z))
        if sample is None or sample[1] != face or abs(sample[0] - height) > .001:
            return ()
        # All samples share one convex authored triangle; no leap across floor seams or holes.
        points.append((x, height + .009, z))
    return points


def screen_ring(camera, snapshot, frame, size):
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
    for point in floor_ring(camera, camera.locate(actors[1])):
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
    pixels = screen_ring(view.warning_camera, snapshot, frame, view.size())
    if not pixels:
        return
    elapsed = max(0, min(WARNING_TICKS, snapshot["tick"] - view.bot.visible_tick))
    progress = PARTS * elapsed // WARNING_TICKS
    for index, (start, end) in enumerate(zip(pixels, pixels[1:] + pixels[:1], strict=True)):
        view.color(PROGRESS if index < progress else RING)
        view.line(start, end)
