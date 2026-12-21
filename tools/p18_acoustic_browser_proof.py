"""【模块职责】从现有工坊首页打开实际声学房，切换几何、加载播放并独立解网络返回的 WAV。
【上下游】机主明确选的库、独立摘要、受限本机 Chromium 和新的测试目录；不访问外部网站。
【不变量】马达保持零；浏览器确认的是可播放和设备接口状态，不等于人的听力或周边振动。
【修改指南】按钮、音轨、几何与频谱应来自同一案例，不能用字符串存在代替真实页面操作。
"""

import argparse
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import wave
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def workshop(library, sha):
    script = ROOT / "model_viewer_upgrade/p9_workshop.py"
    env = dict(os.environ, PYTHONPATH=str(ROOT) + os.pathsep + str(script.parent))
    cmd = [sys.executable, "-u", str(script), "--port", "0", "--p18-acoustics", str(library), sha]
    p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for line in p.stdout:
            found = re.search(r"Open (http://127[.]0[.]0[.]1:[0-9]+)", line)
            if found:
                break
        else:
            raise RuntimeError("workshop failed to start")
        yield found[1]
    finally:
        p.send_signal(signal.SIGINT)
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def interact(page, url, out):
    page.set_default_timeout(3200)
    page.route(
        "**/*",
        lambda route: route.continue_() if route.request.url.startswith(url + "/") else route.abort(),
    )
    page.goto(url + "/zenith")
    page.locator('a[href="/zenith/acoustics/"]').click()
    page.locator('#plot[data-case="open"]').wait_for()
    page.locator("#scene").select_option("stone")
    page.locator('#plot[data-case="stone"]').wait_for()
    stone = page.locator("#geometry").inner_text()
    assert "8/8" in stone
    page.locator("#play").click()
    playing = page.locator('#plot[data-playing="yes"]')
    playing.wait_for()
    t = float(playing.get_attribute("data-seconds"))
    page.locator("#stop").click()
    page.locator("#scene").select_option("corner")
    page.locator('#plot[data-case="corner"]').wait_for()
    blocked = page.locator("#geometry").inner_text()
    page.locator("#scene").select_option("clear")
    page.locator('#plot[data-case="clear"]').wait_for()
    download = page.request.get(url + "/zenith/acoustics/clear.wav")
    assert download.ok
    body = download.body()
    with wave.open(io.BytesIO(body)) as f:
        assert (f.getnchannels(), f.getframerate(), f.getnframes()) == (2, 48000, 67200)
    assert page.locator("#pct").inner_text() == "0%" and "0/8" in page.locator("#geometry").inner_text()
    page.locator("#scene").select_option("corner")
    page.locator('#plot[data-case="corner"]').wait_for()
    shot = out / "acoustic-workshop.png"
    page.screenshot(path=str(shot))
    return {
        "stone_label": stone,
        "corner_label": blocked,
        "real_audio_position_s": t,
        "decoded_wav_frames": 67200,
        "download_sha256": hashlib.sha256(body).hexdigest(),
        "screenshot_sha256": hashlib.sha256(shot.read_bytes()).hexdigest(),
        "haptics_ui_percent": 0,
        "physical_haptics_measured": False,
        "physical_controller_test": "not_run",
    }


def main(a):
    with workshop(a.library, a.sha256) as url, sync_playwright() as p:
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
            facts = interact(b.new_page(viewport={"width": 870, "height": 780}), url, a.out)
            facts["browser"] = b.version
        finally:
            b.close()
    (a.out / "browser-proof.json").write_text(json.dumps(facts, indent=2) + "\n")
    return facts


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for k in ("library", "chromium", "out"):
        p.add_argument("--" + k, required=True, type=Path)
    p.add_argument("--sha256", required=True)
    a = p.parse_args()
    print(json.dumps(main(a)))
