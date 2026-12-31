# 【模块职责】L176 减动效回归测试：验证 prefs.js 默认继承系统 prefers-reduced-motion、显式布尔持久化优先级、无 matchMedia Node 兼容与 style.css 减动效熔断。
# 【上游入口与下游输出】通过 unittest 分别驱动 Node 直接导入 prefs.js 及 Playwright/Chromium 访问本地 /zenith/accessibility/，不改动原始资源或锁外文件。
# 【线程模型与不变量】单进程串行测试；每个浏览器场景使用独立上下文并清理 localStorage，临时截图写入 /tmp，不污染仓库目录。
# 【安全修改指南（供人类与轻量 AI 阅读）】保持每个用例聚焦单一契约；若扩展 prefs.js 字段或样式规则，须同步覆盖正向继承与显式 false 覆盖断言。

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import shutil
import subprocess
import threading
import unittest

from model_viewer_upgrade import p18_accessible_view

ROOT = Path(__file__).resolve().parents[1]
ROOM_DIR = ROOT / "model_viewer_upgrade" / "p18_accessible_room"
PREFS_JS = ROOM_DIR / "prefs.js"
STYLE_CSS = ROOM_DIR / "style.css"
STORAGE_KEY = "kritika-p18-accessible-v1"

NODE_HARNESS = r"""
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";

const { readPrefs, writePrefs } = await import(pathToFileURL(process.argv[1]).href);
const key = "kritika-p18-accessible-v1";

function makeStorage(initial = null, throwError = null) {
  const store = new Map();
  if (initial !== null) {
    store.set(key, initial);
  }
  return {
    getItem(k) {
      if (throwError) {
        throw throwError;
      }
      return store.has(k) ? store.get(k) : null;
    },
    setItem(k, v) {
      store.set(k, String(v));
    },
    dump() {
      return store.get(key) ?? null;
    },
  };
}

function setMatchMedia(matches) {
  if (matches === undefined) {
    delete globalThis.matchMedia;
    return;
  }
  globalThis.matchMedia = (query) => ({
    media: query,
    matches: query === "(prefers-reduced-motion: reduce)" && matches === true,
  });
}

// 1. Bare Node environment: no matchMedia and no localStorage
delete globalThis.matchMedia;
delete globalThis.localStorage;
assert.deepEqual(readPrefs(), { mode: "standard", strength: 100, reduce: false });

// 2. No matchMedia, empty localStorage
globalThis.localStorage = makeStorage();
assert.deepEqual(readPrefs(), { mode: "standard", strength: 100, reduce: false });

// 3. System reduce=true, empty localStorage -> default reduce: true
setMatchMedia(true);
globalThis.localStorage = makeStorage();
assert.deepEqual(readPrefs(), { mode: "standard", strength: 100, reduce: true });

// 4. System reduce=true, stored object missing reduce -> default reduce: true
globalThis.localStorage = makeStorage(JSON.stringify({ mode: "tritan", strength: 80 }));
assert.deepEqual(readPrefs(), { mode: "tritan", strength: 80, reduce: true });

// 5. System reduce=true, stored reduce is non-boolean -> fallback to system reduce: true
for (const bad of ["false", 0, null, "true", 1]) {
  globalThis.localStorage = makeStorage(
    JSON.stringify({ mode: "standard", strength: 100, reduce: bad }),
  );
  assert.equal(readPrefs().reduce, true);
}

// 6. System reduce=true, explicit boolean reduce: false -> strictly false
globalThis.localStorage = makeStorage(
  JSON.stringify({ mode: "standard", strength: 100, reduce: false }),
);
assert.deepEqual(readPrefs(), { mode: "standard", strength: 100, reduce: false });

// 7. System reduce=false, explicit boolean reduce: true -> strictly true
setMatchMedia(false);
globalThis.localStorage = makeStorage(
  JSON.stringify({ mode: "deutan", strength: 50, reduce: true }),
);
assert.deepEqual(readPrefs(), { mode: "deutan", strength: 50, reduce: true });

// 8. System reduce=false, empty localStorage -> default reduce: false
globalThis.localStorage = makeStorage();
assert.deepEqual(readPrefs(), { mode: "standard", strength: 100, reduce: false });

// 9. writePrefs explicitly writes boolean reduce: false, surviving system reduce=true
setMatchMedia(true);
const storage = makeStorage();
globalThis.localStorage = storage;
assert.equal(writePrefs({ mode: "standard", strength: 100, reduce: false }), true);
assert.deepEqual(JSON.parse(storage.dump()), {
  mode: "standard",
  strength: 100,
  reduce: false,
});
assert.equal(readPrefs().reduce, false);

// 10. Corrupted JSON & SecurityError fall back to system reduce=true without throwing
globalThis.localStorage = makeStorage("{broken-json");
assert.equal(readPrefs().reduce, true);

const secErr = new Error("blocked");
secErr.name = "SecurityError";
globalThis.localStorage = makeStorage(null, secErr);
assert.equal(readPrefs().reduce, true);

console.log("node prefs reduced-motion checks passed");
"""


def find_chromium():
    for candidate in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
        if Path(candidate).is_file():
            return candidate
    return shutil.which("google-chrome") or shutil.which("chromium")


