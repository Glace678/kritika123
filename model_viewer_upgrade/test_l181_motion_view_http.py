# 【模块职责】检验 p18_motion_view 入口的 urlsplit 查询参数剥离、301 尾斜杠重定向与路径安全边界。
# 【上游入口与下游输出】启动本地回环 HTTPServer 分发至 p18_motion_view.get，校验状态码、Location 与 JSON/静态体。
# 【线程模型与不变量】后台 HTTP 线程绑定 127.0.0.1 临时端口，退出时 shutdown 并 join；不依赖 numpy 或外部真实数据。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改 p18_motion_view.py 路由逻辑后运行 python3 model_viewer_upgrade/test_l181_motion_view_http.py。

import http.client
import json
import sys
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p18_motion_view


class _SampleRoom:
    def __init__(self):
        self.observe = types.SimpleNamespace(frames=[10, 11, 12])

    def metadata(self):
        return {
            "train": {"rows": 4, "rate_hz": 60},
            "holdout": {"rows": len(self.observe.frames), "rate_hz": 60},
            "dimensions": 18,
        }

    def at(self, index, mode):
        return {
            "mode": mode,
            "index": index,
            "observed": {"frame": self.observe.frames[index], "heels": [], "path": []},
            "match": None,
            "transition": {"state": "bypass"},
        }


class _MotionViewHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def reply(self, data, kind, status=200, download=None, extra_headers=()):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if download is not None:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        for name, value in extra_headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        handled = p18_motion_view.get(self)
        self.server.last_handled = handled
        if not handled:
            self.send_error(404)


class TestMotionViewHttpContract(unittest.TestCase):
    def setUp(self):
        self.httpd = HTTPServer(("127.0.0.1", 0), _MotionViewHandler)
        self.httpd.p18_motion = _SampleRoom()
        self.httpd.last_handled = None
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def _get(self, target):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        try:
            conn.request("GET", target)
            resp = conn.getresponse()
            body = resp.read()
            headers = dict(resp.getheaders())
            return resp.status, headers, body
        finally:
            conn.close()

    def test_no_trailing_slash_redirects_301(self):
        status, headers, body = self._get("/zenith/motion-room")
        self.assertEqual(status, 301)
        self.assertEqual(headers.get("Location"), "/zenith/motion-room/")
        self.assertEqual(body, b"")
        self.assertTrue(self.httpd.last_handled)

    def test_no_trailing_slash_with_query_preserves_query_on_301(self):
        status, headers, body = self._get("/zenith/motion-room?v=1&lang=zh")
        self.assertEqual(status, 301)
        self.assertEqual(headers.get("Location"), "/zenith/motion-room/?v=1&lang=zh")
        self.assertEqual(body, b"")
        self.assertTrue(self.httpd.last_handled)

    def test_static_routes_accept_query_strings(self):
        for route, expected_mime, marker in (
            ("/zenith/motion-room/", "text/html; charset=utf-8", b"room.js"),
            ("/zenith/motion-room/?v=1", "text/html; charset=utf-8", b"style.css"),
            ("/zenith/motion-room/style.css?v=1", "text/css", b"{"),
            ("/zenith/motion-room/room.js?v=1", "application/javascript", b"meta"),
        ):
            with self.subTest(route=route):
                status, headers, body = self._get(route)
                self.assertEqual(status, 200)
                self.assertEqual(headers.get("Content-Type"), expected_mime)
                self.assertIn(marker, body)

    def test_meta_and_frame_routes_accept_query_strings(self):
        status, headers, body = self._get("/zenith/motion-room/meta?t=1")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "application/json")
        self.assertEqual(json.loads(body)["dimensions"], 18)

        for mode in ("walk", "combat", "unknown"):
            with self.subTest(mode=mode):
                status, headers, body = self._get(f"/zenith/motion-room/frame/{mode}/0?t=1")
                self.assertEqual(status, 200)
                self.assertEqual(headers.get("Content-Type"), "application/json")
                payload = json.loads(body)
                self.assertEqual(payload["mode"], mode)
                self.assertEqual(payload["index"], 0)
                self.assertEqual(payload["observed"]["frame"], 10)

    def test_traversal_and_invalid_frames_return_404(self):
        for route in (
            "/zenith/motion-room/../p18_motion_view.py",
            "/zenith/motion-room/../p18_motion_view.py?t=1",
            "/zenith/motion-room/frame/walk/-1",
            "/zenith/motion-room/frame/walk/-1?t=1",
            "/zenith/motion-room/frame/walk/1000000",
            "/zenith/motion-room/frame/walk/99",
            "/zenith/motion-room/frame/run/0",
            "/zenith/motion-room/frame/walk/0/extra",
        ):
            with self.subTest(route=route):
                status, _, _ = self._get(route)
                self.assertEqual(status, 404)
                self.assertTrue(self.httpd.last_handled)

    def test_similar_prefix_and_netloc_paths_are_not_claimed(self):
        for route in (
            "/zenith/motion-room-other",
            "/zenith/motion-room-other?v=1",
            "//evil.example/zenith/motion-room",
            "//evil.example/zenith/motion-room/meta",
        ):
            with self.subTest(route=route):
                status, _, _ = self._get(route)
                self.assertEqual(status, 404)
                self.assertFalse(self.httpd.last_handled)

    def test_unbound_room_still_redirects_and_serves_static_but_404s_data(self):
        self.httpd.p18_motion = None
        status, headers, _ = self._get("/zenith/motion-room")
        self.assertEqual(status, 301)
        self.assertEqual(headers.get("Location"), "/zenith/motion-room/")

        status, _, _ = self._get("/zenith/motion-room/?v=1")
        self.assertEqual(status, 200)

        status, _, _ = self._get("/zenith/motion-room/meta?t=1")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
