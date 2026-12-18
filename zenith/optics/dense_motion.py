"""【模块职责】对真实相邻骨骼姿态做确定性的屏幕空间三角覆盖，并写每像素速度和历史深度预期。
【上游入口与下游输出】授权FE126姿态、同一索引流和明确的本机预览投影；返回内存帧和覆盖。
【线程模型与不变量】只画最前面；同一可见三角的重心用于上一帧位置，不编造掉帧或遮挡。
【安全修改指南（供人类与轻量 AI 阅读）】这是CPU几何参照，不是原游戏深度、光照或GPU性能证据。
"""

import numpy as np


def projected(motion, surface, size, jitter):
    base = motion.source.positions
    return project_points(base, surface.positions, size, jitter)


def project_points(base, vertices, size, jitter):
    width, height = size
    center = (base.min(axis=0) + base.max(axis=0)) * .5
    diagonal = np.linalg.norm(np.ptp(base, axis=0))
    points = (vertices - center) / diagonal
    angle = np.deg2rad(9.)
    cosine, sine = np.cos(angle), np.sin(angle)
    points[:, 1:] = points[:, 1:] @ np.array([[cosine, sine], [-sine, cosine]])
    xy = points[:, :2] * (1.01 * height) + np.array([width, height]) * .5 + jitter
    return np.column_stack((xy, .5 - .5 * points[:, 2]))


def coverage(points, width, height, left_top=(0, 0)):
    low = np.maximum(np.floor(points[:, :2].min(axis=0)).astype(int), left_top)
    high = np.minimum(np.ceil(points[:, :2].max(axis=0)).astype(int), [width, height])
    if np.any(high <= low):
        return None
    first, second = points[1, :2] - points[0, :2], points[2, :2] - points[0, :2]
    determinant = first[0] * second[1] - first[1] * second[0]
    if abs(determinant) < 1e-10:
        return None
    yy, xx = np.ogrid[low[1]:high[1], low[0]:high[0]]
    dx, dy = xx + .5 - points[0, 0], yy + .5 - points[0, 1]
    left = (dx * second[1] - dy * second[0]) / determinant
    right = (first[0] * dy - first[1] * dx) / determinant
    origin = 1.0 - left - right
    mask = (origin >= 0) & (left >= 0) & (right >= 0)
    ys, xs = np.nonzero(mask)
    weights = np.column_stack((origin[mask], left[mask], right[mask]))
    return ys + low[1], xs + low[0], weights


def paint(areas, current, previous, width, height):
    depth = np.ones((height, width), dtype=np.float32)
    owners = np.full((height, width), -1, dtype=np.int32)
    velocity = np.zeros((height, width, 4), dtype=np.float32)
    color = np.empty((height, width, 3), dtype=np.float32)
    color[:] = BACKGROUND
    for number, face in enumerate(areas):
        region = coverage(current[face], width, height)
        if region is None:
            continue
        ys, xs, mass = region
        z = (mass @ current[face, 2]).astype(np.float32)
        wins = z < depth[ys, xs]
        ys, xs, z, mass = ys[wins], xs[wins], z[wins], mass[wins]
        past = mass @ previous[face]
        depth[ys, xs] = z
        owners[ys, xs] = number
        velocity[ys, xs, 0] = xs + .5 - past[:, 0]
        velocity[ys, xs, 1] = ys + .5 - past[:, 1]
        velocity[ys, xs, 2] = past[:, 2]
        velocity[ys, xs, 3] = 1.0
        # 自制诊断配色依附三角拓扑，明确不是游戏材质。
        color[ys, xs] = diagnostic_color(number, mass)
    return color, depth, owners, velocity


BACKGROUND = (.06, .10, .19)


def diagnostic_color(number, mass):
    palette = np.array([.55, .34, .26]) + .17 * np.sin(number * .73)
    return palette * (.84 + .16 * mass[:, :1])
