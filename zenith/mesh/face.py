"""【模块职责】提供原创程序头部的方向遮光掩码与精确距离图，不臆造商业角色脸部材质。
【上游入口与下游输出】离线验证和查看器使用单一函数采样 24 个角度，输出物体轮廓、二值掩码及精确 SDF。
【线程模型与不变量】无贴图依赖或 IO；全角周期一致，每一帧都有内外点，保留浮点像素距离。
【安全修改指南（供人类与轻量 AI 阅读）】变更光照或遮罩时回归 24 帧全像素真值；不要以示例替代游戏头部。
"""

import numpy as np

from .edt import atlas


def geometry(size):
    if type(size) is not int or not 16 <= size <= 512:
        raise ValueError("Preview size must be 16–512")
    yy, xx = (np.indices((size, size), dtype=np.float64) + .5) / size * 2.0 - 1.0
    width = .72 - .12 * np.maximum(-yy, 0)
    head = 1.0 - (xx / width)**2 - (yy / .91)**2
    nose = .13 * np.exp(-((xx / .127)**2 + ((yy + .14) / .19)**2))
    contour = head > 0
    depth = .65 * np.sqrt(np.maximum(head, 0)) + nose
    gradient_y, gradient_x = np.gradient(depth, 2 / size)
    normals = np.stack((-gradient_x, -gradient_y, np.ones_like(xx)), axis=2)
    normals /= np.linalg.norm(normals, axis=2, keepdims=True)
    return xx, yy, contour, normals


def shadows(size, count=24):
    if type(count) is not int or not 16 <= count <= 32:
        raise ValueError("Directional set must use 16–32 frames")
    xx, yy, head, normals = geometry(size)
    frames = []
    for angle in np.arange(count) * (2.0 * np.pi / count):
        light = np.asarray((.93 * np.sin(angle), .32, .93 * np.cos(angle)))
        direction = normals @ light
        # 侧灯与背灯保留视觉边界，固定鼻翼和眉沿属于该原创示意模型。
        brow = yy < .62 + .045 * np.cos(9 * xx)
        rim = np.abs(xx) > .83 * (.72 - .12 * np.maximum(-yy, 0))
        lit = (direction > -.055) | (rim & (direction > -.73))
        frames.append(head & brow & lit)
    return head, np.asarray(frames, dtype=bool)


def bake(size, count=24):
    face, masks = shadows(size, count)
    return face, masks, atlas(masks)
