"""【模块职责】冷起真实 Chromium，保存工坊 ThinLens 生产模块的实际 D24/RGBA8 像素。
【上游入口与下游输出】仅从回环端口服务原创夹具、当前镜头模块与固定旧版对照；返回 JSON。
【线程模型与不变量】每个进程一次运行；浏览器沙箱始终启用，不接触原版游戏、账号、外网。
【安全修改指南（供人类与轻量 AI 阅读）】不能将软件 WebGL 读回解释为 D3D9 或真机。
"""
import argparse
from contextlib import contextmanager
from functools import partial
from hashlib import file_digest, sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from os import getpid
from pathlib import Path
from threading import Thread
from time import time_ns
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
BEFORE = "a221dade0410a277a2bac594e963a2b42791f7ed9ad30f9042783e3ccc040d7b"
ROUTES = {
    "/fixture.html": ("text/html; charset=utf-8", "tools/zenith_lens_webgl_fixture.html"),
    "/after.js": ("text/javascript; charset=utf-8", "model_viewer_upgrade/zenith_optics.js"),
}
SWITCHES = (
    "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--disable-background-networking",
    "--disable-component-update",
)


class Handler(BaseHTTPRequestHandler):
    def __init__(self, responses, *args):
        self.responses = responses
        super().__init__(*args)

    def do_GET(self):
        response = self.responses.get(urlsplit(self.path).path)
        if response is None:
            self.send_error(404)
            return
        mime, payload = response
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@contextmanager
def loopback(responses):
    handler = partial(Handler, responses)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def payloads(before):
    old = before.read_bytes()
    if sha256(old).hexdigest() != BEFORE:
        raise ValueError("Expected the exact preserved hot71 lens module")
    files = {}
    for route, (mime, name) in ROUTES.items():
        files[route] = mime, (ROOT / name).read_bytes()
    files["/before.js"] = ("text/javascript; charset=utf-8", old)
    return files


def restrict(route, origin):
    if route.request.url.startswith(origin + "/"):
        route.continue_()
    else:
        route.abort()


def render(browser, origin, side):
    page = browser.new_page(service_workers="block")
    errors = []
    try:
        page.route("**/*", lambda route: restrict(route, origin))
        page.on("pageerror", lambda error: errors.append(str(error)))
        output = page.goto(f"{origin}/fixture.html?side={side}", wait_until="domcontentloaded")
        if not output.ok:
            raise ValueError(f"lens fixture HTTP {output.status}")
        page.wait_for_function("document.querySelector('#receipt').textContent.length > 0")
        raw = json.loads(page.locator("#receipt").inner_text())
        if errors or raw.get("error") != 0:
            raise ValueError((errors, raw))
        return raw
    finally:
        page.close()


def capture(executable, before):
    from playwright.sync_api import sync_playwright

    files = payloads(before)
    content = {route: sha256(value).hexdigest() for route, (_, value) in files.items()}
    with executable.open("rb") as stream:
        binary = file_digest(stream, "sha256").hexdigest()
    started = time_ns()
    with loopback(files) as origin, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=executable, headless=True,
                                              chromium_sandbox=True, args=SWITCHES)
        try:
            results = {side: render(browser, origin, side) for side in ("before", "after")}
            version = browser.version
        finally:
            browser.close()
    return dict(pid=getpid(), start_ns=started, end_ns=time_ns(), chromium=version, browser_sha256=binary,
                sandbox=True, served_sha256=content, results=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", required=True, type=Path, help="Already verified installed Chromium")
    parser.add_argument("--before", required=True, type=Path, help="Exact preserved hot71 lens module")
    args = parser.parse_args()
    observed = capture(args.chromium.resolve(strict=True), args.before.resolve(strict=True))
    print(json.dumps(observed, allow_nan=False, sort_keys=True))


if __name__ == "__main__":
    main()
