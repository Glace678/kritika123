"""【模块职责】独立检查两个自有展厅的镜头间隙/投影/字幕，并操作实际浏览器。
【上游入口与下游输出】只消费本项目原生摄影导出的浮点帧；记录量化差异与像素。
【线程模型与不变量】同一轮串行，保留缩臂、拒绝帧和时延尾部。
【安全修改指南】不读取商业玩家场景；任何结果不能代表原游戏、原技能或实体 GPU 验收。
"""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from math import sqrt, tan
from pathlib import Path
import subprocess
import sys
import time

TOOLS = Path(__file__).resolve().parents[1]
ROOT = TOOLS.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.p18_tests.test_l184_diagnostics import (
    WitnessAssertionError,
    assert_eq,
    assert_ge,
    assert_gt,
    assert_le,
    assert_true,
    emit_failure_diagnostic,
)


def separation(a, b, box):
    # 把线段按与六个平面的交点分段，各段最短距离平方是凸二次式。
    parts = [(x, y - x, lo, hi) for x, y, lo, hi in zip(a, b, box[::2], box[1::2])]
    breaks = {0.0, 1.0}
    for x, v, lo, hi in parts:
        if v:
            breaks.update(t for p in (lo, hi) if 0 < (t := (p - x) / v) < 1)
    least = float("inf")
    seq = sorted(breaks)
    for i, j in zip(seq, seq[1:]):
        active = []
        for x, v, lo, hi in parts:
            mid = x + v * (i + j) / 2
            if mid < lo:
                active.append((x - lo, v))
            if mid > hi:
                active.append((x - hi, v))
        if not active:
            return 0.0
        den = sum(v * v for _, v in active)
        t = i
        if den:
            t = min(j, max(i, -sum(x * v for x, v in active) / den))
        least = min(least, sum((x + v * t) ** 2 for x, v in active))
    return sqrt(least)


def project(f, v):
    import numpy as np

    eye = np.asarray(f["eye"])
    forward = np.asarray(f["forward"])
    right = np.cross([0.0, 1.0, 0.0], forward)
    right /= np.linalg.norm(right)
    up = np.cross(forward, right)
    q = np.asarray(v) - eye
    z = np.dot(q, forward)
    sx = tan(f["fov"] * 0.5)
    if z <= 0.01:
        return [-1.0, -1.0]
    return [
        0.5 + 0.5 * np.dot(q, right) / (z * sx),
        0.5 - 0.5 * np.dot(q, up) / (z * sx * 540 / 960),
    ]


def labels(h):
    import numpy as np

    if h["code"] != 1:
        return 0, 0
    a = np.array(h["labels"])
    half = a[:, 2:] * [12.5, 6.0]
    low = a[:, :2] - half
    high = a[:, :2] + half
    d = np.minimum(high[:, None, :], high[None, :, :]) - np.maximum(
        low[:, None, :], low[None, :, :]
    )
    n = int(np.triu((d[:, :, 0] > 1e-7) & (d[:, :, 1] > 1e-7), 1).sum())
    return n, int(
        np.any((low < -1e-7) | (high > [960.0000001, 540.0000001]), axis=1).sum()
    )


def room(r):
    import numpy as np

    frames = [f for f in r["frames"] if f["status"] == 1]
    if not frames:
        return {"submitted": len(r["frames"]), "accepted": 0, "refused": len(r["frames"]), "coverage": "no valid pose; no minima or HUD timing"}
    last = None
    lines = []
    travel = []
    err = 0.0
    over = outside = safe = 0
    for f in frames:
        lines.append(min(separation(f["pivot"], f["eye"], b) for b in r["boxes"]))
        if last is not None:
            travel.append(min(separation(last, f["eye"], b) for b in r["boxes"]))
        last = f["eye"]
        for key, pos in [("p", "world_p"), ("s", "world_s")]:
            err = max(err, float(np.max(np.abs(np.array(project(f, f[pos])) - f[key]))))
        safe += all(
            0.16 <= p[0] <= 0.84 and 0.18 <= p[1] <= 0.82 for p in [f["p"], f["s"]]
        )
        a, b = labels(f["hud"])
        over += a
        outside += b
    ns = [f["hud"]["ns"] for f in frames if f["hud"]["code"] == 1]
    min_line_clearance = min(lines)
    min_travel_clearance = min(travel) if travel else 0.28
    assert_le(err, 1e-4, check="camera_gallery.projection_max_error")
    assert_ge(
        min_line_clearance,
        0.28 - 1e-7,
        check="camera_gallery.min_pivot_to_eye_clearance_m",
    )
    if travel:
        assert_ge(
            min_travel_clearance,
            0.28 - 1e-7,
            check="camera_gallery.min_step_segment_clearance_m",
        )
    assert_eq(over, 0, check="camera_gallery.hud_nontrivial_overlaps")
    assert_eq(outside, 0, check="camera_gallery.hud_out_of_bounds")
    return {
        "submitted": len(r["frames"]),
        "accepted": len(frames),
        "refused": len(r["frames"]) - len(frames),
        "whiskers_per_pose": sorted(set(len(f["whiskers"]) for f in frames)),
        "cast_calls": sum(f["casts"] for f in frames),
        "triangle_checks": sum(f["tests"] for f in frames),
        "shorter_than_desired": sum(f["arm"] < f["wanted"] - 0.02 for f in frames),
        "safe_pair_frames": safe,
        "projection_max_error": err,
        "min_pivot_to_eye_clearance_m": min_line_clearance,
        "min_step_segment_clearance_m": min(travel),
        "lens_radius_m": 0.28,
        "lens_line_below_tolerance": sum(x < 0.28 - 1e-7 for x in lines),
        "lens_travel_below_tolerance": sum(x < 0.28 - 1e-7 for x in travel),
        "hud_succeeded_frames": len(ns),
        "hud_nontrivial_overlaps": over,
        "hud_out_of_bounds": outside,
        "hud_median_us": float(np.median(ns) / 1000),
        "hud_p95_us": float(np.percentile(ns, 95) / 1000),
        "hud_over_15us": sum(n >= 15000 for n in ns),
        "actual_digit_quads": sum(f["hud"]["quads"] for f in frames),
    }


