"""真实回环页面：通过正常 UI 移动、保存自己的匿名轨迹、倒带、播放原分支并切换 IK 地表。"""

import argparse, hashlib, json, os, re, signal, subprocess, sys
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
        raise RuntimeError("practice time room did not start")
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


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
    page.wait_for_function(
        "parseInt((document.querySelector('#clock').textContent.match(/当前 (\\d+)/)||[])[1])>=65"
    )
    page.keyboard.up("d")
    enter(page, "/ghost save 练习一")
    page.locator("#reply").filter(has_text="已存").wait_for()
    saved = page.locator("#reply").inner_text()
    enter(page, "/rewind 1")
    page.locator("#clock").filter(has_text="分叉 1").wait_for()
    branch = page.locator("#clock").inner_text()
    enter(page, "/ghost play 练习一")
    page.locator("#clock").filter(has_text="幽灵源帧").wait_for()
    clock = page.locator("#clock").inner_text()
    state = page.request.get(url + "/zenith/time-room/state").json()
    page.locator("#surface").select_option("steps")
    page.locator("#foot-text").filter(has_text="steps").wait_for()
    before = page.locator("#foot-text").inner_text()
    page.locator("#row").press("End")
    page.wait_for_function(
        "document.querySelector('#foot-text').textContent!==" + json.dumps(before)
    )
    foot = page.locator("#foot-text").inner_text()
    page.screenshot(path=str(out / "timebox-room.png"))
    return dict(
        home_link=True,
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
            doc = observe(
                browser.new_page(viewport={"width": 1020, "height": 790}), url, a.out
            )
            doc["chromium"] = browser.version
        finally:
            browser.close()
    doc["sha256"] = sha(a.out / "timebox-room.png")
    (a.out / "browser.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for name in ("out", "native", "track", "java", "jar", "libs", "chromium"):
        ap.add_argument("--" + name, type=Path, required=True)
    ap.add_argument("--source-sha", required=True)
    main(ap.parse_args())
