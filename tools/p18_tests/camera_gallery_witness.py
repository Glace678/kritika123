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

    eye = np.asarray(f["eye"], dtype=float)
    forward = np.asarray(f["forward"], dtype=float)
    target = np.asarray(v, dtype=float)
    fov = float(f["fov"])
    assert eye.shape == (3,) and np.all(np.isfinite(eye)), f"non-finite eye: {f['eye']}"
    assert forward.shape == (3,) and np.all(np.isfinite(forward)), f"non-finite forward: {f['forward']}"
    assert target.shape == (3,) and np.all(np.isfinite(target)), f"non-finite target: {v}"
    assert np.isfinite(fov) and 0.0 < fov < np.pi, f"invalid fov: {fov}"
    forward_norm = float(np.linalg.norm(forward))
    assert abs(forward_norm - 1.0) <= 1e-6, f"forward must be unit length, got norm={forward_norm}"
    right = np.cross([0.0, 1.0, 0.0], forward)
    right_norm = float(np.linalg.norm(right))
    assert right_norm >= 1e-12, f"degenerate vertical forward {forward.tolist()} (norm(right)={right_norm})"
    right /= right_norm
    up = np.cross(forward, right)
    q = target - eye
    z = float(np.dot(q, forward))
    sx = tan(fov * 0.5)
    if z <= 0.01:
        return [-1.0, -1.0]
    return [
        0.5 + 0.5 * float(np.dot(q, right)) / (z * sx),
        0.5 - 0.5 * float(np.dot(q, up)) / (z * sx * 540 / 960),
    ]


def labels(h):
    import numpy as np

    if h["code"] != 1:
        return 0, 0
    assert h.get("labels"), "HUD frame with code == 1 has empty labels"
    a = np.array(h["labels"], dtype=float)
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


def _assert_room_metrics(result):
    assert result["refused"] == 0, (
        f"refused frames must be 0, got {result['refused']} of {result['submitted']}"
    )
    assert result["projection_max_error"] <= 1e-5, (
        f"projection_max_error {result['projection_max_error']} exceeds 1e-5"
    )
    assert result["lens_line_below_tolerance"] == 0, (
        f"lens_line_below_tolerance={result['lens_line_below_tolerance']} "
        f"(min_pivot_to_eye_clearance_m={result['min_pivot_to_eye_clearance_m']})"
    )
    assert result["lens_travel_below_tolerance"] == 0, (
        f"lens_travel_below_tolerance={result['lens_travel_below_tolerance']} "
        f"(min_step_segment_clearance_m={result['min_step_segment_clearance_m']})"
    )
    assert result["hud_nontrivial_overlaps"] == 0, (
        f"hud_nontrivial_overlaps must be 0, got {result['hud_nontrivial_overlaps']}"
    )
    assert result["hud_out_of_bounds"] == 0, (
        f"hud_out_of_bounds must be 0, got {result['hud_out_of_bounds']}"
    )
    assert result["hud_over_15us"] == 0, (
        f"hud_over_15us must be 0, got {result['hud_over_15us']} "
        f"(hud_p95_us={result['hud_p95_us']})"
    )
    assert result["safe_pair_frames"] == result["accepted"], (
        f"safe_pair_frames {result['safe_pair_frames']} != accepted {result['accepted']}"
    )


def room(r):
    import numpy as np

    frames = [f for f in r["frames"] if f["status"] == 1]
    assert frames, f"all {len(r['frames'])} frames refused (accepted=0)"
    assert len(frames) >= 2, f"need at least 2 accepted frames for step clearance, got {len(frames)}"
    assert r["boxes"], "room has no collision boxes"
    last, lines, travel, err = None, [], [], 0.0
    over = outside = safe = 0
    for f in frames:
        lines.append(min(separation(f["pivot"], f["eye"], b) for b in r["boxes"]))
        if last is not None:
            travel.append(min(separation(last, f["eye"], b) for b in r["boxes"]))
        last = f["eye"]
        for key, pos in [("p", "world_p"), ("s", "world_s")]:
            err = max(err, float(np.max(np.abs(np.array(project(f, f[pos])) - f[key]))))
        safe += all(0.16 <= p[0] <= 0.84 and 0.18 <= p[1] <= 0.82 for p in [f["p"], f["s"]])
        a, b = labels(f["hud"])
        over += a
        outside += b
    ns = [f["hud"]["ns"] for f in frames if f["hud"]["code"] == 1]
    assert ns, f"no succeeded HUD frames (hud.code == 1) across {len(frames)} accepted frames"
    result = {
        "submitted": len(r["frames"]), "accepted": len(frames), "refused": len(r["frames"]) - len(frames),
        "whiskers_per_pose": sorted(set(len(f["whiskers"]) for f in frames)),
        "cast_calls": sum(f["casts"] for f in frames), "triangle_checks": sum(f["tests"] for f in frames),
        "shorter_than_desired": sum(f["arm"] < f["wanted"] - 0.02 for f in frames),
        "safe_pair_frames": safe, "projection_max_error": err,
        "min_pivot_to_eye_clearance_m": min(lines), "min_step_segment_clearance_m": min(travel),
        "lens_radius_m": 0.28,
        "lens_line_below_tolerance": sum(x < 0.28 - 1e-7 for x in lines),
        "lens_travel_below_tolerance": sum(x < 0.28 - 1e-7 for x in travel),
        "hud_succeeded_frames": len(ns), "hud_nontrivial_overlaps": over, "hud_out_of_bounds": outside,
        "hud_median_us": float(np.median(ns) / 1000), "hud_p95_us": float(np.percentile(ns, 95) / 1000),
        "hud_over_15us": sum(n >= 15000 for n in ns),
        "actual_digit_quads": sum(f["hud"]["quads"] for f in frames),
    }
    _assert_room_metrics(result)
    return result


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
    scene_diff = diff(initial, switched)
    caption_diff = diff(switched, labels)
    assert errors == [], f"browser page errors detected: {errors}"
    assert len(external) == 0, f"unexpected external requests: {external}"
    assert scene_diff > 0, f"scene_and_pose_changed_pixels must be > 0, got {scene_diff}"
    assert caption_diff > 0, f"caption_switch_changed_pixels must be > 0, got {caption_diff}"
    return {
        "version": version,
        "scene_and_pose_changed_pixels": scene_diff,
        "caption_switch_changed_pixels": caption_diff,
        "page_errors": errors,
        "external_requests": len(external),
    }


def expect_rejected(parse, lines, reason):
    try:
        parse("\n".join(lines))
    except ValueError:
        return reason
    raise AssertionError("Accepted an incomplete gallery: " + reason)


def check_record_stream(path):
    sys.path.insert(0, str(TOOLS))
    from common.p18_camera_gallery import parse

    lines = path.read_text(encoding="ascii").splitlines()
    rooms = parse("\n".join(lines))
    position = next(i for i, line in enumerate(lines) if line.startswith("F 0 1 "))
    hud = position + 1
    if not lines[hud].startswith("H "):
        raise AssertionError("The selected native frame did not emit its HUD")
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
    if preserved != {"i": 0, "status": -1}:
        raise AssertionError("Failed native pose was converted into a successful sample")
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


if __name__ == "__main__":
    main()
