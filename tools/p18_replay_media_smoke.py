"""【模块职责】打开真实工坊回放页并核对 FFmpeg 的目标像素、帧数、实际变化而非仅看扩展名。
【上下游】已选择的匿名 KD2、新的工程输出目录和沙箱 Chromium；只保存自有教学图与统计。
【不变量】不合成原声，不打开网络外部地址，不把教学地图标成原客户端。
【修改指南】变速、逐帧、三种镜头、红点回看须用真实按钮；导出要独立解码检查。
"""

import argparse
from collections import deque
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from time import perf_counter
from types import SimpleNamespace
import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright
from common.p18_replay_reader import digest
from common.p18_replay_film import encode, export, scene_commands
from p18_tests.replay_chart import chart_redraw_lifecycle

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def workshop(file, sha):
    script = ROOT / "model_viewer_upgrade" / "p9_workshop.py"
    env = dict(os.environ, PYTHONPATH=str(ROOT) + os.pathsep + str(script.parent))
    cmd = [sys.executable, "-u", str(script), "--port", "0", "--p18-replay", str(file), sha]
    p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        startup = deque(maxlen=8)
        for row in p.stdout:
            startup.append(row.rstrip())
            m = re.search(r"Open (http://127[.]0[.]0[.]1:[0-9]+)", row)
            if m:
                break
        else:
            raise ValueError("local replay workshop did not open: " + "\n".join(startup))
        yield m.group(1)
    finally:
        if p.poll() is None:
            if os.name == "nt":
                p.terminate()  # This smoke test owns only the workshop it just started.
            else:
                p.send_signal(signal.SIGINT)
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def wait_for_frame(page, minimum):
    arena = page.locator("#arena")
    end = perf_counter() + 4
    while perf_counter() < end:
        frame = arena.get_attribute("data-frame")
        if frame is not None and int(frame) >= minimum:
            return
        page.wait_for_timeout(25)
    raise AssertionError("displayed replay did not reach frame " + str(minimum))


def transient_block(page, origin):
    """An actual HTTP error may be retried with the same slider position."""
    route = origin + "/zenith/replays/block/1"
    count = 0

    def fail_once(request):
        nonlocal count
        count += 1
        if count == 1:
            request.fulfill(status=503, body="temporarily unavailable")
        else:
            request.continue_()

    page.route(route, fail_once)
    try:
        slider = page.locator("#seek")
        slider.press("End")
        page.locator("#status:not(:empty)").wait_for()
        slider.press("ArrowLeft")
        page.locator('#arena[data-frame="158"]').wait_for()
        assert count == 2 and page.locator("#status").inner_text() == ""
    finally:
        page.unroute(route, fail_once)
    return count


def obsolete_block(page, origin):
    """A late failure of the abandoned seek must not stop the new playback."""
    route = origin + "/zenith/replays/block/1"
    pending = []
    def hold(route):
        pending.append(route)
    page.route(route, hold)
    try:
        page.locator("#seek").press("End")
        for _ in range(100):
            if pending:
                break
            page.wait_for_timeout(10)
        assert len(pending) == 1
        page.locator("#seek").press("Home")
        page.locator('#arena[data-frame="0"]').wait_for()
        page.locator("#play").click()
        pending[0].fulfill(status=503, body="abandoned segment")
        wait_for_frame(page, 16)
        assert page.locator("#status").inner_text() == ""
        assert page.locator("#play").inner_text() == "暂停"
        page.locator("#play").click()
    finally:
        page.unroute(route, hold)


def recover_blocks(page, origin):
    page.goto(origin + "/zenith/replays/")
    page.locator('#arena[data-frame="0"]').wait_for()
    attempts = transient_block(page, origin)
    page.reload()
    page.locator('#arena[data-frame="0"]').wait_for()
    obsolete_block(page, origin)
    return {"retry_requests": attempts, "abandoned_failure_stopped_playback": False}


