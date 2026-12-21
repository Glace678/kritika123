"""【职责】在普通线性 SDR 上独立计算 Oklab、Machado 外观模拟与宿主已标记语义的替代显示。
【上下游】RGB 与显式危险/安全覆盖入；只处理显示，不从颜色、贴图名字或未来输入猜游戏含义。
【不变量】色觉模拟与补偿是不同操作。数值测量不是用户研究，不能保证任何人都能辨认。
【修改指南】原数据、无障碍视觉模式、模拟后的感知距离和形状编码分别报告。
"""

import numpy as np

VISION = ("standard", "protan", "deutan", "tritan")
M1 = np.array(
    [
        [0.4122214708, 0.5363325363, 0.0514459929],
        [0.2119034982, 0.6806995451, 0.1073969566],
        [0.0883024619, 0.2817188376, 0.6299787005],
    ]
)
M2 = np.array(
    [
        [0.2104542553, 0.793617785, -0.0040720468],
        [1.9779984951, -2.428592205, 0.4505937099],
        [0.0259040371, 0.7827717662, -0.808675766],
    ]
)
INV1 = np.linalg.inv(M1)
INV2 = np.linalg.inv(M2)
MODELS = np.array(
    [
        np.eye(3),
        [
            [0.152286, 1.052583, -0.204868],
            [0.114503, 0.786281, 0.099216],
            [-0.003882, -0.048116, 1.051998],
        ],
        [
            [0.367322, 0.860646, -0.227968],
            [0.280085, 0.672501, 0.047413],
            [-0.011820, 0.042940, 0.968881],
        ],
        [
            [1.255528, -0.076749, -0.178779],
            [-0.078411, 0.930809, 0.147602],
            [0.004733, 0.691367, 0.303900],
        ],
    ]
)
LUMA = np.array([0.2126, 0.7152, 0.0722])
PALETTES = {
    1: ([0.93, 0.56, 0.045], [0.027, 0.18, 0.42]),
    2: ([0.93, 0.56, 0.045], [0.027, 0.18, 0.42]),
    3: ([0.89, 0.54, 0.355], [0.022, 0.155, 0.095]),
}


def linear(s):
    s = np.asarray(s, dtype=float)
    return np.where(s <= 0.04045, s / 12.92, ((s + 0.055) / 1.055) ** 2.4)


def srgb(c):
    c = np.clip(c, 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def lab(rgb):
    return np.cbrt(np.maximum(np.asarray(rgb) @ M1.T, 0)) @ M2.T


def unlab(x):
    return np.clip(((x @ INV2.T) ** 3) @ INV1.T, 0, 1)


def perceived(c, mode):
    return np.clip(np.asarray(c) @ MODELS[mode].T, 0, 1)


def corrected(rgb, tag, mode, amount):
    src = np.clip(rgb, 0, 1)
    if mode == 0 or amount == 0:
        return src.copy()
    original = lab(src)
    error = np.linalg.norm(
        original[..., 1:] - lab(perceived(src, mode))[..., 1:], axis=-1
    )
    angle = np.clip(4 * error, 0, 1) * amount * (0.58, -0.48, 0.82)[mode - 1]
    a, b = original[..., 1].copy(), original[..., 2].copy()
    original[..., 1] = np.cos(angle) * a - np.sin(angle) * b
    original[..., 2] = np.sin(angle) * a + np.cos(angle) * b
    result = unlab(original)
    for role, palette in zip((1, 2), PALETTES[mode], strict=True):
        edge = np.clip(tag[..., 2:3], 0, 1)
        luminance = float(perceived(palette, mode) @ LUMA)
        ink = float((1.05 / (luminance + 0.05)) >= ((luminance + 0.05) / 0.05))
        pick = np.array(palette) * (1 - edge) + ink * edge
        mix = np.clip(tag[..., 0:1], 0, 1) * amount * (np.rint(tag[..., 1:2]) == role)
        result = result * (1 - mix) + pick * mix
    return result


def protected(candidate, previous, dt, rate=0.36):
    prev = np.clip(previous, 0, 1)
    rise = (candidate - prev) @ LUMA
    level = candidate @ LUMA
    blend = (0.14 * np.clip((rise - 0.12) * 4, 0, 1))[..., None]
    warm = level[..., None] * np.array([1.0, 0.9, 0.75])
    target = (1 - blend) * candidate + blend * warm
    step = np.clip(rate, 0.12, 0.36) * np.clip(dt, 0, 1 / 15)
    return prev + np.clip(target - prev, -step, step)


def contrast(a, b):
    y1 = np.asarray(a) @ LUMA
    y2 = np.asarray(b) @ LUMA
    return float((max(y1, y2) + 0.05) / (min(y1, y2) + 0.05))
