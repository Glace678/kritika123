"""【模块职责】从同一三维密度沿 ±XYZ 六向烘焙光学厚度，再沿镜头射线合成粒子卡。
【上下游】非负密度/温度进；两张 RGB 响应图和 opacity/平均深度/热信息出。
【不变量】入射光和透射均在线性空间；混合前保留预乘光强，不将贴片叫作实时三维体画。
【修改指南】这是单次消光/散射的教学近似；特定场景需权利人提供真实美术和光照。
"""

import numpy as np


def optical_response(tau, axis, negative):
    values = np.flip(tau, axis) if negative else tau
    transmission = np.exp(-(np.cumsum(values, axis=axis) - 0.5 * values))
    return np.flip(transmission, axis) if negative else transmission


def bake(density, heat):
    tau = density * (8.0 / density.shape[0])
    along = np.cumsum(tau, axis=0) - tau
    weight = np.exp(-along) * (-np.expm1(-tau))
    opacity = weight.sum(axis=0)
    height, width = opacity.shape
    sheets = []
    for reverse in (True, False):
        responses = [(weight * optical_response(tau, axis, reverse)).sum(axis=0) for axis in (2, 1, 0)]
        sheets.append(np.stack(responses + [opacity], axis=-1))
    z = (np.arange(len(density)) + 0.5) / len(density)
    mass = np.maximum(opacity, 1e-14)
    mean = (weight * z[:, None, None]).sum(axis=0) / mass
    warm = (weight * heat).sum(axis=0) / mass
    summary = np.stack((opacity, mean, warm, np.ones((height, width))), axis=-1)
    return tuple(sheets + [summary])


def scene_depth(height, width):
    y, x = np.indices((height, width), dtype=float)
    x = (x + 0.5) / width
    y = (y + 0.5) / height
    depth = np.full((height, width), 1.0)
    depth[(x > 0.63 + 0.06 * y) & (y > 0.18) & (y < 0.79)] = 0.11
    floor = (y > 0.72) & (y < 0.90) & (x < 0.58)
    depth[floor] = 0.64 - 0.54 * (y[floor] - 0.72) / 0.18
    return depth


def workshop_atlas(path, cards):
    import struct

    pos, neg, material = cards
    h, w = material.shape[:2]
    values = np.concatenate((pos[..., :3], neg[..., :3], material[..., :3]), axis=-1)
    packed = np.rint(255 * np.clip(values, 0, 1)).astype("u1")
    with path.open("xb") as stream:
        stream.write(b"P18SWAY1" + struct.pack("<HH", w, h))
        stream.write(packed.tobytes())
