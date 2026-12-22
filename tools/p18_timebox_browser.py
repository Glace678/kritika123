"""【职责】从真实页面保存、回退并重播自己的训练轨迹。
【输入输出】自有 Java、原生 IK 和公开步态 → Edge 实测 JSON 和页面截图。
【不变量】保持 CSP 和浏览器沙箱；只操作启动的本地训练室。
【复核】检查 600 帧、10 秒、两个分支和 238 号源帧。"""

import argparse, hashlib, json, os, re, subprocess, sys
from contextlib import contextmanager
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


@contextmanager
def workshop(a):
    script = ROOT / "model_viewer_upgrade/p9_workshop.py"
    d = a.out / "browser-vault"
    d.mkdir()
    argv = [
        sys.executable,
        "-u",
        str(script),
        "--port",
        "0",
        "--stop-on-stdin-eof",
        "--p18-timebox",
        str(a.java),
        str(a.jar),
        sha(a.jar),
        str(a.libs),
        str(d),
        "--p18-foot",
        str(a.native),
        sha(a.native),
        str(a.track),
        a.source_sha,
    ]
    proc = subprocess.Popen(
        argv,
        env=dict(os.environ, PYTHONPATH=str(ROOT) + os.pathsep + str(script.parent)),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf8",
        errors="replace",
    )
    try:
        for line in proc.stdout:
            m = re.search(r"Open (http://127[.]0[.]0[.]1:[0-9]+)", line)
            if m:
                yield m[1]
                return
        raise RuntimeError("practice time room did not start")
    finally:
        proc.stdin.close()
        proc.wait(timeout=12)


def enter(page, text):
    v = page.locator("#command")
    v.fill(text)
    v.press("Enter")


def observe(page, url, out):
    page.set_default_timeout(3000)
    page.goto(url + "/zenith", wait_until="domcontentloaded")
    page.get_by_role("link", name="倒带与幽灵练习室").click()
    page.locator("#foot-text").filter(has_text="源帧").wait_for()
    page.locator("#command").fill("")
    page.locator("h1").click()
    page.keyboard.down("d")
    page.locator("#clock").filter(has_text="可保存 600 帧").wait_for(timeout=35000)
    full = page.locator("#clock").inner_text()
    page.keyboard.up("d")
    enter(page, "/ghost save 练习一")
    page.locator("#reply").filter(has_text="已存").wait_for()
    saved = page.locator("#reply").inner_text()
    enter(page, "/rewind 10")
    page.locator("#clock").filter(has_text="分叉 1").wait_for()
    branch = page.locator("#clock").inner_text()
    enter(page, "/ghost play 练习一")
    page.locator("#clock").filter(has_text="幽灵源帧").wait_for()
    clock = page.locator("#clock").inner_text()
    state = page.request.get(url + "/zenith/time-room/state").json()
    page.locator("#surface").select_option("steps")
    page.locator("#foot-text").filter(has_text="steps").wait_for()
    page.locator("#row").press("End")
    page.locator("#foot-text").filter(has_text=re.compile(r"源帧 238[｜|]")).wait_for()
    foot = page.locator("#foot-text").inner_text()
    page.screenshot(path=str(out / "timebox-room.png"))
    return dict(
        home_link=True,
        full_window=full,
        requested_rewind_seconds=10,
        saved=saved,
        branch=branch,
        ghost=clock,
        source_tick=state.get("ghost_source_tick"),
        live_tick=state["tick"],
        real_wall_clock_missed_slots=state["missed_clock_slots"],
        display_arrays=list(map(len, [state["self"], state.get("ghost", [])])),
        foot=foot,
    )


def main(a):
    with workshop(a) as url, sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=str(a.chromium),
            chromium_sandbox=True,
            headless=True,
            args=["--disable-background-networking", "--disable-component-update"],
        )
        try:
            doc = observe(browser.new_page(viewport={"width": 1020, "height": 790}), url, a.out)
            doc["chromium"] = browser.version
        finally:
            browser.close()
    doc["sha256"] = sha(a.out / "timebox-room.png")
    (a.out / "browser.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for name in ("out", "native", "track", "java", "jar", "libs", "chromium"):
        ap.add_argument("--" + name, type=Path, required=True)
    ap.add_argument("--source-sha", required=True)
    main(ap.parse_args())
