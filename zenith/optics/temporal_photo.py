"""【模块职责】将真实脸会话的指定相邻帧送进离线摄影模式，统一深度拒绝与切镜。
【上游入口与下游输出】回环工坊的明示选择，返回内存PNG与可见的实际历史统计。
【线程模型与不变量】不维护共享历史状态；按帧身份决定切镜，绝不对跳帧借历史。
【安全修改指南（供人类与轻量 AI 阅读）】保持默认关闭；这是诊断颜色，不是原作材质。
"""

import base64
import io

import numpy as np
from PIL import Image

from zenith.mesh.rig import mesh_at
from .contracts import VERTEX_ES
from .dense_motion import paint, projected
from .egl32 import Context
from .temporal_reference import rgba, sequence, shader

PHOTO_SIZE = (1000, 640)


def resolve_source():
    text = shader()
    old = "historicalAllowed(prior,vec2(domain()),depth,back,DEPTH_THRESHOLD,CAMERA_CUT)"
    new = "historicalAllowed(prior,vec2(domain()),direction.z,back,DEPTH_THRESHOLD,CAMERA_CUT)"
    if text.count(old) != 1:
        raise ValueError("Temporal shader history ABI changed")
    return text.replace(old, new).replace("accepted && direction.w > 0.0",
                                         "accepted && direction.w > 0.0 && depth < 1.0")


def history(current, past):
    colors, depths, _, velocities = current
    previous_colors, previous_depths = past
    names = {"currentColor": rgba(colors), "oldColor": rgba(previous_colors), "velocity": velocities,
             "currentDepth": rgba(depths), "oldDepth": rgba(previous_depths)}
    with Context() as context:
        result, times = context.draw(VERTEX_ES, resolve_source(), names, *PHOTO_SIZE, 1, 1)
        renderer = context.renderer
    pixels = result[:, :, 0]
    if not np.isfinite(pixels).all():
        raise ValueError("Nonfinite temporal photograph")
    if np.any((depths == 1.) & (pixels[:, :, 3] != 0.)):
        raise ValueError("Uncovered pixels incorrectly accepted history")
    return pixels[:, :, :3], int(np.count_nonzero(pixels[:, :, 3])), renderer, times[0]


def photo(motion, frame, previous, enabled):
    offsets = sequence()
    current = mesh_at(motion, frame)
    points = projected(motion, current, PHOTO_SIZE, offsets[frame % 16])
    mode = "off"
    prior = points
    if enabled:
        mode = "cut"
        if previous + 1 == frame and previous >= 0:
            mode = "temporal"
            old_mesh = mesh_at(motion, previous)
            prior = projected(motion, old_mesh, PHOTO_SIZE, offsets[previous % 16])
    rgba_frame = paint(current.faces, points, prior, *PHOTO_SIZE)
    values, retained, renderer, elapsed = rgba_frame[0], 0, None, None
    if mode == "temporal":
        previous_frame = paint(current.faces, prior, prior, *PHOTO_SIZE)
        values, retained, renderer, elapsed = history(rgba_frame, previous_frame[:2])
    image = np.rint(np.clip(values[::-1], 0., 1.) * 255.).astype(np.uint8)
    stream = io.BytesIO()
    Image.fromarray(image).save(stream, "PNG")
    return {"image": base64.b64encode(stream.getvalue()).decode("ascii"), "mode": mode, "frame": frame,
            "prior": previous, "historyPixels": retained, "driver": renderer, "resolveNs": elapsed}
