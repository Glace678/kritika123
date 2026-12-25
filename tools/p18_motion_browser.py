"""【职责】通过真实 Chromium 操作原创工作台选帧与战斗旁路。
【上下游】显式动作输入和普通浏览器表单产生截图及匿名回执。
【不变量】WebGL 恢复验证使用自有双人合成片段，不代表原生游戏或实体设备。
【修改指南】分别检查选中帧、实际画布像素和浏览器自身的设备状态事件。"""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def workshop(inputs):
    app = ROOT / "model_viewer_upgrade/p9_workshop.py"
    env = dict(os.environ, PYTHONPATH=str(ROOT) + os.pathsep + str(app.parent))
    proc = subprocess.Popen(
        [sys.executable, "-u", str(app), "--port", "0", "--p18-motion", *inputs],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        for line in proc.stdout:
            m = re.search(r"Open (http://127[.]0[.]0[.]1:[0-9]+)", line)
            if m:
                yield m[1]
                return
        raise RuntimeError("motion workshop did not start")
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def interact(page, url, screenshot):
    page.set_default_timeout(1700)
    page.goto(url + "/zenith", wait_until="domcontentloaded")
    page.get_by_role("link", name="步迹对照室").click()
    page.locator("#status").filter(has_text="候选源帧").wait_for()
    first = page.locator("#status").inner_text()
    page.locator("#row").press("End")
    endpoint = page.locator("#row").get_attribute("max")
    active = page.request.get(url + "/zenith/motion-room/frame/walk/" + endpoint).json()
    want = "观测源帧 " + str(active["observed"]["frame"]) + "｜候选源帧"
    page.locator("#status").filter(has_text=want).wait_for()
    last = page.locator("#status").inner_text()
    page.screenshot(path=str(screenshot))
    page.locator("#mode").select_option("combat")
    page.locator("#status").filter(has_text="原片旁路").wait_for()
    bypass = page.locator("#status").inner_text()
    assert (
        first != last
        and active["match"]
        and active["observed"]["frame"] > 0
    )
    unknown = page.request.get(url + "/zenith/motion-room/frame/unknown/0").json()
    assert unknown["match"] is None and unknown["transition"]["state"] == "bypass"
    return dict(
        home_link=True,
        first=first,
        last=last,
        captured_mode="walk",
        combat=bypass,
        unknown=unknown["transition"]["state"],
        screenshot_sha256=hashlib.sha256(screenshot.read_bytes()).hexdigest(),
    )


def recovery_fixture():
    frames = []
    for tick in range(1, 13):
        actors = [
            {"position": [side * (1 + tick * .025), 0, .1], "velocity": [side * .1, 0, 0],
             "combat": False, "hp": 100, "event": 0} for side in (-1, 1)
        ]
        frames.append(dict(tick=tick, actors=actors, sha256=hashlib.sha256(str(tick).encode()).hexdigest()))
    return json.dumps({"schema": "zenith-local-round-view-v1", "hz": 60, "rated": False,
                       "rounds": [{"frames": frames}]}).encode()


def replay_context_recovery(page, url, snapshot=None):
    """A real WebGL loss on our two-actor offline fixture, not an assertion about device hardware."""
    page.goto(url + "/zenith/life-replay", wait_until="domcontentloaded")
    page.locator("#life-file").set_input_files(
        {"name": "local-motion.json", "mimeType": "application/json", "buffer": recovery_fixture()})
    page.locator("#life-frame:not(:disabled)").wait_for()
    page.locator("#life-on").check()
    slider = page.locator("#life-frame")
    slider.press("End")
    slider.press("ArrowLeft")
    report = page.locator("#life-report")
    report.filter(has_text="Tick 11").wait_for()
    canvas = page.locator("#life-canvas")
    before = canvas.screenshot()
    assert canvas.evaluate("""node => {
        const api = node.getContext("webgl2").getExtension("WEBGL_lose_context");
        if (!api) return false;
        window.replayRecovery = {api, lost: false, restored: false, canceled: false};
        node.addEventListener("webglcontextlost", event => {
          window.replayRecovery.lost = event.isTrusted;
          window.replayRecovery.canceled = event.defaultPrevented;
        }, {once:true});
        node.addEventListener("webglcontextrestored", event => {
          window.replayRecovery.restored = event.isTrusted;
        }, {once:true});
        api.loseContext(); return true;
    }""")
    page.wait_for_function("window.replayRecovery.lost")
    assert page.evaluate("window.replayRecovery.canceled"), "WebGL loss left the ordinary replay unrecoverable"
    report.filter(has_text="选帧保留").wait_for()
    page.evaluate("window.replayRecovery.api.restoreContext()")
    page.wait_for_function("window.replayRecovery.restored", timeout=5500)
    report.filter(has_text="Tick 11").wait_for()
    after = canvas.screenshot()
    assert before == after and slider.input_value() == "10" and page.locator("#life-on").is_checked()
    assert page.locator("#life-play").inner_text() == "播放"
    if snapshot:
        Path(snapshot).write_bytes(after)
    return {"unchanged_frame": 11, "same_pixels": True, "still_paused": True,
            "canvas_png_sha256": hashlib.sha256(after).hexdigest(), "source": "local two-actor fixture"}


def main(a):
    with workshop(a.sources) as url, sync_playwright() as p:
        b = p.chromium.launch(
            executable_path=str(a.chromium),
            chromium_sandbox=True,
            headless=True,
            args=[
                "--disable-background-networking",
                "--disable-component-update",
                "--use-angle=swiftshader",
            ],
        )
        try:
            page = b.new_page(viewport={"width": 850, "height": 730})
            data = interact(page, url, a.picture)
            data["replay_gpu_recovery"] = replay_context_recovery(page, url)
            data["chromium"] = b.version
        finally:
            b.close()
    a.out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("sources", nargs=6)
    for k in ("picture", "out", "chromium"):
        ap.add_argument("--" + k, required=True, type=Path)
    main(ap.parse_args())