def unknown_samples_on_canvas(page):
    result = page.evaluate("""async () => {
      const file = performance.getEntriesByType('resource').find(entry => new URL(entry.name).pathname.endsWith('/plot.js'));
      if (!file) throw Error('actual replay plot module was not loaded');
      const {chart, paint, fresh} = await import(file.name);
      const canvas = document.createElement('canvas');
      canvas.width = 160; canvas.height = 64;
      const g = canvas.getContext('2d', {willReadFrequently: true});
      chart(canvas, {seconds:[5, 5, null, 5, 5, null, 3].map(v => ({dps:[v]}))}, 0);
      function changed(x, y, w, h) {
        const v = g.getImageData(x, y, w, h).data;
        let n = 0;
        for (let i = 0; i < v.length; i += 4) {
          if (v[i] !== 21 || v[i+1] !== 35 || v[i+2] !== 48) n++;
        }
        return n;
      }
      const gap = changed(53, 4, 5, 7), line = changed(10, 4, 10, 7), single = changed(152, 24, 7, 8);
      const u = -2147483648, tracks = [[u, u, u, u, 0, 50, u, u, 0, 0, u],
                                         [900000, 0, 900000, u, 0, 60, u, u, 0, 0, u]];
      function render(mode, track) {
        paint(canvas, tracks, mode, fresh(), track, 1);
        return g.getImageData(0, 24, 160, 40).data;
      }
      const free = render('free',0), pov = render('pov',0), automatic = render('auto',0);
      let actor = 0;
      for (let i = 0; i < automatic.length; i += 4) {
        if (automatic[i] === 254 && automatic[i+1] === 149 && automatic[i+2] === 117) actor++;
      }
      return {gap, line, single, missing_pov_is_free: free.every((v,i) => v === pov[i]), visible_auto_pixels: actor};
    }""")
    print("REPLAY_CANVAS", json.dumps(result, sort_keys=True), flush=True)
    assert result["gap"] == 0 and result["line"] > 0 and result["single"] > 0, result
    assert result["missing_pov_is_free"] and result["visible_auto_pixels"] > 5, result
    return result


def camera_picture(arena):
    return arena.evaluate("""node => new Promise(resolve => requestAnimationFrame(
      () => requestAnimationFrame(() => resolve(node.toDataURL()))))""")


def move_camera_pointer(page, x, y, dx, dy, button="left"):
    page.mouse.move(x, y)
    page.mouse.down(button=button)
    page.mouse.move(x + dx, y + dy)


def free_camera_pointer_lifecycle(page):
    """The actual browser's camera must stop when its active gesture is gone."""
    arena = page.locator("#arena")
    page.locator("#mode").select_option("free")
    page.locator('#arena[data-mode="free"]').wait_for()
    bounds = arena.bounding_box()
    x, y = bounds["x"] + bounds["width"] * .4, bounds["y"] + bounds["height"] * .4

    page.evaluate("""() => {
      const arena = document.getElementById("arena");
      window.replayPointer = {id: null, lost: 0};
      arena.addEventListener("pointerdown", e => {window.replayPointer.id = e.pointerId;});
      arena.addEventListener("lostpointercapture", () => ++window.replayPointer.lost);
    }""")
    before = camera_picture(arena)
    move_camera_pointer(page, x, y, 24, 10)
    moved = camera_picture(arena)
    assert moved != before, "actual primary camera drag did not move"
    arena.evaluate("node => node.releasePointerCapture(window.replayPointer.id)")
    page.mouse.move(x + 58, y + 15)
    page.wait_for_function("window.replayPointer.lost >= 1")
    lost = camera_picture(arena) == moved
    page.mouse.up()
    move_camera_pointer(page, x, y, -24, 10)
    fresh = camera_picture(arena)
    page.locator("#mode").select_option("auto")
    page.locator('#arena[data-mode="auto"]').wait_for()
    page.mouse.move(x - 58, y + 15)
    page.mouse.up()
    page.locator("#mode").select_option("free")
    page.locator('#arena[data-mode="free"]').wait_for()
    mode_cancelled = camera_picture(arena) == fresh
    before = camera_picture(arena)
    move_camera_pointer(page, x, y, 22, 10, "right")
    right_ignored = camera_picture(arena) == before
    page.mouse.up(button="right")
    # A normal fresh primary gesture after cancellation must still be accepted.
    move_camera_pointer(page, x, y, 24, -10)
    page.mouse.up()
    restarted = camera_picture(arena) != before
    actual = dict(lost_capture_stops_drag=lost, change_mode_stops_drag=mode_cancelled,
                  right_click_ignored=right_ignored, fresh_primary_drag=restarted)
    print("REPLAY_POINTER_LIFECYCLE", json.dumps(actual), flush=True)
    return actual


