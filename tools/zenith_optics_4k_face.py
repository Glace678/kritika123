"""【模块职责】把已核验的真实脸送入 1920×1080→3840×2160 实际浏览器渲染链，读回完整画布。
【上游入口与下游输出】只用回环已授权捕获；保存整幅像素散列、采样、场景参数和控制层尺寸。
【线程模型与不变量】单CPU且沙箱启用，帧照只在进程内，既不写贴图也不称游戏/硬件实测。
【安全修改指南（供人类与轻量 AI 阅读）】不能用CSS拉伸、缩略图或部分读回取代实际3840×2160物理缓冲。
"""

import argparse
import json
import os
from pathlib import Path
import resource
import time

from playwright.sync_api import expect, sync_playwright

from zenith_mesh_browser import require
from zenith_mesh_recovered_browser import authorized_workshop, scope_route
from zenith_optics_browser import private_resident


def layout(page):
    return page.eval_on_selector("#optic-profile", """node => {
      const rect=node.getBoundingClientRect();
      const style=getComputedStyle(node);
      return [rect.width, rect.height, style.fontSize, devicePixelRatio];
    }""")


def read_full(page):
    start = time.perf_counter_ns()
    proof = page.eval_on_selector("#mesh-canvas", """async canvas => {
      await new Promise(requestAnimationFrame);
      const gl = canvas.getContext('webgl2');
      gl.finish();
      const pixels = new Uint8Array(canvas.width * canvas.height * 4);
      gl.readPixels(0, 0, canvas.width, canvas.height, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
      if (gl.getError() !== gl.NO_ERROR) throw Error('physical 4K readback failed');
      const bits = new Uint8Array(await crypto.subtle.digest('SHA-256', pixels));
      const sha256 = Array.from(bits, digit => digit.toString(16).padStart(2,'0')).join('');
      let occupied = 0;
      for (let i = 0; i < pixels.length; i += 4) {
        if (pixels[i] !== pixels[0] || pixels[i+1] !== pixels[1] || pixels[i+2] !== pixels[2]) {
          occupied++;
        }
      }
      return {width:canvas.width, height:canvas.height, bytes:pixels.length, sha256, occupied};
    }""")
    proof["finishReadHashWallNs"] = time.perf_counter_ns() - start
    proof["treePssSampleBytes"] = private_resident()
    require(proof["width"] == 3840 and proof["height"] == 2160, "Not a true full-resolution buffer")
    require(proof["bytes"] == 33177600 and proof["occupied"] > 2e5, "Incomplete actual 4K frame")
    return proof


def change_pose(page, frame):
    suffix = "/" + str(frame) + "/lbs"
    with page.expect_response(lambda r: "/zenith/pose/" in r.url and r.url.endswith(suffix)) as observed:
        page.locator("#motion-frame").evaluate("""(node,index)=>{
          node.value=String(index);
          node.dispatchEvent(new Event('change'));
        }""", frame)
    require(observed.value.ok and observed.value.json()["motion"]["frame"] == frame, "Wrong face frame")
    expect(page.locator("#motion-clock")).to_contain_text(str(frame + 1) + " / ")


def observe(page, base):
    page.goto(base, wait_until="domcontentloaded")
    page.get_by_text("穹极网格观察室", exact=True).click()
    page.locator("summary").filter(has_text="原件动作定格").click()
    expect(page.locator("#recover-motion")).to_be_visible()
    with page.expect_response(lambda result: result.url.endswith("/zenith/recovered")) as accepted:
        page.locator("#recover-motion").click()
    data = accepted.value.json()
    require(accepted.value.ok and data["motion"]["faceOnly"] and data["motion"]["frames"] == 165, "Wrong asset")
    page.locator("summary").filter(has_text="实际渲染链").click()
    expect(page.locator("#optic-profile")).to_be_enabled()
    before = layout(page)
    page.locator("#mesh-canvas").evaluate("""canvas => {canvas.width=3840;canvas.height=2160;}""")
    page.locator("#optic-scale").select_option("0.50")
    page.locator("#optic-profile").select_option("combined")
    expect(page.locator("#optic-report")).to_contain_text("1920×1080 → 3840×2160 · RGBA32F", timeout=30_000)
    first = read_full(page)
    change_pose(page, 160)
    second = read_full(page)
    require(first["sha256"] != second["sha256"], "Original pose did not change true 4K output")
    after = layout(page)
    require(before == after, "2D control geometry did not stay independent of 3D target resolution")
    return {"faces": data["source"]["triangles"], "faceSourceSha256": data["sourceSha256"],
            "initial": first, "face160": second, "cssControl": before,
            "scope": "full browser viewport pixels on software, DOM controls independent; no game MSDF or GPU"}


def main():
    options = argparse.ArgumentParser(description=__doc__)
    for name in ("selection", "reference", "face-capture", "chromium", "output"):
        options.add_argument("--" + name, type=Path, required=True)
    args = options.parse_args()
    os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    with authorized_workshop(args) as (base, server_pid), sync_playwright() as shell:
        flags = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--disable-background-networking",
               "--disable-component-update", "--renderer-process-limit=1", "--num-raster-threads=1"]
        browser = shell.chromium.launch(executable_path=args.chromium, headless=True,
                                        chromium_sandbox=True, args=flags)
        try:
            session = browser.new_context(viewport={"width": 1260, "height": 830})
            session.route("**/*", lambda route: scope_route(route, base))
            evidence = observe(session.new_page(), base)
            evidence.update(pid=os.getpid(), serverPid=server_pid, chromium=browser.version, sandbox=True)
        finally:
            browser.close()
    evidence["selfPeakRssBytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(evidence, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(evidence["pid"], evidence["initial"]["bytes"], "bytes from 8,294,400 face pixels")


if __name__ == "__main__":
    main()
