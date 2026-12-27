"""【职责】用正常浏览器观察只复制命令的房码卡，不连接公开服务或真实游戏。"""

import argparse, hashlib, json
from pathlib import Path
from playwright.sync_api import sync_playwright
from common.p18_workshop_browser import open_workshop


def interact(browser, url, shot):
    page = browser.new_page(viewport={"width": 780, "height": 700})
    page.set_default_timeout(1800)
    page.goto(url + "/zenith", wait_until="domcontentloaded")
    page.get_by_role("link", name="六位房码卡").click()
    button = page.get_by_role("button", name="复制入队命令")
    page.locator("#code").fill("OI01LL")
    assert button.is_disabled()
    page.locator("#code").fill("k7m9p2")
    assert button.is_enabled()
    assert page.locator("#state").inner_text() == "/room join K7M9P2"
    button.click()
    page.locator("#state").filter(has_text="复制").wait_for()
    copied = page.locator("#state").inner_text()
    page.screenshot(path=str(shot))
    page.goto(url + "/zenith/room-link/#2ABCDE", wait_until="domcontentloaded")
    page.locator("#state").filter(has_text="/room join 2ABCDE").wait_for()
    assert page.locator("#state").inner_text() == "/room join 2ABCDE"
    return dict(
        ambiguous_disabled=True,
        normal_lowercase_to_uppercase=True,
        clipboard_ui=copied,
        scoped_fragment=True,
        network_game_session=False,
        browser=browser.version,
        screenshot_sha256=hashlib.sha256(shot.read_bytes()).hexdigest(),
    )


def main(a):
    with open_workshop([], label="room-link workshop") as url, sync_playwright() as pw:
        b = pw.chromium.launch(
            executable_path=str(a.chromium),
            headless=True,
            chromium_sandbox=True,
            args=[
                "--disable-background-networking",
                "--disable-component-update",
                "--use-angle=swiftshader",
            ],
        )
        try:
            result = interact(b, url, a.shot)
        finally:
            b.close()
    a.out.write_text(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for k in ("chromium", "shot", "out"):
        ap.add_argument("--" + k, required=True, type=Path)
    main(ap.parse_args())