def observe(page, origin, out):
    page.set_default_timeout(3200)
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    recovered = recover_blocks(page, origin)
    sparse = unknown_samples_on_canvas(page)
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
    pointer = free_camera_pointer_lifecycle(page)
    assert all(pointer.values()), pointer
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
    wait_for_frame(page, rewind + 3)
    page.locator("#play").click()
    moved = int(arena.get_attribute("data-frame"))
    arena.screenshot(path=str(out / "replay-workshop.png"))
    return {
        "block_recovery": recovered,
        "sparse_canvas": sparse,
        "last_tick": 159,
        "previous_tick": 158,
        "free_camera_image_changed": a != b,
        "free_camera_pointer_lifecycle": pointer,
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
            page = b.new_page(viewport={"width": 850, "height": 760})
            result = observe(page, origin, args.output)
            return dict(result, chart_redraw_lifecycle=chart_redraw_lifecycle(page), browser=b.version)
        finally:
            b.close()


def alternating_actor_clock(folder, floor=0):
    """Independently decode every H.264 picture, not just the first/last caption time."""
    def sample(tick):
        return ((4000 * (tick % 2), floor, 0, 0, 0, 100, 0, 0, 0, 0, 0),)

    size = (320, 180)
    work = folder / ("actor-clock" if not floor else f"actor-clock-floor-{floor}")
    work.mkdir()
    recording = SimpleNamespace(source="controlled_fixture", rate=60, frames=60, frame=sample)
    scene = scene_commands(recording, 0, {"tick": 0, "track": 0}, 1, *size)
    with (work / "scene.ass").open("w", encoding="utf-8") as script:
        script.writelines(scene)
    movie = work / "clock.mp4"
    encode(movie, work, *size, 60)
    command = ["ffmpeg", "-nostdin", "-v", "error", "-threads", "2", "-i", str(movie),
               "-filter_threads", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    pixels = subprocess.check_output(command, timeout=20)
    pictures = np.frombuffer(pixels, dtype="u1").reshape(60, 180, 320, 3)
    wrong = []
    for index, picture in enumerate(pictures):
        region = picture[55:130, :, :].astype(np.int16)
        red, green, blue = region.transpose(2, 0, 1)
        _, occupied = np.where((green - red > 75) & (blue - red > 60) & (green > 145))
        assert occupied.size > 5, f"no observed actor on picture {index}"
        right = np.median(occupied) > 195
        if bool(right) != bool(index % 2):
            wrong.append(index)
    result = {"decoded": len(pictures), "wrong_actor_side_at": wrong, "movie_sha256": digest(movie)}
    print("REPLAY_DECODE_CLOCK", json.dumps(result), flush=True)
    assert not wrong, result
    return result


def film_probe(path, expected_frames=60):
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
        expected_frames,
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
        "every_picture_clock": alternating_actor_clock(a.output),
        "elevated_floor_all_pictures": alternating_actor_clock(a.output, 187000),
        "browser": browser(a, a.file.resolve(), sha),
        "total_media_browser_seconds": round(perf_counter() - t, 4),
    }
    with (a.output / "media-witness.json").open("x") as f:
        f.write(json.dumps(data, indent=2) + "\n")
    print(json.dumps(data))
