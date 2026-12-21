"""【模块职责】打开真实工坊回放页并核对 FFmpeg 的目标像素、帧数、实际变化而非仅看扩展名。
【上下游】已选择的匿名 KD2、新的工程输出目录和沙箱 Chromium；只保存自有教学图与统计。
【不变量】不合成原声，不打开网络外部地址，不把教学地图标成原客户端。
【修改指南】变速、逐帧、三种镜头、红点回看须用真实按钮；导出要独立解码检查。
"""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from time import perf_counter
import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright
from common.p18_replay_reader import digest
from common.p18_replay_film import export

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def workshop(file, sha):
    script = ROOT / "model_viewer_upgrade" / "p9_workshop.py"
    env = dict(os.environ, PYTHONPATH=str(ROOT) + os.pathsep + str(script.parent))
    cmd = [sys.executable, "-u", str(script), "--port", "0", "--p18-replay", str(file), sha]
    p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for row in p.stdout:
            m = re.search(r"Open (http://127[.]0[.]0[.]1:[0-9]+)", row)
            if m:
                break
        else:
            raise ValueError("local replay workshop did not open")
        yield m.group(1)
    finally:
        p.send_signal(signal.SIGINT)
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def observe(page, origin, out):
    page.set_default_timeout(3200)
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page.goto(origin + "/zenith")
    page.locator('a[href="/zenith/replays/"]').click()
    page.locator("#seek:not([disabled])").wait_for()
    arena = page.locator("#arena")
    page.locator("#seek").press("End")
    page.locator('#arena[data-frame="159"]').wait_for()
    page.locator("#back").click()
    page.locator('#arena[data-frame="158"]').wait_for()
    page.locator("#mode").select_option("free")
    page.locator('#arena[data-mode="free"]').wait_for()
    a = arena.screenshot()
    arena.press("d")
    arena.press("e")
    b = arena.screenshot()
    assert a != b
    page.locator("#mode").select_option("pov")
    page.locator("#track").select_option("1")
    page.locator('#arena[data-mode="pov"][data-focus="1"]').wait_for()
    page.locator("#mode").select_option("auto")
    page.locator('#arena[data-mode="auto"]').wait_for()
    marker = page.locator("#marks button").last
    rewind = int(marker.get_attribute("data-rewind"))
    marker.click()
    page.locator(f'#arena[data-frame="{rewind}"]').wait_for()
    page.locator("#speed").select_option("4")
    page.locator("#play").click()
    page.wait_for_function("(x)=>Number(document.querySelector('#arena').dataset.frame)>=x+3", arg=rewind)
    page.locator("#play").click()
    moved = int(arena.get_attribute("data-frame"))
    arena.screenshot(path=str(out / "replay-workshop.png"))
    return {
        "last_tick": 159,
        "previous_tick": 158,
        "free_camera_image_changed": a != b,
        "pov_track": 1,
        "auto_confirmed": True,
        "red_marker_rewind_tick": rewind,
        "played_at_4x_to_tick": moved,
        "shown_metadata": page.locator("#metadata").inner_text(),
        "scene_png_sha256": digest(out / "replay-workshop.png"),
    }


def browser(args, path, sha):
    with workshop(path, sha) as origin, sync_playwright() as pw:
        b = pw.chromium.launch(
            executable_path=str(args.chromium),
            chromium_sandbox=True,
            headless=True,
            args=[
                "--disable-background-networking",
                "--disable-component-update",
                "--use-angle=swiftshader",
            ],
        )
        try:
            return dict(
                observe(b.new_page(viewport={"width": 850, "height": 760}), origin, args.output),
                browser=b.version,
            )
        finally:
            b.close()


def film_probe(path):
    command = [
        "ffprobe",
        "-v",
        "error",
        "-count_frames",
        "-show_entries",
        "stream=codec_name,codec_type,width,height,avg_frame_rate,nb_read_frames:format=duration",
        "-of",
        "json",
        str(path),
    ]
    meta = json.loads(subprocess.check_output(command, timeout=8))
    s = meta["streams"][0]
    assert len(meta["streams"]) == 1 and s["codec_type"] == "video" and s["codec_name"] == "h264"
    assert (s["width"], s["height"], s["avg_frame_rate"], int(s["nb_read_frames"])) == (
        3840,
        2160,
        "60/1",
        60,
    )
    return meta


def film_samples(path):
    select = "select='eq(n,0)+eq(n,30)+eq(n,59)',scale=180:102:flags=area"
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-threads",
        "2",
        "-i",
        str(path),
        "-filter_threads",
        "1",
        "-vf",
        select,
        "-fps_mode",
        "vfr",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    return subprocess.check_output(cmd, timeout=9)


def check_film(path, out):
    meta = film_probe(path)
    raw = film_samples(path)
    frames = np.frombuffer(raw, dtype="u1").reshape((3, 102, 180, 3))
    a = frames[0, 20:84].astype(int)
    b = frames[2, 20:84].astype(int)
    changed = int((np.max(np.abs(a - b), axis=2) > 10).sum())
    assert changed > 5
    Image.fromarray(frames[1]).save(out / "replay-film-sampled.png")
    return {
        "streams": meta,
        "three_decoded_frames": 3,
        "changed_center_pixels_180wide": changed,
        "silent": True,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for k in ("file", "chromium", "output"):
        p.add_argument("--" + k, required=True, type=Path)
    a = p.parse_args()
    t = perf_counter()
    sha = digest(a.file)
    video = a.output / "observed-dojo-4k.mp4"
    make = export(a.file, sha, video, 2160, 1)
    meta = check_film(video, a.output)
    data = {
        "export": make,
        "independent_decode": meta,
        "browser": browser(a, a.file.resolve(), sha),
        "total_media_browser_seconds": round(perf_counter() - t, 4),
    }
    with (a.output / "media-witness.json").open("x") as f:
        f.write(json.dumps(data, indent=2) + "\n")
    print(json.dumps(data))
