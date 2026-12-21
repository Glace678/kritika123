#!/usr/bin/env python3
"""【模块职责】用本机原工坊和沙箱 Chromium 对照同一网格、两种地图视角的真实像素。
【上游入口与下游输出】--chromium 是本机可执行程序，--output 为新 JSON；可用 --compare 对比旧 JSON。
【线程模型与不变量】仅绑定 127.0.0.1；只用自生成几何和地图，拦截所有外部请求。
【安全修改指南】保留 CSP、浏览器沙箱及资源许可限制；软件光栅结果不可充作物理 GPU 实测。
"""

import argparse
import hashlib
import io
import json
from pathlib import Path
import sys
from threading import Thread

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "model_viewer_upgrade"), str(ROOT), str(ROOT / "tools")]
from p9_workshop import server


def sample_map(index):
    name = f"phase18-synthetic-map-{index}"
    objects = [
        {"index": 0, "resource": "sample-cube", "position": [0, 0, 0]},
        {"index": 1, "resource": "sample-bell", "position": [7 * index, 1, 17]},
        {"index": 2, "resource": "sample-spire", "position": [-4, 3 * index, 8]},
    ]
    lamps = [
        {
            "index": 0,
            "resource": "sample-lamp",
            "position": [4, 3, 8 * index],
            "voxel": [0, 0, index],
        }
    ]
    raw = json.dumps([name, objects, lamps], sort_keys=True).encode()
    digest = hashlib.sha256(raw).hexdigest()
    layout = {
        "schema": "zenith-streamed-map-layout-v1",
        "map": name,
        "sourceSha256": digest,
        "sourceBytes": len(raw),
        "installed": False,
        "objects": objects,
        "environment": lamps,
        "environmentCoverage": {"instances": 1, "occupied": 1},
        "environmentVoxelMetres": 8,
    }
    return (name, digest), json.dumps(layout, separators=(",", ":")).encode()


class ExampleLayouts:
    def __init__(self):
        self.maps, self.layouts = zip(sample_map(1), sample_map(2))

    def load(self, slot):
        return self.layouts[slot]


def capture(canvas, destination=None):
    png = canvas.screenshot(animations="disabled", timeout=4000)
    with Image.open(io.BytesIO(png)) as image:
        rgb = image.convert("RGB")
    if destination is not None:
        with destination.open("xb") as output:
            output.write(png)
    colors = rgb.getcolors(rgb.width * rgb.height)
    if not colors or len(colors) < 16:
        raise AssertionError("blank canvas")
    return [rgb.width, rgb.height, len(colors), hashlib.sha256(rgb.tobytes()).hexdigest()]


def collect_asset(origin, assets, errors, reply):
    path = reply.url.removeprefix(origin)
    if reply.url.startswith(origin + "/") and path.split("?")[0].endswith(".js"):
        assets.add(path)
        if reply.status != 200:
            errors.append(f"{reply.status}: {path}")


def inspect_page(browser, origin, kind, frames):
    initial_file = frames / ("workshop-" + kind + "-initial.png") if frames else None
    changed_file = frames / ("workshop-" + kind + "-changed.png") if frames else None
    page = browser.new_page(viewport={"width": 1150, "height": 800}, device_scale_factor=1)
    errors, assets = [], set()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("response", lambda reply: collect_asset(origin, assets, errors, reply))
    page.route(
        "**/*",
        lambda route: route.continue_()
        if route.request.url.startswith(origin + "/")
        else route.abort(),
    )
    try:
        if kind == "view":
            page.goto(origin + "/zenith", wait_until="domcontentloaded", timeout=8000)
            page.get_by_text("本机几何预览已就绪", exact=False).wait_for(timeout=6000)
            canvas = page.locator("#mesh-canvas")
            initial = capture(canvas, initial_file)
            page.locator("#rotation").press("PageUp")
        else:
            page.goto(origin + "/zenith/stream-map", wait_until="domcontentloaded", timeout=8000)
            page.locator("#stream-status").filter(has_text="phase18-synthetic-map-1").wait_for(
                timeout=6000
            )
            canvas = page.locator("#stream-canvas")
            initial = capture(canvas, initial_file)
            page.locator("#stream-view").select_option(index=1)
        changed = capture(canvas, changed_file)
    finally:
        page.close()
    if initial == changed or errors:
        raise AssertionError([kind, errors, initial, changed])
    return {"initial": initial, "changed": changed, "local_js": sorted(assets), "errors": errors}


def run(executable, frames=None):
    with server(0, stream_map=ExampleLayouts()) as app, sync_playwright() as pw:
        task = Thread(target=app.serve_forever, daemon=True)
        task.start()
        try:
            origin = "http://127.0.0.1:" + str(app.server_port)
            with pw.chromium.launch(
                executable_path=str(executable.resolve()),
                headless=True,
                chromium_sandbox=True,
                args=[
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--use-angle=swiftshader",
                ],
            ) as browser:
                return {
                    "browser": browser.version,
                    "renderer": "requested ANGLE/SwiftShader",
                    "view": inspect_page(browser, origin, "view", frames),
                    "map": inspect_page(browser, origin, "map", frames),
                }
        finally:
            app.shutdown()
            task.join()


def compare_pixels(evidence, baseline):
    for kind in ("view", "map"):
        for frame in ("initial", "changed"):
            if evidence[kind][frame] != baseline[kind][frame]:
                raise AssertionError(f"different pixels: {kind}/{frame}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--chromium", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--frames", type=Path, help="保存四张原始画布 PNG；须为新目录")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use a new output file")
    if args.frames is not None:
        args.frames.mkdir(exist_ok=False)
    evidence = run(args.chromium, args.frames)
    if args.compare:
        baseline = json.loads(args.compare.read_text(encoding="utf-8"))
        compare_pixels(evidence, baseline)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(evidence, output, ensure_ascii=False, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
