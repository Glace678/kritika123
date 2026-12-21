"""【职责】用真实无头 Chromium 检查工作台入口、走路选帧与战斗旁路，仅截匿名校准视图。"""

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
            data = interact(
                b.new_page(viewport={"width": 850, "height": 730}), url, a.picture
            )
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
