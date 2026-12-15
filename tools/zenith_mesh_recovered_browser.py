"""【模块职责】用真实 Chromium 操作显式授权的归档动作流程，验证原件、重塑和同帧恢复。
【上游入口与下游输出】启动正式本机工坊 CLI，输入选件清单；读取渲染区域、计时和公开安全摘要。
【线程模型与不变量】沙箱启用，浏览器只能连新进程回环；关闭后不持有公开的资源导出或原件副本。
【安全修改指南（供人类与轻量 AI 阅读）】用未知帧拒绝和像素摘要复验，不能将原生 D3D9 标记为通过。
"""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from playwright.sync_api import expect, sync_playwright

from zenith_mesh_browser import animation_frames, attributes, freeze_frame, image_digest, require

ROOT = Path(__file__).resolve().parents[1]
STARTUP = re.compile(r"Open (http://127\.0\.0\.1:[1-9][0-9]{0,4}/)$")


@contextmanager
def authorized_workshop(options):
    entry = ROOT / "model_viewer_upgrade/p9_workshop.py"
    args = [sys.executable, "-B", str(entry), "--selection", str(options.selection),
            "--rig-reference", str(options.reference)]
    if options.face_capture is not None:
        args += ["--face-capture", str(options.face_capture)]
    else:
        args += ["--motion-mesh", options.mesh, "--motion-bone", options.bone, "--motion-clip", options.clip]
    server = subprocess.Popen(args, text=True, encoding="utf-8", stdout=subprocess.PIPE)
    try:
        line = server.stdout.readline().strip()
        match = STARTUP.fullmatch(line)
        require(match is not None and server.poll() is None, "No authorized local workshop receipt")
        yield match.group(1), server.pid
    finally:
        if server.poll() is None:
            server.terminate()
            server.wait(timeout=10)
        server.stdout.close()


def scope_route(route, base):
    if route.request.url.startswith(base):
        route.continue_()
    else:
        route.abort()


def verified_frame(page, archive):
    with page.expect_response(lambda response: response.url.endswith("/zenith/recovered")) as observed:
        page.locator("#recover-motion").click()
    response = observed.value
    require(response.status == 200, "Authorized original missing")
    source = response.json()
    if source["motion"]["faceOnly"]:
        expect(page.locator("#motion-clock")).to_contain_text("仅原脸")
        expect(page.locator("#motion-method")).to_be_disabled()
        bad_method = archive + "zenith/pose/" + source["motion"]["token"] + "/0/dqs"
        require(page.request.get(bad_method).status == 422, "Unverified face skinner was enabled")
    require(source["motion"]["frames"] >= 8, "Real clip too short")
    frame = source["motion"]["frames"] - 5
    expect(page.locator("#motion-clock")).to_contain_text("1 / ")
    first = freeze_frame(page, 0)
    alternate = freeze_frame(page, frame)
    require(first != alternate and freeze_frame(page, 0) == first, "True pose update not reversible")
    invalid_path = archive + "zenith/pose/" + source["motion"]["token"] + "/999"
    require(page.request.get(invalid_path).status == 422, "Out-of-bounds frame was not guarded")
    data = {"original": first, "differentFrame": alternate, "frame": frame, "fps": source["motion"]["fps"],
            "sourceSha256": source["sourceSha256"], "triangles": source["source"]["triangles"],
            "posedTriangles": source["refined"]["triangles"], "vertices": source["source"]["vertices"],
            "sourceMotionFrames": source["motion"]["frames"], "calibrations": source["calibration"],
            "faceOnly": source["motion"]["faceOnly"]}
    return data


def rigid_comparison(page):
    selector = page.locator("#motion-method")
    canvas = page.locator("#mesh-canvas")
    baseline = freeze_frame(page, 14)
    selector.select_option("dqs")
    expect(page.locator("#motion-clock")).to_contain_text("DQS")
    result = image_digest(canvas)
    require(result != baseline, "DQS did not change real rendered vertices")
    selector.select_option("lbs")
    expect(page.locator("#motion-clock")).to_contain_text("LBS")
    require(image_digest(canvas) == baseline, "LBS frame failed to restore exactly")
    freeze_frame(page, 0)
    return {"lbs": baseline, "dqs": result}


def view(browser, base):
    context = browser.new_context(viewport={"width": 1260, "height": 830})
    context.route("**/*", lambda route: scope_route(route, base))
    try:
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda ex: errors.append(str(ex)))
        page.goto(base, wait_until="domcontentloaded")
        page.get_by_text("穹极网格观察室", exact=True).click()
        page.locator("summary").filter(has_text="原件动作定格").click()
        expect(page.locator("#recover-motion")).to_be_visible(timeout=20_000)
        outcome = verified_frame(page, base)
        if not outcome["faceOnly"]:
            outcome["rigidComparison"] = rigid_comparison(page)
        page.locator("#mesh-version").select_option("refined")
        canvas = page.locator("#mesh-canvas")
        outcome["refined"] = image_digest(canvas)
        require(outcome["refined"] != outcome["original"], "Refined pose was not drawn")
        outcome["pixelAudit"] = attributes(page)
        require(outcome["pixelAudit"]["error"] == 0 and outcome["pixelAudit"]["pixels"] > 1000, "Blank frame")
        outcome["samplesNs"] = animation_frames(page)
        require(not errors, "Browser errors: " + repr(errors)[:100])
        return outcome
    finally:
        context.close()


def run(options):
    with authorized_workshop(options) as (base, pid), sync_playwright() as suite:
        arguments = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader",
                     "--disable-background-networking", "--disable-component-update"]
        browser = suite.chromium.launch(executable_path=options.chromium, headless=True,
                                        chromium_sandbox=True, args=arguments)
        try:
            report = view(browser, base)
            report.update(browser=browser.version, pid=os.getpid(), serverPid=pid, chromiumSandbox=True)
        finally:
            browser.close()
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print("Recovered real FE126", report["vertices"], "vertices; poses", report["sourceMotionFrames"],
          "frames; original/authored material not modified")


def main():
    parse = argparse.ArgumentParser(description=__doc__)
    for key in ("reference", "selection", "output"):
        parse.add_argument("--" + key, type=Path, required=True)
    for key in ("mesh", "bone", "clip"):
        parse.add_argument("--" + key)
    parse.add_argument("--chromium", required=True)
    parse.add_argument("--face-capture", type=Path)
    options = parse.parse_args()
    members = (options.mesh, options.bone, options.clip)
    if options.face_capture is not None and any(members) or options.face_capture is None and not all(members):
        parse.error("Choose either exact source archive names or an authorized face capture")
    run(options)


if __name__ == "__main__":
    main()
