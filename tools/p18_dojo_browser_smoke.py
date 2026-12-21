"""【模块职责】一次沙箱 Chromium 实验验证 Java 道场的真实控制、画面与 Web Audio 调度。
【上下游】取显式 JDK/构建/依赖/私有索引，通过正常本机 HTTP 和真实按键生成证据。
【不变量】不联网、不启动游戏、没有实体喇叭或手机；原表只观察，教学 HP 只存在内存。
【修改指南】独立检查画布像素、警报时机与无人轮询时钟，不用 DOM 文案证明物理效果。
"""

import argparse
import io
from PIL import Image
import signal
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic, sleep
from urllib.request import urlopen
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def snapshot_colors(page, path):
    blob = page.locator("#arena").screenshot(timeout=1500)
    with Image.open(io.BytesIO(blob)) as frame:
        pixels = {rgb: n for n, rgb in frame.convert("RGB").getcolors(frame.width * frame.height)}
    stock = {"gold": (245, 209, 123), "teal": (136, 215, 197), "peach": (230, 177, 141)}
    counts = {k: pixels.get(v, 0) for k, v in stock.items()}
    if not all(counts.values()):
        raise ValueError("the visible canvas screenshot lost a required color")
    with path.open("xb") as output:
        output.write(blob)
    return counts


def numeric(page, label, condition):
    until = monotonic() + 3.5
    while monotonic() < until:
        value = page.locator("#arena").get_attribute(label)
        if value is not None and condition(float(value)):
            return
        page.wait_for_timeout(40)
    raise ValueError("published canvas attribute did not reach its expected value: " + label)


@contextmanager
def workshop(args):
    script = ROOT / "model_viewer_upgrade" / "p9_workshop.py"
    extra = [
        str(args.java),
        str(args.jar),
        args.jar_sha256,
        str(args.libs),
        str(args.index),
        args.index_sha256,
    ]
    en = dict(os.environ, PYTHONPATH=str(ROOT) + os.pathsep + str(script.parent))
    p = subprocess.Popen(
        [sys.executable, "-u", str(script), "--port", "0", "--p18-dojo", *extra],
        env=en,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        for line in p.stdout:
            hit = re.search(r"Open (http://127[.]0[.]0[.]1:[0-9]+)", line)
            if hit:
                break
        else:
            raise ValueError("practice workshop did not start")
        yield hit.group(1)
    finally:
        p.send_signal(signal.SIGINT if os.name == "posix" else signal.SIGTERM)
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def live_signals(page, args):
    page.locator("#sound").click()
    assert page.locator("#sound").get_attribute("aria-pressed") == "true"
    page.locator("#level").select_option("70")
    page.locator("#mode").select_option("authored-practice")
    page.locator("#begin").click()
    page.locator('#arena[data-level="70"]').wait_for()
    page.keyboard.down("g")
    try:
        page.locator('#arena[data-rings="1"][data-player-guard="true"]:not([data-chimes="0"])').wait_for()
        colors = snapshot_colors(page, args.png)
        page.locator('#arena[data-last-resolved="guard"]').wait_for()
    finally:
        page.keyboard.up("g")
    hp = int(page.locator("#arena").get_attribute("data-player-hp"))
    page.keyboard.down("ArrowUp")
    try:
        numeric(page, "data-player-z", lambda v: v < -0.05)
    finally:
        page.keyboard.up("ArrowUp")
    value = float(page.locator("#arena").get_attribute("data-player-z"))
    return {
        "guarded_practice_hp": hp,
        "actual_canvas_rgb_pixel_counts_during_warning": colors,
        "keyboard_changed_server_z": value,
        "browser_chimes_scheduled": int(page.locator("#arena").get_attribute("data-chimes")),
    }


def stock_and_clock(page, origin):
    page.locator("#level").select_option("40")
    page.locator("#group").select_option("squad")
    page.locator("#mode").select_option("stock-observe")
    page.locator("#begin").click()
    page.locator('#arena[data-level="40"][data-mode="STOCK_OBSERVE"]').wait_for()
    numeric(page, "data-current-tick", lambda v: v >= 20)
    page.locator("#wall").check()
    page.locator('#arena[data-wall="true"]').wait_for()
    snap = page.request.get(origin + "/zenith/sparring/state").json()["room"]
    assert snap["practice_player_hp"] == 100 and len(snap["npcs"]) == 3 and snap["wall"]
    page.goto("about:blank")
    url = origin + "/zenith/sparring/state"
    with urlopen(url, timeout=2) as handle:
        before = json.load(handle)["room"]["tick"]
    start = monotonic()
    sleep(0.39)
    with urlopen(url, timeout=2) as handle:
        after = json.load(handle)["room"]["tick"]
    elapsed = monotonic() - start
    assert after - before >= 4 and after - before <= elapsed * 20 + 2
    return {
        "stock_observation_hp": snap["practice_player_hp"],
        "real_npcs": len(snap["npcs"]),
        "actual_server_wall": snap["wall"],
        "unpolled_interval_seconds": round(elapsed, 3),
        "unpolled_independent_java_ticks": after - before,
    }


def proof(args, origin):
    with sync_playwright() as pw:
        b = pw.chromium.launch(
            executable_path=str(args.chromium),
            chromium_sandbox=True,
            headless=True,
            args=["--disable-background-networking", "--disable-component-update", "--use-angle=swiftshader"],
        )
        try:
            return drive(b, args, origin)
        finally:
            b.close()


def drive(browser, args, origin):
    page = browser.new_page(viewport={"width": 990, "height": 730})
    page.set_default_timeout(3700)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route(
        "**/*",
        lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort(),
    )
    page.goto(origin + "/zenith/dojo-debug")
    page.locator('a[href="/zenith/sparring/"]').click()
    page.locator("#begin:not([disabled])").wait_for()
    first = live_signals(page, args)
    second = stock_and_clock(page, origin)
    assert not errors
    return {
        "browser": browser.version,
        "scope": "real loopback Chromium and Java; no physical audio or game",
        **first,
        **second,
        "page_errors": errors,
        "canvas_png_sha256": hashlib.sha256(args.png.read_bytes()).hexdigest(),
    }


def main():
    ap = argparse.ArgumentParser()
    for n in ("chromium", "java", "jar", "libs", "index", "output", "png"):
        ap.add_argument("--" + n, type=Path, required=True)
    for n in ("jar-sha256", "index-sha256"):
        ap.add_argument("--" + n, required=True)
    args = ap.parse_args()
    start = monotonic()
    with workshop(args) as origin:
        result = proof(args, origin)
    result["wall_seconds"] = round(monotonic() - start, 3)
    with args.output.open("x", encoding="utf8") as out:
        out.write(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
