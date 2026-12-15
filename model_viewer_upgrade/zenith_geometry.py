"""【模块职责】把真实本机 FE126 独立预览、曲率升维和原创 SDF 接进既有工坊 HTTP 入口。
【上游入口与下游输出】p9_workshop 先核回环，再调用 get/post；仅收用户选定的文件字节，返回临时 JSON。
【线程模型与不变量】无路径浏览、无上传到网外、无运行时资源替换；计算失败时不给出伪造替代结果。
【安全修改指南（供人类与轻量 AI 阅读）】保留源 Host/Origin 检查和请求上限，联测 GET/POST 与旧路由。
"""

import base64
from functools import lru_cache
import json
from pathlib import Path

import numpy as np
from kritika_skin_addon import NativeLayoutError

from zenith.mesh.analytic import sphere
from zenith.mesh.face import bake
from zenith.mesh.native import Surface, read_surface
from zenith.mesh.oct import outline
from zenith.mesh.refine import refine

ROOT = Path(__file__).resolve().parent
ASSETS = {"/zenith": ("zenith.html", "text/html; charset=utf-8"),
          "/zenith.js": ("zenith_view.js", "application/javascript"),
          "/zenith-ui.css": ("zenith_ui.css", "text/css; charset=utf-8")}
BODY_LIMIT = 4_194_304
VERTEX_LIMIT = 12_000
FACE_LIMIT = 20_000


def reply(handler, payload, status=200):
    body = json.dumps(payload, allow_nan=False, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    handler.reply(body, "application/json", status)


def packed(model):
    vertices = model.positions
    positions = vertices - (vertices.min(axis=0) + vertices.max(axis=0)) * .5
    size = float(np.linalg.norm(np.ptp(vertices, axis=0)))
    if not np.isfinite(size) or size <= 0:
        raise ValueError("Invalid preview bounds")
    codes, diagnostic = outline(vertices, model.faces, model.normals)
    raw_arrays = (positions / size, model.normals, model.faces, model.uv, codes)
    return {"name": model.name, "sourceSha256": model.source, "vertices": len(vertices),
            "triangles": len(model.faces), "skinnedSource": model.has_skin, "outline": diagnostic,
            "positions": raw_arrays[0].ravel().tolist(), "normals": raw_arrays[1].ravel().tolist(),
            "indices": raw_arrays[2].ravel().tolist(), "uv": raw_arrays[3].ravel().tolist(),
            "oct": raw_arrays[4].ravel().tolist()}


@lru_cache(maxsize=1)
def sample():
    positions, faces, coords = sphere(20, 44)
    weights = np.ones((len(positions), 1), dtype=np.float64)
    material = np.zeros(len(faces), dtype=np.int64)
    bones = np.empty(0, dtype=np.int64)
    surface = Surface("原创几何样例", "", positions, positions, faces, coords, weights, bones, material, False)
    return {"source": packed(surface), "refined": None, "scope": "original procedural sphere"}


@lru_cache(maxsize=1)
def face_preview():
    head, _, field = bake(64)
    return {"scope": "original procedural face, not a native character material",
            "width": head.shape[1], "height": head.shape[0], "frames": len(field), "degrees": 360 / len(field),
            "head": base64.b64encode(head.astype(np.uint8).tobytes()).decode("ascii"),
            "littleEndianFloat32": base64.b64encode(field.astype("<f4").tobytes()).decode("ascii")}


def get(handler):
    path = handler.path
    if path in ASSETS:
        filename, kind = ASSETS[path]
        handler.reply((ROOT / filename).read_bytes(), kind)
    elif path == "/zenith/sample":
        reply(handler, sample())
    elif path == "/zenith/face":
        reply(handler, face_preview())
    else:
        return False
    return True


def inspect(blob, refine_geometry):
    source = read_surface(blob)
    if len(source.positions) > VERTEX_LIMIT or len(source.faces) > FACE_LIMIT:
        raise ValueError("Viewer is limited to 12,000 vertices or 20,000 triangles")
    info = {"scope": "local source geometry preview only; no bind matrices or engine resource overwrite",
            "source": packed(source), "refined": None}
    if refine_geometry:
        output, audit = refine(source)
        info["refined"] = packed(output)
        info["audit"] = audit
    return info


def post(handler):
    route = handler.path
    if route not in ("/zenith/inspect", "/zenith/refine"):
        return False
    if handler.headers.get_content_type() != "application/octet-stream":
        reply(handler, {"error": "请选择本机 FE126 二进制网格文件"}, 415)
        return True
    try:
        length = int(handler.headers.get("Content-Length", "-1"))
        if not 12 <= length <= BODY_LIMIT:
            reply(handler, {"error": "网格大小须为 12 字节至 4 MiB"}, 413)
            return True
        data = handler.rfile.read(length)
        if len(data) != length:
            raise ValueError("Incomplete local request")
        reply(handler, inspect(data, route.endswith("/refine")))
    except (ValueError, NativeLayoutError, ArithmeticError):
        reply(handler, {"error": "网格结构、拓扑或法线未通过核验。未生成替代内容。"}, 422)
    return True
