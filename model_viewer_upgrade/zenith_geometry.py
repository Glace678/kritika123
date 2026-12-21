"""【模块职责】把真实本机 FE126 独立预览、曲率升维和原创 SDF 接进既有工坊 HTTP 入口。
【上游入口与下游输出】p9_workshop 先核回环，再调用 get/post；仅收用户选定的文件字节，返回临时 JSON。
【线程模型与不变量】无路径浏览、无上传到网外、无运行时资源替换；计算失败时不给出伪造替代结果。
【安全修改指南（供人类与轻量 AI 阅读）】保留源 Host/Origin 检查和请求上限，联测 GET/POST 与旧路由。
"""

import base64
from functools import lru_cache
import json
import re
import zipfile
from pathlib import Path

import numpy as np
from kritika_skin_addon import NativeLayoutError

from zenith.mesh.analytic import sphere
from zenith.mesh.face import bake
from zenith.mesh.native import Surface, read_surface
from zenith.mesh.oct import outline
from zenith.mesh.refine import refine
import zenith_motion_view as motion_view
from zenith_expressions import identify
from zenith_face_material import atlas_payload, attachment

ROOT = Path(__file__).resolve().parent
ASSETS = {"/zenith/night": ("zenith_night.html", "text/html; charset=utf-8"),
          "/zenith-night.js": ("zenith_night.js", "application/javascript"),
          "/zenith": ("zenith.html", "text/html; charset=utf-8"),
          "/zenith/life": ("life.html", "text/html; charset=utf-8"),
          "/zenith-life.js": ("life.js", "application/javascript"),
          "/zenith/scene-strike": ("zenith_scene.html", "text/html; charset=utf-8"),
          "/zenith-scene.js": ("zenith_scene.js", "application/javascript"),
          "/zenith-lod-camera.js": ("zenith_lod_camera.js", "application/javascript"),
          "/zenith.js": ("zenith_view.js", "application/javascript"),
          "/zenith-ui.css": ("zenith_ui.css", "text/css; charset=utf-8"),
          "/zenith-optics.js": ("zenith_optics.js", "application/javascript"),
          "/zenith-temporal-live.js": ("zenith_temporal_live.js", "application/javascript"),
          "/zenith-render.js": ("zenith_render.js", "application/javascript"),
          "/zenith-frame-mpc.js": ("zenith_frame_mpc.js", "application/javascript"),
          "/zenith-orca-room.js": ("zenith_orca_room.js", "application/javascript"),
          "/zenith-particle-tiles.js": ("zenith_particle_tiles.js", "application/javascript"),
          "/zenith-face-style.js": ("zenith_face_style.js", "application/javascript"),
          "/zenith-planck.js": ("zenith_planck.js", "application/javascript"),
          "/zenith-planck-curve.js": ("zenith_planck_curve.js", "application/javascript"),
          "/zenith-authored-weather.js": ("zenith_authored_weather.js", "application/javascript"),
          "/zenith-daylight.js": ("zenith_daylight.js", "application/javascript"),
          "/zenith-meshlet.js": ("zenith_meshlet.js", "application/javascript"),
          "/zenith-shadow.js": ("zenith_shadow.js", "application/javascript")}
PHASE18_VIEW_PARTS = (
    "camera", "dyes", "faces", "feedback", "motion",
    "optics_pass", "photo", "scenes", "session", "shaders",
    "surface_pass", "viewport", "wire",
)
ASSETS.update({
    "/zenith-view-" + part.replace("_", "-") + ".js":
        ("zenith_view_" + part + ".js", "application/javascript; charset=utf-8")
    for part in PHASE18_VIEW_PARTS
})
OPTICS_ROOT = ROOT.parent / "zenith" / "optics"
BODY_LIMIT = 4_194_304
VERTEX_LIMIT = 12_000
FACE_LIMIT = 20_000


