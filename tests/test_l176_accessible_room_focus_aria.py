# 【模块职责】验证 L176 无障碍实验室页面的 aria-disabled 节流锁焦点保持、对比度合规与 ARIA 语义完整。
# 【上游入口与下游输出】启动本地回环静态服务挂载 p18_accessible_room，通过真实 Chromium 验证键盘导航、节流拦截与对比度。
# 【线程模型与不变量】每轮测试在本地回环端口运行独立 HTTP 服务，不访问外网、不触碰原版资产或禁区目录。
# 【安全修改指南（供人类与轻量 AI 阅读）】同时支持 pytest 与 unittest；不得放宽焦点零回落、≥4.5:1 对比度或防重放断言。
from base64 import b64decode
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
from threading import Lock, Thread
import unittest

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1] / "model_viewer_upgrade" / "p18_accessible_room"
ASSETS = {
    "/zenith/accessibility/": ("index.html", "text/html; charset=utf-8"),
    "/zenith/accessibility/prefs.js": ("prefs.js", "application/javascript; charset=utf-8"),
    "/zenith/accessibility/room.js": ("room.js", "application/javascript; charset=utf-8"),
    "/zenith/accessibility/style.css": ("style.css", "text/css; charset=utf-8"),
}
SAMPLE_RE = re.compile(r"^/zenith/accessibility/sample/(standard|protan|deutan|tritan)/(0|[1-9][0-9]?|100)/(soft|ordinary)\.png$")
PNG_1X1 = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def _linear_channel(value):
    srgb = value / 255.0
    if srgb <= 0.04045:
        return srgb / 12.92
    return ((srgb + 0.055) / 1.055) ** 2.4


def _contrast_ratio(fg_rgb, bg_rgb):
    l1 = 0.2126 * _linear_channel(fg_rgb[0]) + 0.7152 * _linear_channel(fg_rgb[1]) + 0.0722 * _linear_channel(fg_rgb[2])
    l2 = 0.2126 * _linear_channel(bg_rgb[0]) + 0.7152 * _linear_channel(bg_rgb[1]) + 0.0722 * _linear_channel(bg_rgb[2])
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def _parse_rgb(css_color):
    match = re.match(r"rgba?\(\s*(\d+),\s*(\d+),\s*(\d+)", css_color)
    if not match:
        raise AssertionError(f"Unsupported computed CSS color: {css_color}")
    return tuple(int(match.group(i)) for i in (1, 2, 3))


@contextmanager
def _room_server():
    requests = []
    lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path in ASSETS:
                filename, content_type = ASSETS[self.path]
                payload = (ROOT / filename).read_bytes()
                self._send(200, content_type, payload)
                return
            if SAMPLE_RE.fullmatch(self.path):
                with lock:
                    requests.append(self.path)
                self._send(200, "image/png", PNG_1X1)
                return
            self._send(404, "text/plain; charset=utf-8", b"not found")

        def _send(self, status, content_type, payload):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        yield f"http://127.0.0.1:{port}/zenith/accessibility/", requests, lock
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _active_signature(page):
    return page.evaluate(
        "() => { const a = document.activeElement; return { tag: a?.tagName || '', id: a?.id || '', href: a?.getAttribute('href') || '' }; }"
    )


def _button_contrast(page):
    colors = page.evaluate(
        "() => { const s = getComputedStyle(document.getElementById('apply')); return { fg: s.color, bg: s.backgroundColor }; }"
    )
    return _contrast_ratio(_parse_rgb(colors["fg"]), _parse_rgb(colors["bg"]))


class AccessibleRoomFocusAriaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._pw = sync_playwright().start()
        cls._browser = cls._pw.chromium.launch(headless=True, args=["--no-sandbox"])

    @classmethod
    def tearDownClass(cls):
        cls._browser.close()
        cls._pw.stop()

    def _open_page(self, url, init_script=None):
        context = self._browser.new_context(viewport={"width": 1024, "height": 800})
        if init_script:
            context.add_init_script(init_script)
        page = context.new_page()
        page.goto(url, wait_until="networkidle")
        return context, page

    def _tab_adjust_to_apply(self, page):
        page.keyboard.press("Tab")
        page.keyboard.press("Tab")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Tab")
        page.keyboard.press("ArrowLeft")
        page.keyboard.press("Tab")
        page.keyboard.press("Tab")
        self.assertEqual(_active_signature(page)["id"], "apply")

    def _apply_state(self, page):
        return page.evaluate(
            """() => {
              const btn = document.getElementById('apply');
              return {
                activeId: document.activeElement?.id || '',
                activeTag: document.activeElement?.tagName || '',
                ariaDisabled: btn.getAttribute('aria-disabled'),
                nativeDisabled: btn.disabled,
                focusVisible: btn.matches(':focus-visible'),
                writes: window.__writeCount || 0,
              };
            }"""
        )

    def test_enter_keeps_focus_and_meets_contrast(self):
        with _room_server() as (url, _requests, _lock):
            context, page = self._open_page(url)
            try:
                self.assertGreaterEqual(_button_contrast(page), 4.5)
                self._tab_adjust_to_apply(page)

                page.keyboard.press("Enter")
                immediate = self._apply_state(page)
                self.assertEqual(immediate["activeId"], "apply")
                self.assertNotEqual(immediate["activeTag"], "BODY")
                self.assertEqual(immediate["ariaDisabled"], "true")
                self.assertFalse(immediate["nativeDisabled"])
                self.assertTrue(immediate["focusVisible"])
                self.assertGreaterEqual(_button_contrast(page), 4.5)

                page.wait_for_timeout(800)
                after = self._apply_state(page)
                self.assertEqual(after["activeId"], "apply")
                self.assertIsNone(after["ariaDisabled"])
            finally:
                context.close()

    def test_cooldown_blocks_reentry_and_recovers(self):
        write_counter_script = """
        window.__writeCount = 0;
        const origSetItem = Storage.prototype.setItem;
        Storage.prototype.setItem = function(...args) {
          window.__writeCount += 1;
          return origSetItem.apply(this, args);
        };
        """
        with _room_server() as (url, requests, lock):
            context, page = self._open_page(url, init_script=write_counter_script)
            try:
                self._tab_adjust_to_apply(page)
                with lock:
                    initial_req_count = len(requests)

                page.keyboard.press("Enter")
                page.wait_for_timeout(150)
                page.keyboard.press("Enter")
                page.locator("#apply").click(force=True)
                during = self._apply_state(page)
                self.assertEqual(during["activeId"], "apply")
                self.assertEqual(during["ariaDisabled"], "true")
                self.assertEqual(during["writes"], 1)
                with lock:
                    self.assertEqual(len(requests), initial_req_count + 1)

                page.wait_for_timeout(650)
                page.evaluate("() => { document.getElementById('strength').value = '80'; }")
                page.keyboard.press("Enter")
                page.wait_for_timeout(100)
                after = self._apply_state(page)
                self.assertEqual(after["activeId"], "apply")
                self.assertEqual(after["ariaDisabled"], "true")
                self.assertEqual(after["writes"], 2)
                with lock:
                    self.assertEqual(len(requests), initial_req_count + 2)
            finally:
                context.close()

    def test_aria_semantics_and_slider_valuetext_sync(self):
        preset_script = """
        localStorage.setItem('kritika-p18-accessible-v1', JSON.stringify({
          mode: 'protan',
          strength: 64,
          reduce: true
        }));
        """
        with _room_server() as (url, _requests, _lock):
            context, page = self._open_page(url, init_script=preset_script)
            try:
                attrs = page.evaluate(
                    """() => ({
                      strengthVal: document.getElementById('strength').value,
                      valuetext: document.getElementById('strength').getAttribute('aria-valuetext'),
                      percentText: document.getElementById('percent').textContent,
                      percentFor: document.getElementById('percent').getAttribute('for'),
                      stateRole: document.getElementById('state').getAttribute('role'),
                      stateAtomic: document.getElementById('state').getAttribute('aria-atomic'),
                    })"""
                )
                self.assertEqual(attrs["strengthVal"], "64")
                self.assertEqual(attrs["valuetext"], "64%")
                self.assertEqual(attrs["percentText"], "64%")
                self.assertEqual(attrs["percentFor"], "strength")
                self.assertEqual(attrs["stateRole"], "status")
                self.assertEqual(attrs["stateAtomic"], "true")

                # Adjust slider via keyboard arrow keys and verify sync.
                page.locator("#strength").focus()
                page.keyboard.press("ArrowRight")
                page.keyboard.press("ArrowRight")
                self.assertEqual(page.locator("#strength").get_attribute("aria-valuetext"), "66%")
                self.assertEqual(page.locator("#percent").text_content(), "66%")
            finally:
                context.close()

    def test_bidirectional_keyboard_tab_traversal_including_during_cooldown(self):
        expected_forward = [
            {"tag": "A", "id": "", "href": "/zenith"},
            {"tag": "SELECT", "id": "mode", "href": ""},
            {"tag": "INPUT", "id": "strength", "href": ""},
            {"tag": "INPUT", "id": "reduce", "href": ""},
            {"tag": "BUTTON", "id": "apply", "href": ""},
        ]
        with _room_server() as (url, _requests, _lock):
            context, page = self._open_page(url)
            try:
                forward = []
                for _ in range(5):
                    page.keyboard.press("Tab")
                    forward.append(_active_signature(page))
                self.assertEqual(forward, expected_forward)

                # Trigger cooldown on #apply and verify Shift+Tab works immediately without trap.
                page.keyboard.press("Enter")
                self.assertEqual(page.locator("#apply").get_attribute("aria-disabled"), "true")
                self.assertEqual(_active_signature(page)["id"], "apply")

                backward = []
                for _ in range(4):
                    page.keyboard.press("Shift+Tab")
                    backward.append(_active_signature(page))
                self.assertEqual(backward, list(reversed(expected_forward[:-1])))
            finally:
                context.close()


if __name__ == "__main__":
    unittest.main()
