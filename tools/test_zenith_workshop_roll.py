"""【模块职责】验证真实工坊预览滚转和复位，不把独立诊断快门冒充同一镜头。
【上游入口与下游输出】使用原创双骨骼夹具、实际回环页面和浏览器像素，输出轮廓与摘要。
【线程模型与不变量】同一帧、同一背景比较原画和滚转后的帧；原素材及账号完全不访问。
【安全修改指南（供人类与轻量 AI 阅读）】仅测试浏览器的两路预览，不能签收 GV-133 全部。
"""
import argparse
from base64 import b64decode
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

import numpy as np
from PIL import Image

from test_zenith_workshop_browser import activate_motion, own_lod_motion, page_for, workshop


def pixels(page):
    encoded = page.locator("#mesh-canvas").evaluate('(node) => node.toDataURL().split(",")[1]')
    with Image.open(BytesIO(b64decode(encoded))) as image:
        return np.array(image.convert("RGB"))


def roll(page, angle):
    page.locator("#roll").evaluate('''(element, value) => {
      element.value = value;
      element.dispatchEvent(new Event("input", {bubbles: true}));
    }''', angle)


def mask(image):
    height, width = image.shape[:2]
    assert width >= height
    margin = (width - height) // 2
    square = image[:, margin:margin + height]
    return np.any(square != square[0, 0], axis=2)


def oracle(original, rotated, restored):
    assert np.array_equal(original, restored), "zero roll did not recover the original pixels"
    expected, actual = np.rot90(mask(original)), mask(rotated)
    overlap = np.count_nonzero(expected & actual)
    union = np.count_nonzero(expected | actual)
    changed = np.count_nonzero(np.any(original != rotated, axis=2))
    assert union and overlap / union > .97 and changed > 1000, "rendered rotation did not match the silhouette"
    return {"rotated_mask_overlap": overlap / union, "changed_pixels": int(changed),
            "baseline_rgb_sha256": sha256(original.tobytes()).hexdigest(),
            "rotated_rgb_sha256": sha256(rotated.tobytes()).hexdigest()}


def lens_toggle(page):
    page.locator("summary").filter(has_text="离线镜头与染色").click()
    dof = page.locator("#dof")
    clear = pixels(page)
    dof.check()
    blurred = pixels(page)
    dof.uncheck()
    restored = pixels(page)
    changed = int(np.count_nonzero(np.any(clear != blurred, axis=2)))
    assert changed > 1000 and np.array_equal(clear, restored), "lens toggle lost the original render"
    return changed


def witness(page, base):
    from playwright.sync_api import expect

    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    activate_motion(page, base)
    page.locator("#motion-frame").press("End")
    clock = page.locator("#motion-clock")
    expect(clock).to_contain_text("2 / 2 帧")
    expect(page.locator("#roll")).to_be_visible()
    initial_pose = clock.inner_text()
    lens_changed = lens_toggle(page)
    page.locator("summary").filter(has_text="实际渲染链 · 实验").click()
    measured = {}
    for profile in ("legacy", "cel"):
        page.locator("#optic-profile").select_option(profile)
        expect(page.locator("#mesh-canvas")).to_have_attribute("data-optics-mode", profile)
        original = pixels(page)
        roll(page, 90)
        rotated = pixels(page)
        roll(page, 0)
        measured[profile] = oracle(original, rotated, pixels(page))
    assert clock.inner_text() == initial_pose and not errors, (initial_pose, errors)
    return dict(pose=initial_pose, errors=errors, profiles=measured, lens_changed_pixels=lens_changed)


def main():
    from playwright.sync_api import sync_playwright

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--chromium", type=Path, required=True, help="Existing verified Chromium executable")
    exe = cli.parse_args().chromium.resolve(strict=True)
    switches = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--disable-background-networking"]
    with workshop(own_lod_motion()) as base, sync_playwright() as suite:
        browser = suite.chromium.launch(executable_path=exe, headless=True, chromium_sandbox=True, args=switches)
        context, page = page_for(browser, base)
        try:
            record = witness(page, base)
            record["browser"] = browser.version
            print(json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False))
        finally:
            context.close()
            browser.close()


if __name__ == "__main__":
    main()