@contextmanager
def open_accessible_room_server():
    class Handler(BaseHTTPRequestHandler):
        def reply(self, body, content_type):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not p18_accessible_view.get(self):
                self.send_error(404)

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


class ReducedMotionPrefsAndCssTests(unittest.TestCase):
    def test_node_prefs_logic_and_no_matchmedia_safety(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node runtime is required for prefs.js unit tests")
        proc = subprocess.run(
            [node, "--input-type=module", "-e", NODE_HARNESS, str(PREFS_JS)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )

    def test_style_css_contains_reduced_motion_circuit_breaker(self):
        css = STYLE_CSS.read_text(encoding="utf-8")
        self.assertIn("@media (prefers-reduced-motion: reduce)", css)
        self.assertIn("scroll-behavior: auto", css)
        self.assertIn("animation-duration: 0s", css)
        self.assertIn("animation-iteration-count: 1", css)
        self.assertIn("transition-duration: 0s", css)

    def test_chromium_reduced_motion_default_override_and_css(self):
        chromium = find_chromium()
        if chromium is None:
            self.skipTest("Chromium executable not available")
        from playwright.sync_api import sync_playwright

        with (
            open_accessible_room_server() as base,
            sync_playwright() as pw,
        ):
            browser = pw.chromium.launch(
                executable_path=chromium,
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--use-angle=swiftshader",
                ],
            )
            try:
                self._verify_reduced_motion_default_and_css(browser, base)
                self._verify_explicit_false_override(browser, base)
                self._verify_no_preference_context(browser, base)
            finally:
                browser.close()

    def _verify_reduced_motion_default_and_css(self, browser, base):
        ctx = browser.new_context(
            viewport={"width": 760, "height": 690},
            reduced_motion="reduce",
        )
        try:
            page = ctx.new_page()
            requested = []
            page.on("request", lambda req: requested.append(req.url))

            page.goto(base + "/zenith/accessibility/", wait_until="domcontentloaded")
            page.wait_for_function("() => Boolean(document.getElementById('frame')?.getAttribute('src'))")
            self.assertTrue(page.locator("#reduce").is_checked())
            self.assertEqual(
                page.locator("#frame").get_attribute("src"),
                "sample/standard/100/soft.png",
            )
            self.assertTrue(
                any(u.endswith("/zenith/accessibility/sample/standard/100/soft.png") for u in requested),
                f"Expected soft.png request, got: {requested}",
            )

            computed = page.evaluate(
                """() => {
                    const probe = document.createElement("div");
                    probe.style.scrollBehavior = "smooth";
                    probe.style.animationDuration = "2s";
                    probe.style.animationIterationCount = "5";
                    probe.style.transitionDuration = "0.5s";
                    document.body.appendChild(probe);
                    const s = getComputedStyle(probe);
                    const result = {
                        scrollBehavior: s.scrollBehavior,
                        animationDuration: s.animationDuration,
                        animationIterationCount: s.animationIterationCount,
                        transitionDuration: s.transitionDuration,
                    };
                    probe.remove();
                    return result;
                }"""
            )
            self.assertEqual(computed["scrollBehavior"], "auto")
            self.assertEqual(computed["animationDuration"], "0s")
            self.assertEqual(computed["animationIterationCount"], "1")
            self.assertEqual(computed["transitionDuration"], "0s")
        finally:
            ctx.close()

    def _verify_explicit_false_override(self, browser, base):
        ctx = browser.new_context(
            viewport={"width": 760, "height": 690},
            reduced_motion="reduce",
        )
        try:
            page = ctx.new_page()
            requested = []
            page.on("request", lambda req: requested.append(req.url))

            page.goto(base + "/zenith/accessibility/", wait_until="domcontentloaded")
            page.wait_for_function("() => Boolean(document.getElementById('frame')?.getAttribute('src'))")
            requested.clear()
            page.evaluate(
                "([k, v]) => localStorage.setItem(k, v)",
                [STORAGE_KEY, json.dumps({"mode": "standard", "strength": 100, "reduce": False})],
            )
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function("() => Boolean(document.getElementById('frame')?.getAttribute('src'))")
            self.assertFalse(page.locator("#reduce").is_checked())
            self.assertEqual(
                page.locator("#frame").get_attribute("src"),
                "sample/standard/100/ordinary.png",
            )
            self.assertTrue(
                any(u.endswith("/zenith/accessibility/sample/standard/100/ordinary.png") for u in requested),
                f"Expected ordinary.png request, got: {requested}",
            )
        finally:
            ctx.close()

    def _verify_no_preference_context(self, browser, base):
        ctx = browser.new_context(
            viewport={"width": 760, "height": 690},
            reduced_motion="no-preference",
        )
        try:
            page = ctx.new_page()
            page.goto(base + "/zenith/accessibility/", wait_until="domcontentloaded")
            page.wait_for_function("() => Boolean(document.getElementById('frame')?.getAttribute('src'))")
            self.assertFalse(page.locator("#reduce").is_checked())
            self.assertEqual(
                page.locator("#frame").get_attribute("src"),
                "sample/standard/100/ordinary.png",
            )
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()
