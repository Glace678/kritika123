"""【模块职责】实跑本机 HTTP 快门、单任务隔离及无商业素材的 8K PNG。
【上游入口与下游输出】临时工坊端口，导出真实纯 CPU 图像；不访问游戏目录。
【线程模型与不变量】使用自有姿势夹具与最终 PNG 尺寸，下载前磁盘临时文件已清。
【安全修改指南】该证据不是浏览器像素、真实归档或 Windows 原生游戏镜头验收。
"""

from contextlib import contextmanager
from hashlib import sha256
import http.client
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import threading
import time

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "model_viewer_upgrade"))
from p9_workshop import server
from zenith.mesh.native import Surface
from zenith.mesh.rig import Motion
from zenith_motion_view import SESSIONS, open_session

ROUTE = "/zenith/shutter"


def own_motion():
    points = np.array([[-.6, -.6, 0], [.5, -.52, 0], [.17, .66, 0]], dtype=np.float64)
    normals = np.repeat([[0., 0., 1.]], 3, axis=0)
    faces = np.array([[0, 1, 2]], dtype=np.int64)
    morph = np.array([[[0., 0.], [.8, 0.], [0., 1.]]]).reshape((3, 2))
    surface = Surface("Test-owned geometry", "", points, normals, faces, morph,
                      np.ones((3, 1)), np.array([0]), np.array([0]), True)
    skin = np.repeat(np.eye(4)[None, None, :, :], 2, axis=0)
    skin[1, 0, 0, 3] = .17
    return Motion(surface, skin, ("owned",), 30., {"frames": 2})


@contextmanager
def workshop():
    with server() as app:
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        try:
            yield app.server_port
        finally:
            app.shutdown()
            thread.join(timeout=5)


def request(port, path, data=None, status=200):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        if data is None:
            connection.request("GET", path)
        else:
            connection.request("POST", path, json.dumps(data), {"Content-Type": "application/json"})
        response = connection.getresponse()
        body = response.read()
        if response.status != status:
            raise AssertionError((path, response.status, body[:256]))
        return body, response.getheader("Content-Disposition")
    finally:
        connection.close()


def begin(port, selection):
    body, _ = request(port, ROUTE, selection, 202)
    return ROUTE + "/" + json.loads(body)["id"]


def wait_for_image(port, path):
    end = time.monotonic() + 100
    while time.monotonic() < end:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            body = json.loads(response.read())
            if response.status == 200 and body["state"] == "ready":
                return
            assert response.status == 202 and body["state"] == "running", body
        finally:
            connection.close()
        time.sleep(.1)
    raise AssertionError("8K worker did not complete")


def validate_picture(port, path):
    wait_for_image(port, path)
    raw, filename = request(port, path + "/download")
    assert filename == 'attachment; filename="zenith-8k-diagnostic.png"'
    with Image.open(BytesIO(raw)) as image:
        assert image.size == (7680, 4320) and image.mode == "RGB" and image.format == "PNG"
        image.verify()
    assert not list(Path(tempfile.gettempdir()).glob("zenith-shutter-*"))
    return raw


def main():
    motion_token = open_session(own_motion())
    with workshop() as port:
        assert b"shutter-take" in request(port, "/zenith")[0]
        assert b"shutterSelection" in request(port, "/zenith.js")[0]
        selected = {"token": motion_token, "frame": 1, "method": "dqs", "version": "source"}
        pose = json.loads(request(port, f"/zenith/pose/{motion_token}/1/dqs")[0])
        assert pose["motion"]["frame"] == 1 and pose["motion"]["method"] == "dqs"
        invalid = dict(selected, frame=2)
        request(port, ROUTE, invalid, 422)
        path = begin(port, {"demo": True})
        request(port, ROUTE, {"demo": True}, 409)
        started = time.monotonic()
        assert len(json.loads(request(port, "/sample")[0])["bones"]) == 2
        responsive = time.monotonic() - started
        assert responsive < 2.
        sample = validate_picture(port, path)
        source = validate_picture(port, begin(port, dict(selected, frame=0)))
        alternate = validate_picture(port, begin(port, selected))
        assert sha256(alternate).digest() != sha256(source).digest()
        print(f"Owned 8K demos and frames: {len(sample)}, {len(source)}, {len(alternate)} bytes")
    SESSIONS.clear()
    print(f"Three real 8K PNGs; different selected frames; temp cleanup; free HTTP {responsive:.3f}s.")


if __name__ == "__main__":
    main()
