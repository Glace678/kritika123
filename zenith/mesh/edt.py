"""【模块职责】以精确整数交点构建可分离抛物下包络，输出像素中心的有向欧氏距离。
【上游入口与下游输出】面部遮光二值掩码进入 signed；布尔掩码必须同时包含内外像素。
【线程模型与不变量】不卷积、不扩散；单行每条抛物线入栈和出栈至多一次，整帧 O(W H)。
【安全修改指南（供人类与轻量 AI 阅读）】修改边界定义先补全全像素暴力真值与空集、窄图负对照。
"""

import numpy as np


def crossing(row, before, after):
    rise = row[after] + after * after - row[before] - before * before
    run = 2 * (after - before)
    return -((-rise) // run)


def parabola_row(row):
    # -1 表示没有有限源点；非负数是已有另一方向的平方距离。
    hull = []
    starts = []
    for index, value in enumerate(row):
        if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
            raise ValueError("Expected finite distance row")
        if value < 0:
            continue
        begin = 0
        while hull:
            begin = crossing(row, hull[-1], index)
            if begin > starts[-1]:
                break
            hull.pop()
            starts.pop()
        if not hull:
            begin = 0
        if begin < len(row):
            hull.append(index)
            starts.append(begin)
    if not hull:
        return [-1] * len(row)
    result = [0] * len(row)
    for layer, seed in enumerate(hull):
        stop = len(row) if layer + 1 == len(hull) else starts[layer + 1]
        for column in range(starts[layer], stop):
            delta = column - seed
            result[column] = delta * delta + row[seed]
    return result


def checked_mask(sites):
    array = np.asarray(sites)
    if array.ndim != 2 or array.dtype != bool or not all(0 < dim <= 4096 for dim in array.shape):
        raise ValueError("Distance transform needs a nonempty 2D Boolean image")
    if array.size > 4_194_304:
        raise ValueError("Distance image exceeds private processing bound")
    return array


def axis_pass(values):
    output = np.empty_like(values, dtype=np.int32)
    for index, row in enumerate(values):
        output[index] = parabola_row(row.tolist())
    return output


def squared(sites):
    mask = checked_mask(sites)
    if not np.any(mask):
        raise ValueError("Empty set of distance sites")
    field = np.where(mask, 0, -1).astype(np.int32)
    return axis_pass(axis_pass(field).T).T.copy()


def signed(sites):
    mask = checked_mask(sites)
    if not np.any(mask) or np.all(mask):
        raise ValueError("Signed distances require both inside and outside pixels")
    inward = squared(~mask)
    outward = squared(mask)
    distance = np.sqrt(np.where(mask, inward, outward).astype(np.float64))
    return np.where(mask, distance, -distance)


def atlas(masks):
    frames = np.asarray(masks)
    if frames.ndim != 3 or not 16 <= len(frames) <= 32:
        raise ValueError("Use 16–32 explicitly supplied evenly spaced full-turn masks")
    output = np.empty(frames.shape, dtype=np.float64)
    for index, frame in enumerate(frames):
        output[index] = signed(frame)
    return output


def phase_sample(frames, degrees):
    if len(frames) < 2 or not np.isfinite(float(degrees)):
        raise ValueError("Invalid directional field")
    wrapped = float(degrees) % 360.0
    if wrapped >= 360.0:
        wrapped = 0.0
    angle = wrapped * len(frames) / 360.0
    base = int(angle)
    index = base % len(frames)
    factor = angle - base
    return (1.0 - factor) * frames[index] + factor * frames[(index + 1) % len(frames)]
