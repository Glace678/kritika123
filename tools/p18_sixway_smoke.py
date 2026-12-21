"""【模块职责】一个轻量场景验证独立三维散度、六向定长积分、真实 Vulkan 与浏览器操作。
【上下游】独立构建与空输出目录进；CPU/软件 RHI/浏览器证据分列；不启动原版客户端。
【不变量】独立参考不用烘焙实现的累计和；直接从最终面流与源密度检查投影与辐射近似。
【修改指南】同一个物理步和编译结果复用；不把独立渲染路径或压缩的截图冒称原版性能。
"""

import argparse
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from time import monotonic
import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright
from common.p18_sixway_render import render
from common.p18_sixway_bake import scene_depth

ROOT = Path(__file__).resolve().parents[1]


def trace_pixel(d, x, y):
    nz = d.shape[0]
    k = 8 / nz
    result = np.zeros((2, 3))
    trans = 1.0
    for z in range(nz):
        cell = float(d[z, y, x])
        w = trans * (-np.expm1(-k * cell))
        lines = (d[z, y, :], d[z, :, x], d[:, y, x])
        for axis, (line, i) in enumerate(zip(lines, (x, y, z))):
            strands = (line[i + 1 :].sum(), line[:i].sum())
            result[:, axis] += w * np.exp(-k * (np.asarray(strands) + 0.5 * cell))
        trans *= np.exp(-k * cell)
    return result, 1 - trans


