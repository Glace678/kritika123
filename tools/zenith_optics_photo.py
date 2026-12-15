"""【模块职责】验证已授权工坊时域摄影的真实点击、A/B、切镜及默认关闭。
【上游入口与下游输出】启动真实本机 CLI 与浏览器，仅留实际回执散列。
【线程模型与不变量】沙箱启用、网络仅本机、一次一进程。
【安全修改指南（供人类与轻量 AI 阅读）】不得以参数存在代替实际画布像素变化。
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from playwright.sync_api import expect, sync_playwright

from zenith_mesh_recovered_browser import scope_route

ROOT = Path(__file__).resolve().parents[1]


def select_frame(page, frame):
    tail = f"/{frame}/lbs"
    with page.expect_response(lambda r: "/zenith/pose/" in r.url and r.url.endswith(tail)):
        page.locator("#motion-frame").evaluate("""(node,frame) => {
          node.value=String(frame);
          node.dispatchEvent(new Event('change'));
        }""", frame)
    expect(page.locator("#motion-clock")).to_contain_text(f"{frame + 1} / ")


def take(page, prior, enabled, mode):
    page.locator("#temporal-prior").fill(str(prior))
    page.locator("#temporal-enabled").set_checked(enabled)
    with page.expect_response(lambda r: "/zenith/temporal-photo/" in r.url) as response:
        page.locator("#temporal-take").click()
    data = response.value.json()
    expect(page.locator("#temporal-report")).to_contain_text(mode)
    canvas = page.locator("#temporal-picture")
    expect(canvas).to_be_visible()
    if data["mode"] != mode:
        raise AssertionError(data["mode"])
    return {"mode": mode, "count": data["historyPixels"],
            "canvasSha256": hashlib.sha256(canvas.screenshot()).hexdigest(), "wallNs": data["resolveNs"]}


def verify(browser, base, enabled):
    context = browser.new_context(viewport={"width": 1260, "height": 1000})
    context.route("**/*", lambda route: scope_route(route, base))
    try:
        page = context.new_page()
        page.goto(base + "zenith")
        page.locator("summary").filter(has_text="原件动作定格").click()
        with page.expect_response(lambda r: r.url.endswith("/zenith/recovered")) as loaded:
            page.locator("#recover-motion").click()
        token = loaded.value.json()["motion"]["token"]
        page.locator("summary").filter(has_text="实际渲染链").click()
        if not enabled:
            expect(page.locator("#temporal-take")).to_be_hidden()
            path = f"{base}zenith/temporal-photo/{token}/2/1/on"
            if page.request.get(path).status != 404:
                raise AssertionError("Default route exposed")
            return {"disabled": True}
        select_frame(page, 2)
        base_image = hashlib.sha256(page.locator("#mesh-canvas").screenshot()).hexdigest()
        off, on, cut = take(page, 1, False, "off"), take(page, 1, True, "temporal"), take(page, 0, True, "cut")
        after = hashlib.sha256(page.locator("#mesh-canvas").screenshot()).hexdigest()
        if not on["count"] or on["canvasSha256"] == off["canvasSha256"] or base_image != after:
            raise AssertionError("A/B impact missing or main canvas changed")
        if cut["count"] or cut["canvasSha256"] != off["canvasSha256"]:
            raise AssertionError("Cut did not exactly restore current frame")
        return {"disabled": False, "off": off, "on": on, "cut": cut, "mainCanvas": after}
    finally:
        context.close()


def launch(browser, options, enabled):
    command = [sys.executable, "-B", str(ROOT / "model_viewer_upgrade/p9_workshop.py"),
               "--face-capture", options.capture, "--selection", options.selection,
               "--rig-reference", options.reference]
    if enabled:
        command.append("--temporal-photo")
    process = subprocess.Popen(command, text=True, stdout=subprocess.PIPE)
    try:
        greeting = process.stdout.readline().strip()
        location = re.fullmatch(r"Open (http://127\.0\.0\.1:\d+/)", greeting)
        if not location:
            raise RuntimeError("Workshop did not open: " + greeting)
        return verify(browser, location.group(1), enabled)
    finally:
        process.terminate()
        process.wait(timeout=10)
        process.stdout.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("capture", "selection", "reference", "chromium", "output"):
        parser.add_argument("--" + key, required=True)
    args = parser.parse_args()
    os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    os.environ["LIBGL_ALWAYS_SOFTWARE"] = "1"
    with sync_playwright() as runtime:
        flags = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--disable-background-networking"]
        browser = runtime.chromium.launch(executable_path=args.chromium, headless=True,
                                          chromium_sandbox=True, args=flags)
        try:
            result = {"pid": os.getpid(), "default": launch(browser, args, False),
                      "explicit": launch(browser, args, True)}
        finally:
            browser.close()
    with Path(args.output).open("x", encoding="utf-8") as out:
        json.dump(result, out, indent=2)
        out.write("\n")
    print(result["explicit"]["on"])


if __name__ == "__main__":
    main()
