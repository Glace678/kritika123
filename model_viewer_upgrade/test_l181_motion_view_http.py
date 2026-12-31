"""【模块职责】验证 p18_motion_view 的 HTTP 契约、边界 404 与后端/序列化异常 JSON 错误响应。
【上游入口与下游输出】通过标准库 HTTPServer 挂载 p18_motion_view.get，使用模拟 Room 覆盖 22+ 场景。
【线程模型与不变量】无 numpy 依赖；后台回环线程在 tearDown 中关闭，所有故障均不得触发连接断连。
【修改指南】修改视图分发或错误码契约后运行 python3 -m unittest model_viewer_upgrade/test_l181_motion_view_http.py。
"""

import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest

_MODULE_DIR = str(Path(__file__).resolve().parent)
if _MODULE_DIR not in sys.path:
    sys.path.insert(0, _MODULE_DIR)

import p18_motion_view  # noqa: E402


class _FakeRoom:
    def __init__(self, frames=None, meta_fn=None, at_fn=None):
        self.observe = SimpleNamespace(frames=frames if frames is not None else [10, 11, 12])
        self._meta_fn = meta_fn
        self._at_fn = at_fn

    def metadata(self):
        if self._meta_fn is not None:
            return self._meta_fn()
        return {
            "train": {"rows": 8, "rate_hz": 60},
            "holdout": {"rows": len(self.observe.frames), "rate_hz": 60},
            "dimensions": 18,
        }

    def at(self, index, mode):
        if self._at_fn is not None:
            return self._at_fn(index, mode)
        observed = {
            "frame": self.observe.frames[index],
            "heels": [[0.1, -0.1], [0.2, 0.1]],
            "path": [[0.1, 0.0], [0.2, 0.0], [0.3, 0.0]],
        }
        if mode != "walk":
            return {
                "mode": mode,
                "index": index,
                "observed": observed,
                "match": None,
                "transition": {"state": "bypass"},
            }
        return {
            "mode": mode,
            "index": index,
            "observed": observed,
            "match": {"frame": 42, "cost": 0.125, "pose": observed},
            "transition": {"state": "C2", "seconds": 0.16},
        }


class _MotionHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, kind):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if p18_motion_view.get(self):
            return
        self.send_error(404)


