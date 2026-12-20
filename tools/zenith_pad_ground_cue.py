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


def xz_area(a, b, c):
    return (b[0] - a[0]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[0] - a[0])


def ground_pair(camera, indices):
    faces = camera.options["triangles"]
    if indices[0] == indices[1] or any(i < 0 or i >= len(faces) for i in indices):
        return ()
    first, second = (set(faces[i]) for i in indices)
    shared = sorted(first & second)
    if len(first) != 3 or len(second) != 3 or len(shared) != 2:
        return ()
    vertices = camera.options["positions"]
    a, b = (vertices[i] for i in shared)
    left, right = (vertices[next(iter(face - set(shared)))] for face in (first, second))
    if xz_area(a, b, left) * xz_area(a, b, right) >= 0:
        return ()
    return tuple(tuple(vertices[v] for v in faces[i]) for i in indices)


def weights(face, point):
    a, b, c = face
    area = xz_area(a, b, c)
    return (xz_area(b, c, point) / area, xz_area(c, a, point) / area, xz_area(a, b, point) / area)


def segment_interval(start, end):
    low, high = 0., 1.
    for a, b in zip(start, end, strict=True):
        if a < 0 and b < 0:
            return None
        if a < 0:
            low = max(low, a / (a - b))
        if b < 0:
            high = min(high, a / (a - b))
    if high - low <= 1e-9:
        return None
    return low, high


def interpolate(a, b, time):
    return tuple(x + (y - x) * time for x, y in zip(a, b, strict=True))


def clipped_part(camera, face, index, start, end):
    a, b = weights(face, start), weights(face, end)
    interval = segment_interval(a, b)
    if interval is None:
        return None
    low, high = interval
    middle = (low + high) / 2
    heights = tuple(v[1] for v in face)

    def surface_at(time):
        x, _, z = interpolate(start, end, time)
        height = sum(w * h for w, h in zip(interpolate(a, b, time), heights, strict=True))
        return x, height, z

    probe = floor(camera, interpolate(start, end, middle), True)
    if probe is None or probe[1] != index or abs(probe[0][1] - surface_at(middle)[1]) > 1e-6:
        return ()
    lifted = [(x, y + SURFACE_LIFT, z) for x, y, z in (surface_at(low), surface_at(high))]
    return low, high, lifted


def patch_chord(camera, faces, indices, start, end):
    parts = [clipped_part(camera, face, index, start, end) for face, index in zip(faces, indices, strict=True)]
    if () in parts:
        return ()
    spans = sorted(part for part in parts if part is not None)
    if not spans or spans[0][0] > 1e-8 or spans[-1][1] < 1 - 1e-8:
        return ()
    if len(spans) == 2:
        seam = spans[0][2][1], spans[1][2][0]
        if abs(spans[0][1] - spans[1][0]) > 1e-8 or hypot(*(a - b for a, b in zip(*seam, strict=True))) > 1e-7:
            return ()
    return [part[2] for part in spans]


def patch_ring(camera, center, indices):
    faces = ground_pair(camera, indices)
    support = floor(camera, center, True)
    if not faces or support is None or support[1] not in indices:
        return ()
    angles = [tau * step / PARTS for step in range(PARTS)]
    points = [(center[0] + RADIUS * cos(a), center[1], center[2] + RADIUS * sin(a)) for a in angles]
    segments = []
    for index, start in enumerate(points):
        parts = patch_chord(camera, faces, indices, start, points[(index + 1) % PARTS])
        if not parts:
            return ()
        segments.extend((index, a, b) for a, b in parts)
    return segments


def screen_point(camera, perspective, point, size):
    pair = perspective.project(point)
    if pair is None or not all(0 <= item < 1 for item in pair):
        return None
    if camera.native.kpu_camera_cast(camera.scene, Triplet(*perspective.eye), Triplet(*point), 0., Probe()) != 0:
        return None
    return tuple(round(item * (side - 1)) for item, side in zip(pair, size, strict=True))


def screen_segments(camera, snapshot, frame, size, slopes=False, patch=None):
    if frame["status"] != 1 or frame["tick"] != snapshot["tick"] or camera.presenter is not None:
        return ()
    actors = snapshot["actors"]
    if not actors[1]["fields"]["hp"]:
        return ()
    perspective = Perspective(frame, camera.options["aspect"])
    if not matches(perspective, camera, frame, actors):
        return ()
    center = camera.locate(actors[1])
    if patch is None:
        points = floor_ring(camera, center, slopes)
        edges = [(i, a, b) for i, (a, b) in enumerate(zip(points, points[1:] + points[:1], strict=True))]
    else:
        edges = patch_ring(camera, center, patch)
    points = dict.fromkeys(point for _, a, b in edges for point in (a, b))
    for point in points:
        pixels = screen_point(camera, perspective, point, size)
        if pixels is None:
            return ()
        points[point] = pixels
    return [(index, points[a], points[b]) for index, a, b in edges]


def draw(view, snapshot, frame):
    if frame is None or view.warning_camera is None or view.bot.visible_tick is None:
        return
    slopes = getattr(view, "ground_cue_slopes", False)
    patch = getattr(view, "ground_cue_patch", None)
    elapsed = max(0, min(WARNING_TICKS, snapshot["tick"] - view.bot.visible_tick))
    progress = PARTS * elapsed // WARNING_TICKS
    for index, start, end in screen_segments(view.warning_camera, snapshot, frame, view.size(), slopes, patch):
        view.color(PROGRESS if index < progress else RING)
        view.line(start, end)
