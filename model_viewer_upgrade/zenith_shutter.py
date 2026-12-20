"""【模块职责】把既有工坊的分块 PNG 导出接到本机快门。
【上游入口与下游输出】复用已验证会话，不接收文件或路径；只返回本机临时诊断照。
【线程模型与不变量】HTTP 只冻结选择；单 worker 光栅化，每次至多保留一张有界图。
【安全修改指南（供人类与轻量 AI 阅读）】保留回环守卫、固定尺寸和下载文件名，不发布工坊。
"""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import secrets
import tempfile
import time

from zenith.mesh.dqs import deform
from zenith.mesh.rig import posed
from zenith.optics.studio_camera import StudioAperture, StudioCamera
from zenith.optics.tiled_photo import export, original_scene
from zenith_motion_view import DEFAULT, cache_for, shutter_frame

ROUTE = "/zenith/shutter"
JOB = re.compile(r"/zenith/shutter/([a-f0-9]{32})(/download)?")
MOTION_TOKEN = re.compile(r"[a-f0-9]{32}")
MAX_REPLY = 16 * 1024 * 1024
LIFETIME = 300


def raster(selection, camera, aperture=None):
    reference = None
    if selection is None:
        geometry = original_scene(False)
    else:
        surface, skin, method, reference = selection
        if method == "dqs":
            rendered, _ = deform(surface, skin)
        else:
            rendered = posed(surface, skin)
        geometry = (surface.positions, rendered.positions, rendered.faces)
    with tempfile.TemporaryDirectory(prefix="zenith-shutter-") as folder:
        path = Path(folder) / "diagnostic.png"
        export(path, geometry, 512, 96, reference=reference, camera=camera, aperture=aperture)
        with path.open("rb") as source:
            data = source.read(MAX_REPLY + 1)
    if len(data) > MAX_REPLY:
        raise ValueError("诊断照超过下载上限")
    return data


class Shutter:
    def __init__(self):
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="zenith-shutter")
        self.current = None

    def close(self):
        self.worker.shutdown(wait=True, cancel_futures=True)
        self.current = None

    def job(self):
        if self.current is not None:
            _, future, expires = self.current
            if future.done() and time.monotonic() >= expires:
                self.current = None
        return self.current

    def start(self, selection, camera=None, aperture=None):
        current = self.job()
        if current is not None and not current[1].done():
            return None
        token = secrets.token_hex(16)
        future = self.worker.submit(raster, selection, camera, aperture)
        self.current = (token, future, time.monotonic() + LIFETIME)
        return token


def relay(handler, status, **data):
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    return handler.reply(body, "application/json", status)


def decode(data, cache=DEFAULT):
    if not isinstance(data, dict):
        raise ValueError("只能指定已验证帧")
    if data == {"demo": True} and data["demo"] is True:
        return None
    if set(data) != {"token", "frame", "method", "version"}:
        raise ValueError("只能指定已验证帧")
    token = data["token"]
    frame = data["frame"]
    if not isinstance(token, str) or MOTION_TOKEN.fullmatch(token) is None or type(frame) is not int:
        raise ValueError("无效的动作帧")
    return shutter_frame(token, frame, data["method"], data["version"], cache)


def post(handler):
    if handler.path != ROUTE:
        return False
    if handler.headers.get_content_type() != "application/json":
        relay(handler, 415, error="快门只接收本机控件的 JSON")
        return True
    try:
        size = int(handler.headers.get("Content-Length", "-1"))
        if not 2 <= size <= 256:
            relay(handler, 413, error="快门请求超出限制")
            return True
        body = handler.rfile.read(size)
        if len(body) != size:
            raise ValueError("截断的快门请求")
        shot = json.loads(body)
        if not isinstance(shot, dict):
            raise ValueError("Expected studio options")
        camera = None
        if "camera" in shot:
            camera = StudioCamera.parse(shot.pop("camera"))
        aperture = None
        if "aperture" in shot:
            if camera is None:
                raise ValueError("Aperture requires a studio camera")
            aperture = StudioAperture.parse(shot.pop("aperture"))
        selection = decode(shot, cache_for(handler.server))
        token = handler.server.shutter.start(selection, camera, aperture)
        if token is None:
            relay(handler, 409, error="已有诊断照正在生成")
        else:
            relay(handler, 202, id=token)
    except (ValueError, TypeError, RecursionError, ArithmeticError):
        relay(handler, 422, error="已验证帧无效或过期；请重新打开动作")
    return True


def get(handler):
    match = JOB.fullmatch(handler.path)
    if match is None:
        return False
    shutter = handler.server.shutter
    current = shutter.job()
    if current is None or current[0] != match[1]:
        relay(handler, 404, error="诊断照已过期或已替换")
    elif not current[1].done():
        relay(handler, 202, state="running")
    else:
        completed(handler, current, match[2] is not None)
    return True


def completed(handler, current, download):
    try:
        data = current[1].result()
    except (ValueError, OSError, ArithmeticError, RuntimeError):
        relay(handler, 422, error="几何超出离屏诊断限制或导出失败")
        return
    if download:
        handler.reply(data, "image/png", download="zenith-8k-diagnostic.png")
    else:
        relay(handler, 200, state="ready")
