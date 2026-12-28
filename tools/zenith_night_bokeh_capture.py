"""【模块职责】使用本机真实工坊验证 7 个 HDR 点光源和景深光斑形状。
【上游入口与下游输出】启动仓内工坊，不访问外站；保存深度感知绘制后及独立输入片段。
【线程模型与不变量】每个进程一个 Chromium；正向为原产代码，负向单改圆核距离。
【安全修改指南】保留所有灯位与失败项；不将软件 WebGL 证据冒充 D3D9 或真机。
"""
import argparse
from contextlib import contextmanager
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
from queue import Empty, Queue
from threading import Thread
import subprocess
import sys
import time

from playwright.sync_api import expect, sync_playwright

RADIUS = 14
WIDTH = 2 * RADIUS + 1
READ = r"""() => {
  const canvas = document.querySelector('#night');
  const gl = canvas.getContext('webgl2');
  const debug = gl.getExtension("WEBGL_debug_renderer_info");
  const renderer = debug && gl.getParameter(debug.UNMASKED_RENDERER_WEBGL);
  const samples = [];
  for (let i = 0; i < 7; ++i) {
    const x = Math.floor(canvas.width * (.18 + .105 * i));
    const y = Math.floor(canvas.height * (.52 + .11 * Math.cos(i)));
    const patch = new Uint8Array(29 * 29 * 4);
    gl.readPixels(x - 14, y - 14, 29, 29, gl.RGBA, gl.UNSIGNED_BYTE, patch);
    samples.push(Array.from(patch));
  }
  const source = new Uint8Array(canvas.width * canvas.height * 4);
  gl.readPixels(0, 0, canvas.width, canvas.height, gl.RGBA, gl.UNSIGNED_BYTE, source);
  return {patches: samples, renderer, shape: [canvas.width, canvas.height], code: gl.getError(),
    status: document.querySelector('#night-report').value, bytes: source.byteLength};
}"""
SOURCE = r"""async () => {
  const {ThinLens} = await import('/zenith-optics.js');
  const {nightScene} = await import('/zenith-night.js');
  const canvas = document.createElement('canvas');
  canvas.width = 768;
  canvas.height = 360;
  const gl = canvas.getContext('webgl2');
  const lens = new ThinLens(gl, 768, 360, {hdr: true});
  const modes = [null, {minute: 0, pan: -12}, {minute: 720, pan: -12}];
  const controls = [];
  for (const mode of modes) {
    nightScene(lens, gl, 950, 1.4, 1, mode);
    lens.use(true);
    const samples = [];
    for (let i = 0; i < 7; ++i) {
      const x = Math.floor(canvas.width * (.18 + .105 * i)) + (mode ? mode.pan : 0);
      const y = Math.floor(canvas.height * (.52 + .11 * Math.cos(i)));
      const value = new Float32Array(4);
      gl.readPixels(x, y, 1, 1, gl.RGBA, gl.FLOAT, value);
      samples.push(Array.from(value));
    }
    controls.push(samples);
  }
  return [controls, gl.getError()];
}"""


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return sha256(data).hexdigest()


@contextmanager
def workshop(project, stderr):
    script = project / "model_viewer_upgrade/p9_workshop.py"
    with stderr.open("xb") as log:
        with subprocess.Popen([sys.executable, "-B", script], stdout=subprocess.PIPE, stderr=log) as app:
            messages = Queue(maxsize=1)
            reader = Thread(target=lambda: messages.put(app.stdout.readline()), daemon=True)
            reader.start()
            try:
                try:
                    link = messages.get(timeout=20).decode("ascii").strip()
                except Empty as failure:
                    raise TimeoutError("Workshop startup timeout") from failure
                port = re.fullmatch(r"Open (http://127\.0\.0\.1:[1-9]\d{0,4})/", link)
                require(port, "Workshop did not declare local endpoint")
                yield port[1], app.pid
            finally:
                if app.poll() is None:
                    app.terminate()
                app.wait(timeout=8)
                reader.join(timeout=2)


def local(render, base, square):
    outside = []
    shape = "/zenith-optics.js"
    original = "radius + 0.5, length(travel)"
    replacement = "radius + 0.5, max(abs(travel.x), abs(travel.y))"
    changed = []

    def route(request):
        url = request.request.url
        if not url.startswith(base + "/"):
            outside.append(url.split(":", 1)[0])
            return request.abort()
        if square and url == base + shape:
            reply = request.fetch()
            text = reply.text()
            require(text.count(original) == 1, "controlled kernel site changed")
            body = text.replace(original, replacement, 1)
            changed.append([digest(text.encode()), digest(body.encode())])
            return request.fulfill(response=reply, body=body)
        return request.continue_()

    render.route("**/*", route)
    return outside, changed


