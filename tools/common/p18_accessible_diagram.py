"""【职责】只生成非闪烁、无人物资料的静态危险/安全形状对照；不把作者遮罩冒称原版语义。"""

import numpy as np
from .p18_accessible_colour import linear


def source(w=216, h=124):
    y, x = np.mgrid[0:h, 0:w]
    base = np.zeros((h, w, 4), float)
    base[..., 3] = 1
    base[..., :3] = linear(np.array([0.13, 0.20, 0.26])) + 0.008 * y[..., None] / h
    tag = np.zeros_like(base)
    spots = []
    for role, cx in ((1, int(w * 0.27)), (2, int(w * 0.73))):
        cy = int(h * 0.51)
        dx = x - cx
        dy = y - cy
        r = np.hypot(dx, dy)
        theta = np.arctan2(dy, dx)
        rad = min(w * 0.153, h * 0.29)
        area = r < rad
        # The centre icon and silhouette, not colour alone, identify meaning; no dense stripes.
        if role == 1:
            icon = ((abs(dx) < 2) & (dy > -0.39 * rad) & (dy < 0.11 * rad)) | (
                (dx**2 + (dy - 0.29 * rad) ** 2) < 7
            )
            outline = (
                (r > rad - 4)
                & area
                & ((np.floor((theta + np.pi) * 6 / np.pi).astype(int) % 2) == 0)
            )
            tone = np.array([0.57, 0.22, 0.16])
        else:
            mark1 = (
                (abs(dy - 0.72 * dx - 0.12 * rad) < 2) & (dx < 0) & (dx > -0.31 * rad)
            )
            mark2 = (
                (abs(dy + 0.97 * dx - 0.12 * rad) < 2) & (dx >= 0) & (dx < 0.39 * rad)
            )
            icon = mark1 | mark2
            outline = (r > rad - 3) & area
            tone = np.array([0.18, 0.41, 0.27])
        base[area, :3] = linear(tone)
        base[outline | icon, :3] = linear([0.87, 0.85, 0.73])
        tag[area, 0] = 1
        tag[area, 1] = role
        tag[outline | icon, 2] = 1
        spots.append((cy, int(cx + rad * 0.55)))
    return base, tag, spots