def view(page):
    import numpy as np
    from PIL import Image

    return np.array(
        Image.open(BytesIO(page.locator("canvas").screenshot())).convert("RGB")
    )


def diff(a, b):
    import numpy as np

    return int(np.any(np.abs(a.astype(int) - b.astype(int)) > 8, axis=2).sum())


def browser(a):
    from playwright.sync_api import sync_playwright, expect

    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=str(a.chromium), args=["--disable-gpu"])
        page = b.new_page(viewport={"width": 1000, "height": 755})
        errors = []
        external = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "request",
            lambda r: external.append(r.url)
            if r.url.startswith(("http:", "https:"))
            else None,
        )
        page.goto((a.out / "gallery/index.html").resolve().as_uri())
        expect(page.locator("#status")).to_have_attribute("data-frame", "0")
        initial = view(page)
        page.locator("#room").select_option("1")
        page.locator("#frame").fill("28")
        expect(page.locator("#status")).to_have_attribute("data-frame", "28")
        switched = view(page)
        page.locator("#labels").check()
        labels = view(page)
        page.screenshot(path=str(a.out / "camera-gallery.png"))
        version = b.version
        b.close()
    scene_changed = diff(initial, switched)
    caption_changed = diff(switched, labels)
    assert_eq(
        len(errors),
        0,
        check="camera_gallery.browser_page_errors",
        case={"errors": errors},
    )
    assert_eq(
        len(external),
        0,
        check="camera_gallery.browser_external_requests",
        case={"external": external},
    )
    assert_gt(scene_changed, 0, check="camera_gallery.scene_and_pose_changed_pixels")
    assert_gt(caption_changed, 0, check="camera_gallery.caption_switch_changed_pixels")
    return {
        "version": version,
        "scene_and_pose_changed_pixels": scene_changed,
        "caption_switch_changed_pixels": caption_changed,
        "page_errors": errors,
        "external_requests": len(external),
    }


def expect_rejected(parse, lines, reason):
    try:
        parse("\n".join(lines))
    except ValueError:
        return reason
    assert_true(
        False,
        check="camera_gallery.record_stream_rejected",
        expected="ValueError",
        actual="accepted",
        case={"reason": reason},
        message="Accepted an incomplete gallery: " + reason,
    )


def check_record_stream(path):
    sys.path.insert(0, str(TOOLS))
    from common.p18_camera_gallery import parse

    lines = path.read_text(encoding="ascii").splitlines()
    rooms = parse("\n".join(lines))
    position = next(i for i, line in enumerate(lines) if line.startswith("F 0 1 "))
    hud = position + 1
    assert_true(
        lines[hud].startswith("H "),
        check="camera_gallery.native_frame_hud_present",
        expected="H ",
        actual=lines[hud][:16],
        message="The selected native frame did not emit its HUD",
    )
    wrong_number = list(lines)
    wrong_number[position] = lines[position].replace("F 0 ", "F 1 ", 1)
    repeated = lines[:hud] + [lines[hud]] + lines[hud:]
    missing = lines[:hud] + lines[hud + 1:]
    refusals = [
        expect_rejected(parse, wrong_number, "duplicate frame number"),
        expect_rejected(parse, repeated, "second HUD for one frame"),
        expect_rejected(parse, missing, "missing HUD for a successful frame"),
    ]
    failed = list(missing)
    failed[position] = "F 0 -1"
    preserved = parse("\n".join(failed))[0]["frames"][0]
    assert_eq(
        preserved,
        {"i": 0, "status": -1},
        check="camera_gallery.failed_pose_preserved",
        message="Failed native pose was converted into a successful sample",
    )
    return {
        "native_rooms": len(rooms), "native_camera_frames": sum(len(row["frames"]) for row in rooms),
        "rejected_record_edits": refusals, "failed_pose_preserved": True, "browser_run": False,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--record-stream", type=Path, help="Check an existing native text stream without a browser")
    for k in ("program", "chromium", "out"):
        p.add_argument("--" + k, type=Path)
    a = p.parse_args()
    try:
        if a.record_stream:
            print(json.dumps(check_record_stream(a.record_stream), allow_nan=False))
            return
        if not (a.program and a.chromium and a.out):
            p.error("Full gallery requires --program, --chromium and --out")
        t = time.perf_counter()
        sha = sha256(a.program.read_bytes()).hexdigest()
        cmd = [
            sys.executable,
            str(TOOLS / "kritika_ctl.py"),
            "camera-gallery",
            "--program",
            str(a.program),
            "--program-sha",
            sha,
            "--output",
            str(a.out / "gallery"),
        ]
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        if done.returncode:
            raise ValueError(done.stderr[-500:])
        rows = json.loads((a.out / "gallery/gallery.json").read_text())
        r = {
            "rooms": [room(s) for s in rows],
            "browser": browser(a),
            "program_sha256": sha,
            "capture_sha256": sha256(
                (a.out / "camera-gallery.png").read_bytes()
            ).hexdigest(),
            "seconds": time.perf_counter() - t,
        }
        print(json.dumps(r, allow_nan=False, indent=2))
    except WitnessAssertionError as exc:
        proof_path = (a.out / "proof.json") if a.out else None
        emit_failure_diagnostic(
            exc, proof_path=proof_path, check="camera_gallery_witness"
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
