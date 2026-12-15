"""【模块职责】在离线 Chromium 真正操作既有工坊与新增几何界面，核对交互和软件光栅像素。
【上游入口与下游输出】私有本机回环服务与用户给的 FE126 压缩包；只输出区域散列、帧数组和诊断 PNG。
【线程模型与不变量】每进程新浏览器，网络只准访问当前回环地址。没有把 Node 逻辑测试等同于实际绘制。
【安全修改指南（供人类与轻量 AI 阅读）】更改加载/镜头/属性后需同时验证原网格、低模、SDF、旧路由与拒绝路径。
"""

import argparse
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import sys
import threading
import time
import zipfile

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "model_viewer_upgrade"))
from p9_workshop import server


def require(value, detail):
    if not value:
        raise AssertionError(detail)


@contextmanager
def workshop():
    local = server(0)
    serving = threading.Thread(target=local.serve_forever, daemon=True)
    serving.start()
    try:
        yield local.server_port
    finally:
        local.shutdown()
        local.server_close()
        serving.join(timeout=5)


def local_status(port, method, path, headers=None, data=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        connection.request(method, path, data, headers or {})
        result = connection.getresponse()
        return result.status, result.read()
    finally:
        connection.close()


def http_controls(port):
    expect = [
        ("GET", "/sample", None, None, 200),
        ("GET", "/zenith", {"Host": "localhost:" + str(port)}, None, 403),
        ("POST", "/zenith/inspect", {"Content-Type": "text/plain"}, b"xyz", 415),
        ("POST", "/zenith/inspect", {"Content-Type": "application/octet-stream"}, bytes(32), 422),
        ("POST", "/zenith/inspect", {"Content-Type": "application/octet-stream"}, b"", 413),
        ("GET", "/zenith/not-real", None, None, 404),
    ]
    for method, path, headers, body, status in expect:
        code, _ = local_status(port, method, path, headers, body)
        require(code == status, "Unexpected control: " + path)
    return len(expect)


def select_asset(archive, choice):
    with zipfile.ZipFile(archive, "r") as bundle:
        candidates = [item for item in bundle.infolist() if item.filename.lower().endswith(".mesh")]
        info = candidates[choice]
        require(128 < info.file_size < 4_194_304, "Unexpected private source size")
        data = bundle.read(info)
    return {"name": info.filename.split("/")[-1], "mimeType": "application/octet-stream", "buffer": data}


def image_digest(locator):
    return hashlib.sha256(locator.screenshot()).hexdigest()


def attributes(page):
    return page.eval_on_selector("#mesh-canvas", """canvas => {
      const gl = canvas.getContext('webgl2');
      const ext = gl.getExtension('WEBGL_debug_renderer_info');
      const data = new Uint8Array(canvas.width * canvas.height * 4);
      gl.readPixels(0, 0, canvas.width, canvas.height, gl.RGBA, gl.UNSIGNED_BYTE, data);
      const color = [data[0], data[1], data[2]];
      let pixels = 0;
      let outline = 0;
      for (let i = 0; i < data.length; i += 4) {
        if (data[i] !== color[0] || data[i+1] !== color[1] || data[i+2] !== color[2]) {
          pixels += 1;
        }
        if (data[i] === 7 && data[i+1] === 15 && data[i+2] === 20) {
          outline += 1;
        }
      }
      return {renderer: ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER),
              pixels, outline, error: gl.getError(), octType: gl.getVertexAttrib(2, gl.VERTEX_ATTRIB_ARRAY_TYPE),
              octSize: gl.getVertexAttrib(2, gl.VERTEX_ATTRIB_ARRAY_SIZE),
              octNormalized: gl.getVertexAttrib(2, gl.VERTEX_ATTRIB_ARRAY_NORMALIZED)};
    }""")


def animation_frames(page):
    return page.evaluate("""async () => {
      const values = [];
      const slider = document.getElementById('rotation');
      let then = performance.now();
      for (let i = 0; i < 60; i += 1) {
        await new Promise(requestAnimationFrame);
        slider.value = (i * 6 - 180).toString();
        slider.dispatchEvent(new Event('input'));
        const now = performance.now();
        values.push(Math.round((now - then) * 1000000));
        then = now;
      }
      return values;
    }""")


def mesh_test(page, file, output):
    page.wait_for_function("document.querySelector('#metrics').value.includes('原创几何样例')")
    canvas = page.locator("#mesh-canvas")
    baseline = image_digest(canvas)
    page.locator("#mesh-file").set_input_files(file)
    page.wait_for_function("!document.querySelector('#subdivide').disabled")
    native = attributes(page)
    source = image_digest(canvas)
    require(native["pixels"] > 1000 and native["error"] == 0, "Source mesh did not render")
    require(native["octType"] == 5122 and native["octSize"] == 2 and native["octNormalized"], "No SNORM16")
    require(baseline != source, "User file not rendered")
    page.locator("#subdivide").click()
    page.wait_for_function("document.querySelector('#mesh-version').value === 'refined'")
    refined = image_digest(canvas)
    mesh_text = page.locator("#metrics").input_value()
    require(refined != source, "Refined raster did not change")
    page.locator("#mesh-version").select_option("source")
    require(image_digest(canvas) == source, "A/B did not restore identical source pixels")
    page.locator("#outline").uncheck()
    no_outline = image_digest(canvas)
    require(no_outline != source, "Oct16 outline control did not affect any pixels")
    page.locator("#outline").check()
    if output is not None:
        canvas.screenshot(path=output / "native-private.png")
    frames = animation_frames(page)
    require(len(frames) == 60 and min(frames) > 0, "Missing software frames")
    return {"source": source, "croppedRefined": refined, "outlineOff": no_outline, "gpu": native,
            "samplesNs": frames, "refinedLabel": mesh_text}


def face_test(page, output):
    page.locator("#face-tab").click()
    page.wait_for_function("document.querySelector('#metrics').value.includes('24 方向')")
    canvas = page.locator("#sdf-canvas")
    regular = image_digest(canvas)
    pairs = {}
    for angle in (-180, 180, -51, 51):
        js = """angle => {
          const slider = document.getElementById('azimuth');
          slider.value = angle;
          slider.dispatchEvent(new Event('input'));
        }"""
        page.evaluate(js, str(angle))
        pairs[str(angle)] = image_digest(canvas)
    require(pairs["-180"] == pairs["180"], "SDF seam at full angular wrap")
    require(pairs["-51"] != pairs["51"], "SDF did not relight")
    page.locator("#field").check()
    require(image_digest(canvas) != pairs["51"], "Distance debug view did not change pixels")
    if output is not None:
        canvas.screenshot(path=output / "safe-procedural-face.png")
    page.locator("#mesh-tab").click()
    require(page.locator("#mesh-canvas").is_visible(), "Original viewport did not resume")
    return {"default": regular, "angles": pairs}


def run_browser(browser, base, file, output):
    context = browser.new_context(viewport={"width": 1260, "height": 830})
    failures = []
    try:
        context.route("**/*", lambda route:
                      route.continue_() if route.request.url.startswith(base) else route.abort())
        page = context.new_page()
        page.on("pageerror", lambda error: failures.append(str(error)))
        page.goto(base, wait_until="domcontentloaded")
        page.get_by_text("穹极网格观察室", exact=True).click()
        page.wait_for_url(base + "zenith")
        require(not failures, "Unexpected page bootstrap error")
        mesh = mesh_test(page, file, output)
        face = face_test(page, output)
        require(not failures, "Unexpected page error: " + repr(failures)[:200])
        return {"browser": browser.version, "mesh": mesh, "face": face}
    finally:
        context.close()


def run(options):
    if options.images:
        options.images.mkdir()
    with workshop() as port, sync_playwright() as api:
        num_controls = http_controls(port)
        base = f"http://127.0.0.1:{port}/"
        begin = time.perf_counter_ns()
        arguments = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader",
                     "--disable-background-networking", "--disable-component-update"]
        browser = api.chromium.launch(executable_path=options.chromium, headless=True,
                                      chromium_sandbox=True, args=arguments)
        try:
            data = run_browser(browser, base, select_asset(options.archive, options.mesh), options.images)
        finally:
            browser.close()
    data.update({"pid": os.getpid(), "httpChecks": num_controls, "elapsedNs": time.perf_counter_ns() - begin,
                 "scope": "Deliberately isolated software WebGL2 + 2D, not native Direct3D9"})
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print("Browser", data["browser"], "PID", data["pid"], "covered native pixels", data["mesh"]["gpu"]["pixels"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--mesh", type=int, choices=(0, 1), required=True)
    parser.add_argument("--chromium", default="/usr/bin/chromium")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--images", type=Path)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