def compare_cpu(args):
    root = args.output
    flow = np.load(root / "flow.npz", allow_pickle=False)
    d = flow["density"]
    w, v, u = [flow[k] for k in ("face_z", "face_y", "face_x")]
    div = u[:, :, 1:] - u[:, :, :-1] + v[:, 1:, :] - v[:, :-1, :] + w[1:, :, :] - w[:-1, :, :]
    boundary = max(
        np.abs(u[:, :, [0, -1]]).max(), np.abs(v[:, [0, -1], :]).max(), np.abs(w[[0, -1], :, :]).max()
    )
    assert float(boundary) == 0 and np.max(abs(div)) < 1e-5
    h, sw = d.shape[1:]
    inputs = np.load(root / "six-way.npz", allow_pickle=False)
    a, b = inputs["positive"], inputs["negative"]
    samples = []
    errors = []
    for x, y in (
        (sw // 4, h // 3),
        (sw // 2, h // 2),
        (sw // 3, h // 2),
        (3 * sw // 5, 2 * h // 3),
        (5 * sw // 8, h // 4),
    ):
        rgb, opacity = trace_pixel(d, x, y)
        errors.extend(
            (float(np.abs(rgb - np.stack((a[y, x, :3], b[y, x, :3]))).max()), abs(opacity - a[y, x, 3]))
        )
        samples.append([x, y])
    asym = float(np.abs(a[..., :3] - b[..., :3]).max())
    assert max(errors) < 1e-10 and asym > 0.02
    return {
        "independent_div_linf": float(np.max(abs(div))),
        "wall_face_flux_peak": float(boundary),
        "six_card_reference_peak": max(errors),
        "tested_card_pixels": samples,
        "direction_asymmetry": asym,
    }


def compare_gpu(args):
    root = args.output
    cards = np.load(root / "six-way.npz", allow_pickle=False)
    mat = cards["material"]
    a, b = cards["positive"][..., :3], cards["negative"][..., :3]
    low = np.load(root / "lit.npy", allow_pickle=False)
    full = np.load(root / "linear.npy", allow_pickle=False)
    h, w = low.shape[:2]
    depth = scene_depth(h * 2, w * 2)
    z = depth.reshape(h, 2, w, 2).min(axis=(1, 3))
    light = np.array(args.light)
    light /= np.linalg.norm(light)
    vec = np.where(light >= 0, a, b)
    energy = np.sum(vec * (light**2), axis=2)
    t = np.clip((z - mat[..., 1]) / 0.20, 0, 1)
    fade = t * t * (3 - 2 * t)
    rgb = energy[..., None] * [0.68, 0.78, 0.92] + (mat[..., 2] * mat[..., 0])[..., None] * [
        0.30,
        0.075,
        0.018,
    ]
    rgb += 0.045 * mat[..., 0, None]
    expected = np.concatenate((rgb, mat[..., :1]), axis=2) * fade[..., None]
    delta = float(np.abs(expected - low).max())
    edge = float(np.abs(full[depth == 0.11]).max())
    assert delta < 3e-6 and edge < 1e-6 and float(full[..., 3].max()) > 0.35
    assert np.any((fade > 0) & (fade < 1) & (mat[..., 0] > 0.05))
    return {
        "float_gpu_max_delta": delta,
        "near_occluder_peak_rgba": edge,
        "covered_full_pixels": int(np.count_nonzero(depth == 0.11)),
        "soft_transition_samples": int(np.count_nonzero((fade > 0) & (fade < 1) & (mat[..., 0] > 0.05))),
    }


@contextmanager
def app(args, sha):
    script = ROOT / "model_viewer_upgrade" / "p9_workshop.py"
    p = subprocess.Popen(
        [
            sys.executable,
            "-u",
            str(script),
            "--port",
            "0",
            "--p18-sixway-atlas",
            str(args.output / "workshop.sw6"),
            sha,
        ],
        env=dict(os.environ, PYTHONPATH=str(ROOT) + os.pathsep + str(script.parent)),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        for line in p.stdout:
            url = re.search(r"Open (http://127[.]0[.]0[.]1:[0-9]+)", line)
            if url:
                break
        else:
            raise ValueError("workshop did not start")
        yield url.group(1)
    finally:
        p.send_signal(signal.SIGINT)
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def browser(args, sha):
    with app(args, sha) as origin, sync_playwright() as pw:
        b = pw.chromium.launch(
            executable_path=str(args.chromium),
            chromium_sandbox=True,
            headless=True,
            args=["--disable-background-networking", "--disable-component-update", "--use-angle=swiftshader"],
        )
        try:
            page = b.new_page(viewport={"width": 790, "height": 780})
            page.set_default_timeout(3200)
            page.route(
                "**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort()
            )
            page.goto(origin + "/zenith")
            page.locator('a[href="/zenith/volumetric/"]').click()
            page.locator("#controls:not([disabled])").wait_for()
            first, second = [canvas_for(page, key) for key in ("front", "back")]
            d = np.abs(first.astype(int) - second.astype(int))
            changed = int(np.count_nonzero(d.max(axis=-1) > 5))
            assert changed > 10
            page.locator("#wall").uncheck()
            page.locator('#frame[data-mode="180:0:0"]').wait_for()
            shot = page.locator("#frame").screenshot(path=str(args.preview_png))
            return {
                "browser": b.version,
                "real_workshop_link": True,
                "front_back_pixels_diff_over_5": changed,
                "wall_switch_observed": True,
                "canvas_png_sha256": hashlib.sha256(shot).hexdigest(),
            }
        finally:
            b.close()


def canvas_for(page, key):
    page.locator("#" + key).click()
    data = page.locator("#frame").screenshot()
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))


def main():
    ap = argparse.ArgumentParser()
    for key in (
        "runner",
        "vertex",
        "shade",
        "resolve",
        "icd",
        "output",
        "evidence",
        "chromium",
        "preview-png",
    ):
        ap.add_argument("--" + key, type=Path, required=True)
    args = ap.parse_args()
    args.grid = "high"
    args.shading = "half"
    args.steps = 1
    args.light = [0.75, 0.35, -0.56]
    start = monotonic()
    metrics = render(args)
    cpu = compare_cpu(args)
    gpu = compare_gpu(args)
    web = browser(args, metrics["workshop_atlas_sha256"])
    step = metrics["flow"][0]
    assert step["before_linf"] > 1e-3 and step["after_linf"] < 1e-5 and step["vorticity_peak"] > 0
    assert step["density_output_range"][0] >= step["density_input_range"][0]
    assert step["density_output_range"][1] <= step["density_input_range"][1]
    result = {**metrics, **cpu, **gpu, **web, "smoke_seconds": round(monotonic() - start, 3)}
    with args.evidence.open("x", encoding="utf8") as out:
        out.write(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
