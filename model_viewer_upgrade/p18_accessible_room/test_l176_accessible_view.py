"""【模块职责】验证 p18_accessible_view 的纯路径解析、无尾斜杠重定向、UTF-8 响应头与安全 404 边界。
【上下游】直接测试 model_viewer_upgrade/p18_accessible_view.py 的 get(h) 与标准库回环 HTTPServer 路由。
【线程不变量】HTTP 测试仅绑定临时 127.0.0.1 端口并在 tearDown 中关闭线程；使用桩对象替代原生着色器，不声称 GPU 渲染。
【修改指南】运行 python3 -m unittest model_viewer_upgrade/p18_accessible_room/test_l176_accessible_view.py -v 验证路由回归。
"""

import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import sys
import threading
import unittest

VIEWER_DIR = Path(__file__).resolve().parent.parent
if str(VIEWER_DIR) not in sys.path:
    sys.path.insert(0, str(VIEWER_DIR))

import p18_accessible_view

FAKE_PNG = b"\x89PNG\r\n\x1a\nfake-accessible-sample"


class StubDisplayLab:
    def __init__(self):
        self.calls = []

    def picture(self, mode, level, shield):
        self.calls.append((mode, level, shield))
        return FAKE_PNG


class AccessibleTestHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, kind, status=200):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if p18_accessible_view.get(self):
            return
        self.send_error(404)


class FakeHandler:
    def __init__(self, path, display=None):
        self.path = path
        self.server = type("FakeServer", (), {"p18_display": display})()
        self.status = None
        self.headers = {}
        self.body = None
        self.error = None
        self.ended = False

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        self.headers[name] = value

    def end_headers(self):
        self.ended = True

    def reply(self, data, kind, status=200):
        self.status = status
        self.headers["Content-Type"] = kind
        self.body = data

    def send_error(self, code, message=None):
        self.status = code
        self.error = message


class TestAccessibleViewRouting(unittest.TestCase):
    def setUp(self):
        self.lab = StubDisplayLab()
        self.httpd = HTTPServer(("127.0.0.1", 0), AccessibleTestHandler)
        self.httpd.p18_display = self.lab
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def _get(self, target):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=6)
        try:
            conn.request("GET", target)
            resp = conn.getresponse()
            body = resp.read()
            headers = dict(resp.getheaders())
            return resp.status, headers, body
        finally:
            conn.close()

    def test_redirect_without_trailing_slash(self):
        status, headers, body = self._get("/zenith/accessibility")
        self.assertEqual(status, 301)
        self.assertEqual(headers.get("Location"), "/zenith/accessibility/")
        self.assertEqual(body, b"")

    def test_redirect_without_trailing_slash_preserves_query(self):
        status, headers, body = self._get("/zenith/accessibility?mode=protan&strength=80")
        self.assertEqual(status, 301)
        self.assertEqual(headers.get("Location"), "/zenith/accessibility/?mode=protan&strength=80")
        self.assertEqual(body, b"")

    def test_index_with_query_returns_html(self):
        status, headers, body = self._get("/zenith/accessibility/?mode=protan&strength=80")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "text/html; charset=utf-8")
        expected = (p18_accessible_view.ROOT / "index.html").read_bytes()
        self.assertEqual(body, expected)

    def test_static_assets_include_utf8_charset_and_accept_query(self):
        expected_types = {
            "prefs.js": "application/javascript; charset=utf-8",
            "room.js": "application/javascript; charset=utf-8",
            "style.css": "text/css; charset=utf-8",
        }
        for name, content_type in expected_types.items():
            for suffix in ("", "?v=1"):
                with self.subTest(asset=name + suffix):
                    status, headers, body = self._get(f"/zenith/accessibility/{name}{suffix}")
                    self.assertEqual(status, 200)
                    self.assertEqual(headers.get("Content-Type"), content_type)
                    self.assertIn("charset=utf-8", headers.get("Content-Type", "").lower())
                    self.assertEqual(body, (p18_accessible_view.ROOT / name).read_bytes())

    def test_sample_frame_with_query_returns_png(self):
        status, headers, body = self._get("/zenith/accessibility/sample/protan/80/ordinary.png?v=1")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "image/png")
        self.assertEqual(body, FAKE_PNG)
        self.assertEqual(self.lab.calls, [("protan", 80, False)])

    def test_path_traversal_and_out_of_range_sample_return_404(self):
        blocked_paths = (
            "/zenith/accessibility/..%2fp9_workshop.py",
            "/zenith/accessibility/../p9_workshop.py",
            "/zenith/accessibility/sample/protan/101/ordinary.png",
            "/zenith/accessibility/sample/protan/101/ordinary.png?v=1",
        )
        for target in blocked_paths:
            with self.subTest(target=target):
                status, _, _ = self._get(target)
                self.assertEqual(status, 404)
        self.assertEqual(self.lab.calls, [])

    def test_similar_prefix_path_does_not_match(self):
        handler = FakeHandler("/zenith/accessibility_other?x=1", display=self.lab)
        self.assertFalse(p18_accessible_view.get(handler))
        self.assertIsNone(handler.status)

        status, headers, _ = self._get("/zenith/accessibility_other")
        self.assertEqual(status, 404)
        self.assertNotIn("Location", headers)


if __name__ == "__main__":
    unittest.main()
