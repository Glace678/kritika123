# 【模块职责】构造五类原创地面预警轮廓，将线宽带沿真实三角网格分片贴地。
# 【上游入口与下游输出】独立 Blender 原创场景调用，输出可渲染顶点与面；不接受游戏命令。
# 【线程模型与不变量】角点和地面折线保留，所有面顶点都在对应地面三角上方同一偏移。
# 【安全修改指南（供人类与轻量 AI 阅读）】采样点必须按曲线弧长，不能用跨坡的大面代替三角裁剪。

from itertools import pairwise
from math import ceil, cos, hypot, pi, sin


def arc(radius, start, stop, spacing):
    count = ceil(radius * (stop - start) / spacing)
    return [(radius * cos(a), radius * sin(a))
            for a in (start + (stop - start) * index / count for index in range(count + 1))]


def contours(kind, spacing):
    if kind == "circle":
        return [arc(.78, 0, 2 * pi, spacing)]
    if kind == "ring":
        return [arc(radius, 0, 2 * pi, spacing) for radius in (.51, .78)]
    if kind == "sector":
        return [[(0., 0.), *arc(.85, -.71, .71, spacing), (0., 0.)]]
    if kind == "beam":
        return [[(-.85, -.21), (.85, -.21), (.85, .21), (-.85, .21), (-.85, -.21)]]
    if kind == "cross":
        arm, stem = .82, .19
        corner = [(-stem, -arm), (stem, -arm), (stem, -stem)]
        scaled = corner
        points = []
        for _ in range(4):
            points.extend(scaled)
            scaled = [(-y, x) for x, y in scaled]
        return [[*points, points[0]]]
    raise ValueError("Unknown telegraph shape")


def strips(kind, center, rotation, spacing=.12, width=.06):
    c, s = cos(rotation), sin(rotation)
    ox, oy = center
    for contour in contours(kind, spacing):
        for (x0, y0), (x1, y1) in pairwise(contour):
            dx, dy = x1 - x0, y1 - y0
            length = hypot(dx, dy)
            steps = ceil(length / spacing)
            nx, ny = -dy * width / (2 * length), dx * width / (2 * length)
            for index in range(steps):
                yield [transform(x0 + dx * t / steps, y0 + dy * t / steps, j, ox, oy, c, s, nx, ny)
                       for t, j in ((index, -1), (index + 1, -1), (index + 1, 1), (index, 1))]


def transform(x, y, side, ox, oy, c, s, nx, ny):
    x += side * nx
    y += side * ny
    return ox + c * x - s * y, oy + s * x + c * y


def edge(a, b, point):
    return (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0])


def clip(poly, a, b):
    result = []
    for q, p in zip(poly[-1:] + poly[:-1], poly):
        before, after = edge(a, b, q), edge(a, b, p)
        if (before >= 0.) != (after >= 0.):
            t = before / (before - after)
            result.append((q[0] + t * (p[0] - q[0]), q[1] + t * (p[1] - q[1])))
        if after >= 0.:
            result.append(p)
    return result


def surface(levels, dx, dy):
    for j in range(len(levels) - 1):
        for i in range(len(levels[j]) - 1):
            a = (i * dx, j * dy, levels[j][i])
            b = ((i + 1) * dx, j * dy, levels[j][i + 1])
            c = (i * dx, (j + 1) * dy, levels[j + 1][i])
            d = ((i + 1) * dx, (j + 1) * dy, levels[j + 1][i + 1])
            yield a, b, c
            yield b, d, c


def height(point, a, b, c, area):
    return (edge(b, c, point) * a[2] + edge(c, a, point) * b[2] + edge(a, b, point) * c[2]) / area


def attach(terrain, quads):
    vertices, faces = [], []
    for quad in quads:
        for a, b, c in terrain:
            poly = clip(clip(clip(quad, a, b), b, c), c, a)
            if len(poly) < 3:
                continue
            area = edge(a, b, c)
            if sum(abs(edge(poly[0], u, v)) for u, v in pairwise(poly[1:])) < 1e-11:
                continue
            start = len(vertices)
            vertices.extend((x, y, height((x, y), a, b, c, area) + .009) for x, y in poly)
            faces.append(tuple(range(start, len(vertices))))
    return vertices, faces