def photograph(page, base, original):
    faults = []
    page.on("pageerror", lambda error: faults.append(str(error)))
    require(page.goto(base + "/zenith", wait_until="domcontentloaded").ok, "old Workshop unavailable")
    page.locator('a[href="/zenith/night"]').click()
    page.wait_for_url(base + "/zenith/night")
    expect(page.locator("#night-report")).to_have_js_property("value", "RGBA16F · f/1.4 · 对焦 950 mm")
    wide = page.evaluate(READ)
    page.select_option("#aperture", "2.8")
    narrow = page.evaluate(READ)
    require(not faults, "WebGL errors: " + repr(faults))
    sources = page.evaluate(SOURCE) if original else None
    return dict(wide=wide, narrow=narrow, sources=sources)


def scene_routes(project):
    folder = project / "model_viewer_upgrade"
    routes = {"night": ("zenith_night.js", "/zenith-night.js"),
              "optics": ("zenith_optics.js", "/zenith-optics.js")}
    model = {"daylight": ("zenith_daylight.js", "/zenith-daylight.js"),
             "planck": ("zenith_planck.js", "/zenith-planck.js"),
             "curve": ("zenith_planck_curve.js", "/zenith-planck-curve.js")}
    exact_pair = [key for key in ("planck", "curve") if (folder / model[key][0]).is_file()]
    require(len(exact_pair) in (0, 2), "incomplete Planckian scene deployment")
    if exact_pair:
        require((folder / model["daylight"][0]).is_file(), "missing active daylight source")
        routes.update(model)
    return routes


def capture(project, browser, out):
    start = time.time_ns()
    routes = scene_routes(project)
    with workshop(project, out.with_suffix(".stderr")) as (base, pid), sync_playwright() as tools:
        chrome = tools.chromium.launch(executable_path=str(browser), chromium_sandbox=True,
            args=["--disable-background-networking", "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
                  "--disk-cache-size=1", "--media-cache-size=1"])
        cdp = chrome.new_browser_cdp_session()
        chrome_pid = next(row["id"] for row in cdp.send("SystemInfo.getProcessInfo")["processInfo"]
                          if row["type"] == "browser")
        captures = []
        for square in (False, True):
            view = chrome.new_context()
            outside, changed = local(view, base, square)
            evidence = photograph(view.new_page(), base, not square)
            distinct_edits = len({tuple(pair) for pair in changed})
            source_audit = dict(square=square, outside=outside, route_reloads=len(changed),
                                distinct_edits=distinct_edits)
            print(json.dumps(source_audit), flush=True)
            require(not outside and distinct_edits == int(square), "incorrect local source scope")
            replies = {key: view.request.get(base + path) for key, (_, path) in routes.items()}
            require(all(response.ok for response in replies.values()), "Workshop did not serve sources")
            served = {key: digest(response.body()) for key, response in replies.items()}
            captures.append(dict(evidence, changed=changed, outside=outside.copy(), served=served))
            view.close()
        version = chrome.version
        chrome.close()
    paths = [name for name, _ in routes.values()]
    paths.extend(("zenith_night.html", "zenith_geometry.py", "p9_workshop.py"))
    pins = {name: digest((project / "model_viewer_upgrade" / name).read_bytes()) for name in paths}
    pins["capture"] = digest(Path(__file__).read_bytes())
    with browser.open("rb") as executable:
        browser_sha = file_digest(executable, "sha256").hexdigest()
    output = dict(start=start, end=time.time_ns(), pid=os.getpid(), sandbox=True, browser_sha256=browser_sha,
                  workshop_pid=pid, chromium_pid=chrome_pid,
                  chromium=version, pins=pins, runs=captures)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x") as stream:
        json.dump(output, stream, separators=(",", ":"), allow_nan=False)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--chromium", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    require(args.project.resolve(strict=True) == args.project, "use exact physical source root")
    require(not args.output.exists(), "require a new observation")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    capture(args.project, args.chromium, args.output)
    print(json.dumps(dict(raw=args.output.name, sha256=digest(args.output.read_bytes()))))


if __name__ == "__main__":
    main()
