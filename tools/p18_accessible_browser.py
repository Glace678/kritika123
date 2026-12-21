"""【职责】真浏览器验证静态显示设置、连续强度、降闪选项和同源持久化。不播放测试波形。"""

import argparse, hashlib, json, os, re, signal, subprocess, sys
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def interact(browser, base, shot):
    page = browser.new_page(viewport={"width": 760, "height": 690})
    page.set_default_timeout(2400)
    page.goto(base + "/zenith", wait_until="domcontentloaded")
    page.get_by_role("link", name="辨色与低闪设置").click()
    state = page.locator("#state")
    state.filter(has_text="静态预览：standard").wait_for()
    page.locator("#mode").select_option("tritan")
    level = page.locator("#strength")
    level.focus()
    level.press("End")
    level.press("ArrowLeft")
    assert level.input_value() == "99"
    page.locator("#reduce").check()
    page.get_by_role("button", name="应用到本机").click()
    state.filter(has_text="已保存本机显示偏好；静态预览：tritan 99%").wait_for()
    page.reload(wait_until="domcontentloaded")
    state.filter(has_text="静态预览：tritan 99%").wait_for()
    assert page.locator("#reduce").is_checked() and level.input_value() == "99"
    img = page.locator("#frame").get_attribute("src")
    assert img == "sample/tritan/99/soft.png"
    here = base + "/zenith/accessibility/"
    hashes = []
    for key in ("soft", "ordinary"):
        resp = page.request.get(here + "sample/tritan/99/" + key + ".png")
        assert resp.status == 200 and resp.body().startswith(b"\x89PNG\r\n\x1a\n")
        hashes.append(digest(resp.body()))
    assert hashes[0] != hashes[1]
    page.screenshot(path=str(shot))
    return dict(
        browser=browser.version,
        frame=img,
        percent=99,
        persisted_on_reload=True,
        checked_soft_effect_distinct=True,
        soft_sha256=hashes[0],
        ordinary_sha256=hashes[1],
        screenshot_sha256=digest(shot.read_bytes()),
        actual_original_client=False,
        visible_flash_test=False,
    )


def main(a):
    script = ROOT / "model_viewer_upgrade/p9_workshop.py"
    env = dict(os.environ, PYTHONPATH=str(ROOT) + os.pathsep + str(script.parent))
    bound = []
    for path in (a.runner, a.vertex, a.fragment, a.icd):
        bound.extend([str(path.resolve()), digest(path.read_bytes())])
    p = subprocess.Popen(
        [sys.executable, "-u", str(script), "--port", "0", "--p18-display", *bound],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    try:
        line = next((s for s in p.stdout if "Open http://127.0.0.1:" in s), None)
        if not line:
            raise RuntimeError("local workshop did not open")
        base = re.search(r"Open (http://127[.]0[.]0[.]1:[0-9]+)", line)[1]
        with sync_playwright() as pw:
            b = pw.chromium.launch(
                executable_path=str(a.chromium.resolve()),
                headless=True,
                chromium_sandbox=True,
                args=[
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--use-angle=swiftshader",
                ],
            )
            try:
                result = interact(b, base, a.shot)
            finally:
                b.close()
    finally:
        if p.poll() is None:
            p.send_signal(signal.SIGINT)
            try:
                p.wait(timeout=1)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
    a.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for key in ("chromium", "runner", "vertex", "fragment", "icd", "shot", "out"):
        ap.add_argument("--" + key, required=True, type=Path)
    main(ap.parse_args())