def reply(handler, payload, status=200):
    body = json.dumps(payload, allow_nan=False, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    handler.reply(body, "application/json", status)


def reference_frame(vertices):
    center = (vertices.min(axis=0) + vertices.max(axis=0)) * .5
    size = float(np.linalg.norm(np.ptp(vertices, axis=0)))
    return center, size


def packed(model, frame=None):
    vertices = model.positions
    center, size = reference_frame(vertices) if frame is None else frame
    positions = vertices - center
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


TEMPORAL = re.compile(r"/zenith/temporal-photo/([0-9a-f]{32})/([0-9]{1,3})/(-1|[0-9]{1,3})/(on|off)")


def temporal_photo(handler):
    match = TEMPORAL.fullmatch(handler.path)
    if match is None or not getattr(handler.server, "zenith_temporal_photo", False):
        return reply(handler, {"error": "Temporal photograph not authorized"}, 404)
    from zenith.optics.temporal_photo import photo

    token, number, older, mode = match.groups()
    try:
        motion = motion_view.temporal_subject(token, motion_view.cache_for(handler.server))
        current, prior = int(number), int(older)
        if not 0 <= current < len(motion.skin) or not -1 <= prior < len(motion.skin):
            raise ValueError("Frame outside authorized clip")
        result = photo(motion, current, prior, mode == "on")
    except (ValueError, RuntimeError, OSError):
        return reply(handler, {"error": "Temporal photograph rejected or software backend unavailable"}, 422)
    return reply(handler, result)


def get(handler):
    path = handler.path
    if path in ASSETS:
        filename, kind = ASSETS[path]
        handler.reply((ROOT / filename).read_bytes(), kind)
        return True
    if path == "/zenith/shadow-source":
        sources = {name: (OPTICS_ROOT / leaf).read_text(encoding="utf-8")
                   for name, leaf in (("math", "optics_math.hlsl"), ("shadow", "shadow_math.hlsl"))}
        reply(handler, sources)
        return True
    if path == "/zenith/lighting-source":
        files = {"math": "optics_math.hlsl", "spatial": "spatial_math.hlsl", "cel": "cel_math.hlsl",
                 "temporal": "temporal_math.hlsl"}
        reply(handler, {key: (OPTICS_ROOT / file).read_text(encoding="utf-8") for key, file in files.items()})
        return True
    if path == "/zenith/expressions":
        config = handler.server.zenith_expressions
        reply(handler, config[0] if config is not None else {"entries": []})
        return True
    if path == "/zenith/face-material-atlas":
        return face_material_asset(handler, atlas=True)
    if path == "/zenith/face-material-shader":
        return face_material_asset(handler, atlas=False)
    if path == "/zenith/sample":
        reply(handler, sample())
        return True
    if path == "/zenith/face":
        reply(handler, face_preview())
        return True
    if path.startswith("/zenith/pose/"):
        fetch_pose(handler, path)
        return True
    if path.startswith("/zenith/temporal-photo/"):
        temporal_photo(handler)
        return True
    if path == "/zenith/recovery-status":
        state = {"enabled": getattr(handler.server, "zenith_recovery", None) is not None}
        if getattr(handler.server, "zenith_temporal_photo", False):
            state["temporalPhoto"] = True
        reply(handler, state)
        return True
    if path == "/zenith/recovered":
        recovered(handler)
        return True
    return False


def face_material_asset(handler, atlas):
    if handler.server.zenith_face_material is None:
        reply(handler, {"error": "No authorized offline face material"}, 404)
    elif atlas:
        reply(handler, atlas_payload())
    else:
        source = (ROOT / "zenith_face_material.glsl").read_bytes()
        handler.reply(source, "text/plain; charset=utf-8")
    return True


def attach_face_material(handler, data, motion, action):
    material = handler.server.zenith_face_material
    if material is None:
        return
    sha = handler.server.zenith_expressions[0]["source_sha256"]
    try:
        binding = attachment(material, motion.report, data, sha, action, True, "source")
    except (ValueError, ArithmeticError):
        # The old geometry must remain available if a particular pose is not eligible.
        return
    if binding is not None:
        data["motion"]["faceMaterial"] = binding


def send_motion(handler, data, token):
    motion = motion_view.cache_for(handler.server).get(token)[1]
    action = identify(handler.server.zenith_expressions, motion)
    if action is not None:
        data["motion"]["photoAction"] = action
        attach_face_material(handler, data, motion, action)
    return reply(handler, data)


def recovered(handler):
    proof = getattr(handler.server, "zenith_recovery", None)
    if proof is None:
        reply(handler, {"error": "未授权归档动作；使用启动时的只读选择配置"}, 404)
        return
    original, calibration = proof
    cache = motion_view.cache_for(handler.server)
    try:
        token = motion_view.open_session(original, cache)
        data = motion_view.preview(token, 0, packed, reference_frame, cache=cache)
        data["calibration"] = calibration
        data["sourceSha256"] = original.report["sourceSha256"]
        send_motion(handler, data, token)
    except (ValueError, ArithmeticError, np.linalg.LinAlgError):
        reply(handler, {"error": "已授权的归档动作未通过本机几何约束"}, 422)


def fetch_pose(handler, path):
    match = motion_view.ID.fullmatch(path)
    if match is None:
        reply(handler, {"error": "无效帧请求"}, 404)
        return
    cache = motion_view.cache_for(handler.server)
    try:
        token, index, mode = match.groups()
        data = motion_view.preview(token, int(index), packed, reference_frame, mode or "lbs", cache)
        send_motion(handler, data, token)
    except motion_view.MissingMotion:
        if cache.limit is not None:
            reply(handler, {"error": "动作已释放，请重新打开。", "code": "motion-gone"}, 404)
        else:
            reply(handler, {"error": "动作未加载、过期或帧超界"}, 422)
    except (ValueError, ArithmeticError):
        reply(handler, {"error": "动作未加载、过期或帧超界"}, 422)


def inspect(blob, refine_geometry):
    source = read_surface(blob)
    if len(source.positions) > VERTEX_LIMIT or len(source.faces) > FACE_LIMIT:
        raise ValueError("Viewer is limited to 12,000 vertices or 20,000 triangles")
    frame = reference_frame(source.positions)
    info = {"scope": "local source geometry preview only; no bind matrices or engine resource overwrite",
            "source": packed(source, frame), "refined": None}
    if refine_geometry:
        output, audit = refine(source)
        info["refined"] = packed(output, frame)
        info["audit"] = audit
    return info


def load_motion(handler):
    route = handler.path
    if handler.headers.get_content_type() != "application/octet-stream":
        reply(handler, {"error": "请选择同代网格、骨骼和机主动作描述 ZIP"}, 415)
        return True
    try:
        size = int(handler.headers.get("Content-Length", "-1"))
        if not 256 <= size <= motion_view.MAX_ZIP:
            reply(handler, {"error": "动作 ZIP 大小须为 256 字节至 8 MiB"}, 413)
            return True
        data = handler.rfile.read(size)
        if len(data) != size:
            raise ValueError("Incomplete local ZIP")
        index = motion_view.ATTACHMENTS.index(route)
        cache = motion_view.cache_for(handler.server)
        token = motion_view.model(data, index, cache)
        data = motion_view.preview(token, 0, packed, reference_frame, cache=cache)
        send_motion(handler, data, token)
    except (ValueError, KeyError, TypeError, ArithmeticError, zipfile.BadZipFile, NativeLayoutError):
        reply(handler, {"error": "动作描述、网格或骨骼校验不通过"}, 422)
    return True


def author_lod(raw):
    from zenith.mesh.lod_preview import load

    scope, models, texture, frames, times, slots = load(raw)
    frame = reference_frame(models[0].positions)
    levels = [packed(model, frame) for model in models]
    origin, span = frame
    normalized = (models[0].positions - origin) / span
    bounds = [normalized.min(axis=0).tolist(), normalized.max(axis=0).tolist()]
    result = dict(source=levels[0], refined=None, lod=levels, lodScope=scope, lodBounds=bounds)
    if frames is not None:
        result["lodPoses"] = [pose_view(levels, models, frame) for models in frames]
    if times is not None:
        result["lodTimesMs"] = times
    if slots is not None:
        result["lodSlots"] = slots
    if texture is not None:
        blob, size = texture
        result["lodTexture"] = dict(png=base64.b64encode(blob).decode("ascii"), size=size)
    return result


def pose_view(levels, models, frame):
    origin, span = frame
    geometry = []
    for level, model in zip(levels, models, strict=True):
        points = (model.positions - origin) / span
        code, _ = outline(model.positions, model.faces, model.normals)
        geometry.append(dict(positions=points.ravel().tolist(), normals=model.normals.ravel().tolist(),
                             oct=code.ravel().tolist()))
    points = (models[0].positions - origin) / span
    bounds = [points.min(axis=0).tolist(), points.max(axis=0).tolist()]
    return dict(levels=geometry, bounds=bounds)


def post(handler):
    route = handler.path
    if route in motion_view.ATTACHMENTS:
        return load_motion(handler)
    if route not in ("/zenith/inspect", "/zenith/refine", "/zenith/author-lod"):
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
        if route == "/zenith/author-lod":
            return reply_lod(handler, data)
        reply(handler, inspect(data, route.endswith("/refine")))
    except (ValueError, NativeLayoutError, ArithmeticError):
        reply(handler, {"error": "网格结构、拓扑或法线未通过核验。未生成替代内容。"}, 422)
    return True


def reply_lod(handler, data):
    try:
        reply(handler, author_lod(data))
    except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError, zipfile.BadZipFile):
        reply(handler, {"error": "作者 LOD 包未通过校验，未显示档位。"}, 422)
    return True