class TestMotionViewHttpContract(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), _MotionHandler)
        self.server.p18_motion = _FakeRoom()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def _get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            body = resp.read()
            content_type = resp.getheader("Content-Type", "")
            return resp.status, content_type, body
        finally:
            conn.close()

    def _assert_json_error(self, path, expected_status, expected_error, secret=None):
        status, ctype, body = self._get(path)
        self.assertEqual(status, expected_status)
        self.assertIn("application/json", ctype)
        payload = json.loads(body.decode("utf-8"))
        self.assertEqual(payload, {"error": expected_error})
        if secret:
            self.assertNotIn(secret, body.decode("utf-8"))

    def test_static_routes_and_non_matching_prefix(self):
        cases = [
            ("/zenith/motion-room/", "text/html"),
            ("/zenith/motion-room/room.js", "application/javascript"),
            ("/zenith/motion-room/style.css", "text/css"),
        ]
        for path, expected_mime in cases:
            with self.subTest(path=path):
                status, ctype, body = self._get(path)
                self.assertEqual(status, 200)
                self.assertIn(expected_mime, ctype)
                self.assertGreater(len(body), 0)

        status, _, _ = self._get("/unrelated/route")
        self.assertEqual(status, 404)

    def test_unbound_room_returns_404(self):
        self.server.p18_motion = None
        for path in ("/zenith/motion-room/meta", "/zenith/motion-room/frame/walk/0"):
            with self.subTest(path=path):
                status, _, _ = self._get(path)
                self.assertEqual(status, 404)

    def test_valid_meta_and_frame_routes_return_200(self):
        status, ctype, body = self._get("/zenith/motion-room/meta")
        self.assertEqual(status, 200)
        self.assertIn("application/json", ctype)
        meta = json.loads(body.decode("utf-8"))
        self.assertEqual(meta["holdout"]["rows"], 3)

        frame_cases = [
            ("/zenith/motion-room/frame/walk/0", "walk", 0, "C2"),
            ("/zenith/motion-room/frame/combat/1", "combat", 1, "bypass"),
            ("/zenith/motion-room/frame/unknown/2", "unknown", 2, "bypass"),
        ]
        for path, mode, idx, state in frame_cases:
            with self.subTest(path=path):
                status, ctype, body = self._get(path)
                self.assertEqual(status, 200)
                self.assertIn("application/json", ctype)
                data = json.loads(body.decode("utf-8"))
                self.assertEqual(data["mode"], mode)
                self.assertEqual(data["index"], idx)
                self.assertEqual(data["transition"]["state"], state)

    def test_invalid_paths_and_boundaries_return_404(self):
        bad_paths = [
            "/zenith/motion-room/frame/walk/999",
            "/zenith/motion-room/frame/walk/-1",
            "/zenith/motion-room/frame/walk/1000000",
            "/zenith/motion-room/frame/attack/0",
            "/zenith/motion-room/../p18_motion_view.py",
            "/zenith/motion-room/unknown-subpath",
        ]
        for path in bad_paths:
            with self.subTest(path=path):
                status, _, _ = self._get(path)
                self.assertEqual(status, 404)

    def test_fault_injection_422_scenarios(self):
        def raise_at_value_error(_i, _m):
            raise ValueError("corrupt frame at /secret/internal.trc")

        def raise_at_key_error(_i, _m):
            raise KeyError("missing_train_frame_999")

        def return_nan_cost(_i, _m):
            return {"match": {"cost": float("nan")}}

        def return_inf_heel(_i, _m):
            return {"observed": {"heels": [[float("inf"), 0.0]]}}

        def return_meta_nan():
            return {"holdout": {"rate_hz": float("nan")}}

        def raise_meta_value_error():
            raise ValueError("corrupt meta /secret/meta.json")

        def return_unserializable(_i, _m):
            return {"bad": object()}

        cases = [
            ("at_value_error", _FakeRoom(at_fn=raise_at_value_error), "/zenith/motion-room/frame/walk/0", "/secret/internal.trc"),
            ("at_key_error", _FakeRoom(at_fn=raise_at_key_error), "/zenith/motion-room/frame/walk/0", "missing_train_frame_999"),
            ("at_nan_cost", _FakeRoom(at_fn=return_nan_cost), "/zenith/motion-room/frame/walk/0", None),
            ("at_inf_heel", _FakeRoom(at_fn=return_inf_heel), "/zenith/motion-room/frame/walk/0", None),
            ("meta_nan", _FakeRoom(meta_fn=return_meta_nan), "/zenith/motion-room/meta", None),
            ("meta_value_error", _FakeRoom(meta_fn=raise_meta_value_error), "/zenith/motion-room/meta", "/secret/meta.json"),
            ("at_type_error", _FakeRoom(at_fn=return_unserializable), "/zenith/motion-room/frame/walk/0", None),
        ]
        for name, room, path, secret in cases:
            with self.subTest(case=name):
                self.server.p18_motion = room
                self._assert_json_error(path, 422, "invalid motion payload", secret=secret)

    def test_fault_injection_500_and_observe_access_errors(self):
        def raise_at_runtime(_i, _m):
            raise RuntimeError("native crash /internal/lib.so")

        def raise_meta_runtime():
            raise RuntimeError("meta backend crash /internal/db")

        self.server.p18_motion = _FakeRoom(at_fn=raise_at_runtime)
        self._assert_json_error(
            "/zenith/motion-room/frame/walk/0",
            500,
            "motion backend failure",
            secret="/internal/lib.so",
        )

        self.server.p18_motion = _FakeRoom(meta_fn=raise_meta_runtime)
        self._assert_json_error(
            "/zenith/motion-room/meta",
            500,
            "motion backend failure",
            secret="/internal/db",
        )

        self.server.p18_motion = SimpleNamespace()
        self._assert_json_error(
            "/zenith/motion-room/frame/walk/0",
            500,
            "motion backend failure",
        )

        self.server.p18_motion = SimpleNamespace(observe=SimpleNamespace(frames=None))
        self._assert_json_error(
            "/zenith/motion-room/frame/walk/0",
            422,
            "invalid motion payload",
        )


if __name__ == "__main__":
    unittest.main()
