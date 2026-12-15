"""【模块职责】在沙箱 Chromium 实际打开已授权头像，核对光学通道、独立UI和旧分支精确恢复。
【上游入口与下游输出】使用已签名的机主捕获与真实 WebGL 画面；只输出散列、计时与资源上界。
【线程模型与不变量】同机回环、单CPU亲和性，不把软件合成、较小视口或 RAF 误报为游戏GPU时延。
【安全修改指南（供人类与轻量 AI 阅读）】保留页面旧入口、零外链和默认精确复原检查。
"""

import argparse
import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from zenith_mesh_browser import animation_frames, attributes, require
from zenith_mesh_recovered_browser import authorized_workshop, scope_route


def children(process):
    ids = set()
    try:
        tasks = list((Path("/proc") / str(process) / "task").iterdir())
        for thread in tasks:
            listing = (thread / "children").read_text().split()
            ids.update(map(int, listing))
    except (FileNotFoundError, ProcessLookupError):
        return ids
    return ids


def private_resident():
    remaining, marked = {os.getpid()}, set()
    memory = 0
    while remaining:
        process = remaining.pop()
        if process in marked:
            continue
        marked.add(process)
        try:
            rows = (Path("/proc") / str(process) / "smaps_rollup").read_text().splitlines()
            private = next(int(row.split()[1]) for row in rows if row.startswith("Pss:"))
            memory += private * 1024
        except (FileNotFoundError, PermissionError, ProcessLookupError, StopIteration):
            pass
        remaining.update(children(process) - marked)
    require(memory < 1288490188, "Private concurrent browser working set exceeded 1.2 GiB")
    return memory


def pixel_digest(page):
    return page.eval_on_selector("#mesh-canvas", """async canvas => {
      await new Promise(requestAnimationFrame);
      const gl = canvas.getContext('webgl2');
      gl.finish();
      const data = new Uint8Array(canvas.width * canvas.height * 4);
      gl.readPixels(0, 0, canvas.width, canvas.height, gl.RGBA, gl.UNSIGNED_BYTE, data);
      if (gl.getError() !== gl.NO_ERROR) throw Error('full backing-buffer readback failed');
      const result = new Uint8Array(await crypto.subtle.digest('SHA-256', data));
      return Array.from(result, digit => digit.toString(16).padStart(2, '0')).join('');
    }""")


def pose(page, frame):
    tail = "/" + str(frame) + "/lbs"
    with page.expect_response(lambda res: "/zenith/pose/" in res.url and res.url.endswith(tail)) as seen:
        page.locator("#motion-frame").evaluate("""(node, frame) => {
          node.value = String(frame);
          node.dispatchEvent(new Event('change'));
        }""", frame)
    response = seen.value
    require(response.ok and response.json()["motion"]["frame"] == frame, "Pose response differs from sent frame")
    expect(page.locator("#motion-clock")).to_contain_text(str(frame + 1) + " / ")
    return pixel_digest(page)


def observe_source(page):
    with page.expect_response(lambda res: res.url.endswith("/zenith/recovered")) as seen:
        page.locator("#recover-motion").click()
    response = seen.value
    require(response.ok, "Original face route did not accept authorization")
    payload = response.json()
    expect(page.locator("#motion-clock")).to_contain_text("仅原脸")
    initial, alternate = pixel_digest(page), pose(page, 160)
    restored = pose(page, 0)
    message = f"Legacy framebuffer did not restore: {initial}, {restored}"
    require(initial != alternate and initial == restored, message)
    return {"faceOnly": payload["motion"]["faceOnly"], "original": initial, "legacyFrame160": alternate,
            "sourceSha256": payload["sourceSha256"], "frames": payload["motion"]["frames"]}


def take_mode(page, mode, scale, caption):
    profile = page.locator("#optic-profile")
    page.locator("#optic-scale").select_option(scale)
    profile.select_option(mode)
    canvas = page.locator("#mesh-canvas")
    expect(page.locator("#optic-report")).to_contain_text(caption, timeout=15_000)
    expect(canvas).to_have_attribute("data-optics-mode", mode)
    expect(page.locator("#dof")).to_be_disabled()
    return {"frameSha256": pixel_digest(page),
            "label": page.locator("#optic-report").evaluate("node => node.value"),
            "pixelAudit": attributes(page), "treePssBytes": private_resident()}


def run_page(page, base):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(base, wait_until="domcontentloaded")
    page.get_by_text("穹极网格观察室", exact=True).click()
    page.locator("summary").filter(has_text="原件动作定格").click()
    expect(page.locator("#recover-motion")).to_be_visible(timeout=20_000)
    source = observe_source(page)
    require(source["faceOnly"], "Need the authorized original face-only rig")
    canvas = page.locator("#mesh-canvas")
    page.locator("summary").filter(has_text="实际渲染链").click()
    expect(page.locator("#optic-profile")).to_be_enabled()
    values = {}
    for scale, size in (("0.50", "500×320"), ("0.67", "670×429"), ("0.77", "770×493"), ("1.00", "1000×640")):
        values[scale] = take_mode(page, "spatial", scale, size + " → 1000×640")
    cel = take_mode(page, "cel", "1.00", "1000×640 → 1000×640")
    integrated = take_mode(page, "combined", "0.67", "670×429 → 1000×640")
    opt = pose(page, 160)
    require(opt != integrated["frameSha256"], "Original face motion did not reach the new render path")
    require(pose(page, 0) == integrated["frameSha256"], "New image did not restore exact original pose")
    timings = animation_frames(page)
    page.locator("#rotation").evaluate("""node => {
      node.value = '0';
      node.dispatchEvent(new Event('input'));
    }""")
    page.locator("#optic-profile").select_option("legacy")
    expect(canvas).to_have_attribute("data-optics-mode", "legacy")
    resumed = pixel_digest(page)
    require(resumed == source["original"], "Original mode did not restore the same frame pixels")
    for row in [*values.values(), cel, integrated]:
        require(row["pixelAudit"]["pixels"] > 1000 and row["pixelAudit"]["error"] == 0, "Unusable readback")
        require(row["frameSha256"] != source["original"], "Opt-in route had no effect")
    require(not errors, "Browser errors: " + str(errors)[:250])
    runtime = {"profileHashes": values, "cel": cel, "combined": integrated, "face": source,
               "animatedFrameSha256": opt, "restoredLegacySha256": resumed, "rawRafWallNs": timings}
    return runtime


def main():
    args = argparse.ArgumentParser(description=__doc__)
    for name in ("selection", "reference", "face-capture", "chromium", "output"):
        args.add_argument("--" + name, type=Path, required=True)
    options = args.parse_args()
    os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    with authorized_workshop(options) as (base, server_pid), sync_playwright() as playwright:
        switches = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--disable-background-networking",
                    "--disable-component-update", "--renderer-process-limit=1", "--num-raster-threads=1"]
        browser = playwright.chromium.launch(executable_path=options.chromium, headless=True,
                                             chromium_sandbox=True, args=switches)
        try:
            context = browser.new_context(viewport={"width": 1260, "height": 830})
            context.route("**/*", lambda route: scope_route(route, base))
            observed = run_page(context.new_page(), base)
            observed.update(pid=os.getpid(), serverPid=server_pid, chromium=browser.version, sandbox=True)
        finally:
            browser.close()
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(observed, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(observed["pid"], observed["combined"]["label"], observed["animatedFrameSha256"][:14])


if __name__ == "__main__":
    main()
