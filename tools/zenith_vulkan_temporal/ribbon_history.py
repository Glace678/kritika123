"""【模块职责】用原生刀光扫掠和真实纹理测量连续历史拖影。
【上游入口与下游输出】启动器传入冻结源码及现编工具，输出无损测量区和摘要。
【线程模型与不变量】每个工况独占进程，只使用上次真实读回，不跨工况共享历史。
【安全修改指南】只验证首方软件场景，不以静止输入或清零历史冒充原版实机。
"""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
from zipfile import ZIP_LZMA, ZipFile

import numpy as np

WIDTH = 80
HEIGHT = 52
MAX_DIMENSION = 4096
STARTS = (6, 10, 14, 18, 22, 26, 30)
PLANES = ("currentColor", "oldColor", "velocity", "currentDepth", "oldDepth")
V3 = ctypes.c_double * 3
PSNR_CEILING_DB = 120.0
EXPOSED_PSNR_MIN_DB = 45.0
EXPOSED_SSIM_MIN = 0.99
LOCAL_WORST_LIMIT = 0.005
CLAMPING_EPS = 1e-4
YCOCG_MATRIX = np.asarray([[0.25, 0.5, 0.25], [0.5, 0.0, -0.5], [-0.25, 0.5, -0.25]], dtype=np.float64)


def require_finite(array, label):
    values = np.asarray(array, dtype=np.float64)
    if not np.all(np.isfinite(values)):
        raise ValueError(f"non-finite {label}")
    return values


def _finite_bound(current, candidate, label, take_max):
    a, b = float(current), float(candidate)
    if not (np.isfinite(a) and np.isfinite(b)):
        raise ValueError(f"non-finite {label}")
    if take_max:
        return a if a >= b else b
    return a if a <= b else b


def safe_local_ratio(delta_max, contrast, mask, label):
    if not np.any(mask):
        return 0.0
    numer = require_finite(delta_max[mask], f"{label} residual")
    denom = require_finite(contrast[mask], f"{label} contrast")
    if np.any(denom <= 0.0):
        raise ValueError(f"non-positive contrast denominator in {label}")
    return float(np.max(require_finite(numer / denom, f"{label} local ratio")))


def to_ycocg(rgb):
    return require_finite(rgb, "rgb") @ YCOCG_MATRIX.T


def _metric_inputs(actual, target, data_range, tag):
    span = float(data_range)
    if not np.isfinite(span) or span <= 0.0:
        raise ValueError(f"invalid {tag} data_range")
    lhs, rhs = require_finite(actual, f"{tag} actual"), require_finite(target, f"{tag} target")
    if lhs.shape != rhs.shape or lhs.size == 0:
        raise ValueError(f"invalid {tag} input shape")
    return lhs, rhs, span


def compute_psnr(actual, target, data_range=1.0):
    lhs, rhs, span = _metric_inputs(actual, target, data_range, "PSNR")
    mse = float(np.mean((lhs - rhs) ** 2))
    return PSNR_CEILING_DB if mse <= 0.0 else min(PSNR_CEILING_DB, float(10.0 * np.log10((span * span) / mse)))


def _ssim_terms(lhs, rhs, c1, c2, axes):
    mu_x, mu_y = np.mean(lhs, axis=axes, keepdims=True), np.mean(rhs, axis=axes, keepdims=True)
    dx, dy = lhs - mu_x, rhs - mu_y
    return float(np.mean(((2.0 * mu_x * mu_y + c1) * (2.0 * np.mean(dx * dy, axis=axes, keepdims=True) + c2))
                         / ((mu_x * mu_x + mu_y * mu_y + c1)
                            * (np.mean(dx * dx, axis=axes, keepdims=True) + np.mean(dy * dy, axis=axes, keepdims=True) + c2))))


def compute_ssim(actual, target, data_range=1.0, window_size=7):
    lhs, rhs, span = _metric_inputs(actual, target, data_range, "SSIM")
    c1, c2 = (0.01 * span) ** 2, (0.03 * span) ** 2
    if lhs.ndim == 3:
        win = min(int(window_size), lhs.shape[0], lhs.shape[1])
        win = win if win % 2 == 1 else max(1, win - 1)
        wx = np.lib.stride_tricks.sliding_window_view(lhs, (win, win), axis=(0, 1))
        wy = np.lib.stride_tricks.sliding_window_view(rhs, (win, win), axis=(0, 1))
        score = _ssim_terms(wx, wy, c1, c2, (-2, -1))
    else:
        score = _ssim_terms(lhs, rhs, c1, c2, (0,))
    return float(require_finite(score, "SSIM score"))


def interior_mask(region):
    padded = np.pad(np.asarray(region, dtype=np.bool_), 1, mode="edge")
    return np.all(np.lib.stride_tricks.sliding_window_view(padded, (3, 3)), axis=(-2, -1))


def compute_clamping_violation_rate(output_rgb, current_rgb, motion=None, fast_at=8.0,
                                    mask=None, eps=CLAMPING_EPS):
    out_y, cur_y = to_ycocg(output_rgb), to_ycocg(current_rgb)
    if out_y.shape != cur_y.shape or cur_y.ndim != 3 or cur_y.shape[2] != 3:
        raise ValueError("clamping check requires matching (H, W, 3) RGB arrays")
    padded = np.pad(cur_y, ((1, 1), (1, 1), (0, 0)), mode="edge")
    centered = np.lib.stride_tricks.sliding_window_view(padded, (3, 3), axis=(0, 1)) - cur_y[:, :, :, None, None]
    mean_d = np.mean(centered, axis=(-2, -1))
    sigma = np.sqrt(np.maximum(0.0, np.mean(centered * centered, axis=(-2, -1)) - mean_d * mean_d))
    mu = cur_y + mean_d
    speed = (np.zeros(cur_y.shape[:2], dtype=np.float64) if motion is None else
             np.clip(np.linalg.norm(require_finite(motion, "motion"), axis=-1) / float(fast_at), 0.0, 1.0))
    gamma = (1.25 - 0.5 * speed)[..., None]
    low, high = np.minimum(cur_y, mu - gamma * sigma) - float(eps), np.maximum(cur_y, mu + gamma * sigma) + float(eps)
    violated = np.any((out_y < low) | (out_y > high), axis=-1)
    if mask is None:
        return float(np.mean(violated))
    sel = np.asarray(mask, dtype=np.bool_)
    return float(np.mean(violated[sel])) if np.any(sel) else 0.0


def validate_dimensions(width, height):
    if isinstance(width, bool) or isinstance(height, bool):
        raise ValueError("Dimensions must be integers")
    if not isinstance(width, int) or not isinstance(height, int):
        raise ValueError("Dimensions must be integers")
    if width < 1 or height < 1 or width > MAX_DIMENSION or height > MAX_DIMENSION:
        raise ValueError(f"Dimensions out of range [1, {MAX_DIMENSION}]: {width}x{height}")
    return width, height


def wrap_ring_index(index, capacity):
    if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity <= 0:
        raise ValueError(f"Ring buffer capacity must be positive: {capacity}")
    if isinstance(index, bool) or not isinstance(index, int):
        raise ValueError("Ring buffer index must be an integer")
    return ((index % capacity) + capacity) % capacity


class Sample(ctypes.Structure):
    _fields_ = [("center", V3), ("tangent", V3), ("normal", V3), ("left", V3),
                ("right", V3), ("time", ctypes.c_double), ("distance", ctypes.c_double)]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def samples(library, case):
    lib = ctypes.CDLL(str(library))
    call = lib.kpu_ribbon_keys
    call.argtypes = [ctypes.POINTER(ctypes.c_double), ctypes.c_uint32,
                     ctypes.POINTER(ctypes.c_double), ctypes.c_uint32, ctypes.c_uint32,
                     ctypes.c_double, ctypes.POINTER(Sample), ctypes.c_uint32]
    call.restype = ctypes.c_int
    i = np.linspace(0, 1, 9)
    vertices = np.column_stack((1.55 * i - .78, .22 * np.sin(i * 5.5 + case * .52),
                               .28 + .07 * np.sin(i * 4.3 - case * .6)))
    raw = (ctypes.c_double * 27)(*vertices.ravel())
    up = V3(.06 * case, .96, .3 + .04 * case)
    result = (Sample * 33)()
    if not call(raw, 9, up, 240, 60, .064 + .007 * case, result, len(result)):
        raise ValueError("native ribbon failed")
    points = np.asarray([[tuple(row.left), tuple(row.right)] for row in result], dtype=np.float64)
    return vertices, points


def camera(points, width=WIDTH, height=HEIGHT):
    validate_dimensions(width, height)
    coords = np.asarray(points)
    z = 1.15 + coords[..., 2]
    scale_x = 57 * width / WIDTH
    scale_y = 49 * height / HEIGHT
    return np.stack((width * .5 + scale_x * coords[..., 0] / z,
                     height * .5 + scale_y * coords[..., 1] / z,
                     .42 + .25 * coords[..., 2]), axis=-1)


def background(case, width=WIDTH, height=HEIGHT):
    validate_dimensions(width, height)
    y, x = np.indices((height, width))
    extra = (.024 * np.sin(x * .42 + case)) * np.cos(y * .29)
    image = np.stack((.075 + x * .001 + extra, .125 + y * .001 - extra,
                      .18 + (x + y) * .0004 + extra), axis=2).astype("f4")
    depth = np.full((height, width), .82, dtype="f4")
    wall = (x > width * .69) & (x < width * .76) & (y < height * .63)
    image[wall] *= .63
    depth[wall] = .40
    return image, depth


def triangle(image, depth, motion, matte, dest, prev, emissive):
    ys, xs = np.indices(depth.shape)
    samples = np.stack((xs + .5, ys + .5), axis=-1)
    first = dest[1, :2] - dest[0, :2]
    second = dest[2, :2] - dest[0, :2]
    mat = np.stack((first, second), axis=-1)
    if abs(np.linalg.det(mat)) < 1e-10:
        return
    uv = (samples - dest[0, :2]) @ np.linalg.inv(mat).T
    weight = np.stack((1 - uv.sum(axis=-1), uv[..., 0], uv[..., 1]), axis=-1)
    local_depth = weight @ dest[:, 2]
    selected = np.all(weight >= -1e-9, axis=-1) & (local_depth < depth)
    depth[selected] = local_depth[selected]
    image[selected] = emissive
    motion[selected, :2] = (samples - weight @ prev[:, :2])[selected]
    matte[selected] = True


def raster(points, end, old, case, width=WIDTH, height=HEIGHT):
    validate_dimensions(width, height)
    pixels = camera(points, width=width, height=height)
    shift = end - old
    if end - 4 < 0:
        raise ValueError(f"end out of lower bound: {end}")
    if end + 1 >= len(pixels):
        raise ValueError(f"end out of upper bound: {end} for length {len(pixels)}")
    if shift < 0:
        raise ValueError(f"negative shift: {shift} (end={end}, old={old})")
    if end - 4 - shift < 0:
        raise ValueError(f"negative history index: end={end}, shift={shift}")
    image, depth = background(case, width=width, height=height)
    motion = np.zeros((height, width, 4), dtype="f4")
    motion[:, :, 3] = 1
    matte = np.zeros(depth.shape, dtype=np.bool_)
    colors = ([9, .54, .12], [.17, 7.8, 1.44], [.4, .96, 11.2])
    for index in range(end - 4, end):
        current = pixels[[index, index + 1]].reshape(4, 3)
        previous = pixels[[index - shift, index + 1 - shift]].reshape(4, 3)
        brightness = .75 + .25 * (index - end + 4) / 3
        for entries in ([0, 1, 2], [2, 1, 3]):
            triangle(image, depth, motion, matte, current[entries], previous[entries],
                     np.asarray(colors[case]) * brightness)
    if shift == 0:
        motion[:, :, :2] = 0
    return image, depth, motion, matte


def needs_cold_start(tick, previous_shape, current_shape):
    return tick == 0 or previous_shape != current_shape


def validated_history(frame, label):
    if not np.isfinite(frame).all():
        raise ValueError(f"non-finite output ({label})")
    return frame[:, :, :3].copy()


def vulkan(base, work, api, scene, mode, cut=False, width=WIDTH, height=HEIGHT):
    validate_dimensions(width, height)
    if scene[1].ndim < 2:
        raise ValueError(f"invalid scene shape: {scene[1].shape}")
    actual_h, actual_w = scene[1].shape[:2]
    validate_dimensions(actual_w, actual_h)
    if (actual_w, actual_h) != (width, height):
        raise ValueError(f"scene dimensions {actual_w}x{actual_h} do not match requested {width}x{height}")
    cut = bool(cut) or mode == "current-only"
    distance = 1 if mode in ("no-depth", "neither") else .03
    module = "unclipped" if mode in ("no-ray", "neither") else "current"
    params = struct.pack("<5fI8x", width, height, 8, distance, .9, int(cut))
    textures = api.inputs(scene)
    source = work / "planes"
    target = work / "raster"
    source.write_bytes(b"".join(textures[key].tobytes() for key in PLANES) + params)
    completed = subprocess.run([base / "draw", str(width), str(height), base / "quad.spv",
                                base / (module + ".spv"), source, target], check=True,
                               capture_output=True, text=True, timeout=20)
    image = np.frombuffer(target.read_bytes(), dtype="<f4").reshape(height, width, 4)
    if not np.isfinite(image).all():
        raise ValueError("non-finite output")
    return image, completed.stderr.strip()


def _measure_mode_tick(output, frame, ref_rgb, exposed, vacated, previous_contrast, scale, roi_inner, name):
    out_rgb, cur_rgb = require_finite(output[:, :, :3], f"{name} output"), frame[:, :, :3]
    delta = np.abs(out_rgb - ref_rgb)
    ref_span, full_span = max(1.0, float(np.max(np.abs(ref_rgb)))), max(1.0, float(np.max(np.abs(cur_rgb))))
    has_exp = bool(np.any(exposed))
    return {"maxRecentlyVacated": float(np.max(delta[exposed]) / scale) if has_exp else 0.0,
            "maxJustVacated": float(np.max(delta[vacated]) / scale) if np.any(vacated) else 0.0,
            "localRatio": safe_local_ratio(delta.max(axis=2), previous_contrast, exposed, name),
            "exposedPsnr": compute_psnr(out_rgb[exposed], ref_rgb[exposed], ref_span) if has_exp else PSNR_CEILING_DB,
            "exposedSsim": compute_ssim(out_rgb[exposed], ref_rgb[exposed], ref_span) if has_exp else 1.0,
            "fullPsnr": compute_psnr(out_rgb, cur_rgb, full_span),
            "fullSsim": compute_ssim(out_rgb, cur_rgb, full_span),
            "clampingViolationRate": compute_clamping_violation_rate(out_rgb, cur_rgb, frame[:, :, 4:6]),
            "roiClampingViolationRate": compute_clamping_violation_rate(out_rgb, cur_rgb, frame[:, :, 4:6], mask=roi_inner)}


def measure(outputs, frames, ref, duration, width=WIDTH, height=HEIGHT):
    validate_dimensions(width, height)
    frames_f, ref_rgb = require_finite(frames, "frames"), require_finite(ref[:, :, :3], "ref")
    scale = float(np.max(np.abs(frames_f[:, :, :, :3] - ref_rgb)))
    if not np.isfinite(scale) or scale <= 0.0:
        raise ValueError("invalid contrast scale")
    last = np.zeros(frames_f.shape[1:3], dtype=np.bool_)
    recently, previous_contrast = last.copy(), np.zeros(frames_f.shape[1:3], dtype=np.float64)
    roi_inner = interior_mask(np.any(frames_f[..., 7] != 0, axis=0))
    specs = (("local_worst", "localRatio", 0.0, True), ("worst", "maxRecentlyVacated", 0.0, True),
             ("exposed_psnr", "exposedPsnr", PSNR_CEILING_DB, False), ("exposed_ssim", "exposedSsim", 1.0, False),
             ("full_frame_psnr", "fullPsnr", PSNR_CEILING_DB, False), ("full_frame_ssim", "fullSsim", 1.0, False),
             ("clamping_violation_rate", "clampingViolationRate", 0.0, True),
             ("roi_clamping_violation_rate", "roiClampingViolationRate", 0.0, True))
    agg = {k: {n: init for n in outputs} for k, _, init, _ in specs}
    per_frame = []
    for tick, frame in enumerate(frames_f):
        mask = frame[:, :, 7] != 0
        vacated, exposed = last & ~mask, recently & ~mask
        row = {"v": int(vacated.sum()), "old": int(exposed.sum())}
        for name, series in outputs.items():
            m = _measure_mode_tick(series[tick], frame, ref_rgb, exposed, vacated,
                                   previous_contrast, scale, roi_inner, name)
            row[name] = m
            for out_key, src_key, _, is_max in specs:
                agg[out_key][name] = _finite_bound(agg[out_key][name], m[src_key], f"{name} {out_key}", is_max)
        per_frame.append(row)
        previous_contrast[mask] = np.maximum(previous_contrast[mask], np.abs(frame[:, :, :3] - ref_rgb).max(axis=2)[mask])
        recently, last = recently | mask, mask
    min_vacated = 12 if (width, height) == (WIDTH, HEIGHT) else max(1, (12 * width * height) // (WIDTH * HEIGHT))
    if max(row["v"] for row in per_frame) < min_vacated:
        raise ValueError("no nontrivial vacated surfaces")
    pixels = np.linalg.norm(frames_f[:, :, :, 4:6], axis=-1)
    if float(pixels.max()) < 8 or duration <= 0:
        raise ValueError("no rapid sweep")
    return {"basis": scale, "frames": per_frame, "peakForegroundMotion": float(pixels.max()),
            "seconds": duration, **agg}


def whip_pan_scene(width=WIDTH, height=HEIGHT):
    y, x = np.indices((height, width))
    bg = np.stack((0.12 + 0.03 * np.sin(x * 0.6), 0.16 + 0.03 * np.cos(y * 0.5),
                   0.24 + 0.02 * np.sin((x + y) * 0.4)), axis=2).astype("f4")
    prior, current = bg.copy(), bg.copy()
    band = (y >= height // 4) & (y < (3 * height) // 4)
    old_m, new_m = band & (x >= 10) & (x < 22), band & (x >= 38) & (x < 50)
    prior[old_m], current[new_m] = [4.5, 0.45, 0.18], [4.5, 0.45, 0.18]
    motion = np.zeros((height, width, 4), dtype="f4")
    motion[:, :, 0], motion[:, :, 3] = 28.0, 1.0
    depth, old_d = np.full((height, width), 0.80, dtype="f4"), np.full((height, width), 0.80, dtype="f4")
    depth[new_m], old_d[old_m] = 0.28, 0.28
    return prior, current, motion, depth, old_d, old_m & ~new_m


def foreground_jump_scene(width=WIDTH, height=HEIGHT):
    y, x = np.indices((height, width))
    bg = np.stack((0.10 + 0.02 * np.cos(x * 0.5), 0.14 + 0.02 * np.sin(y * 0.6),
                   0.20 + 0.02 * np.cos((x - y) * 0.3)), axis=2).astype("f4")
    prior, current = bg.copy(), bg.copy()
    block = (y >= 12) & (y < 36) & (x >= 20) & (x < 44)
    prior[block], current[block] = [0.22, 0.25, 0.30], [0.18, 6.4, 8.8]
    motion = np.zeros((height, width, 4), dtype="f4")
    motion[block, 0], motion[:, :, 3] = 12.0, 1.0
    depth, old_d = np.full((height, width), 0.78, dtype="f4"), np.full((height, width), 0.78, dtype="f4")
    depth[block], old_d[block] = 0.22, 0.62
    return prior, current, motion, depth, old_d, block


def inject_artificial_ghosting(current_rgb, history_rgb, exposed_mask, mode):
    cur, hist = require_finite(current_rgb, "current_rgb").copy(), require_finite(history_rgb, "history_rgb")
    weights = {"wrong_blend_weight": 0.65, "no_depth_rejection": 0.80, "unclamped_history": 0.90}
    if mode in weights:
        sel, alpha = np.asarray(exposed_mask, dtype=np.bool_), weights[mode]
        cur[sel] = (1.0 - alpha) * cur[sel] + alpha * hist[sel]
        return cur
    if mode == "low_pass_blur":
        padded = np.pad(cur, ((2, 2), (2, 2), (0, 0)), mode="edge")
        return np.mean(np.lib.stride_tricks.sliding_window_view(padded, (5, 5), axis=(0, 1)), axis=(-2, -1))
    raise ValueError(f"unknown ghosting mode: {mode}")


def evaluate_audit_gates(local_worst, exposed_psnr, exposed_ssim, clamping_violation_rate):
    checks = ((local_worst >= LOCAL_WORST_LIMIT, f"local_worst={local_worst:.6f}>={LOCAL_WORST_LIMIT}"),
              (exposed_psnr < EXPOSED_PSNR_MIN_DB, f"exposed_psnr={exposed_psnr:.2f}<{EXPOSED_PSNR_MIN_DB}"),
              (exposed_ssim < EXPOSED_SSIM_MIN, f"exposed_ssim={exposed_ssim:.6f}<{EXPOSED_SSIM_MIN}"),
              (clamping_violation_rate > 0.0, f"clamping_violation_rate={clamping_violation_rate:.6f}>0"))
    failures = [msg for failed, msg in checks if failed]
    return not failures, failures


def audit_synthetic_controls():
    modes, detected, details = ("wrong_blend_weight", "no_depth_rejection", "unclamped_history", "low_pass_blur"), 0, {}
    for label, scene in (("whip_pan", whip_pan_scene()), ("foreground_jump", foreground_jump_scene())):
        prior, current, motion, _, _, exposed = scene
        contrast, span = np.maximum(np.abs(prior - current).max(axis=2), 1e-3), max(1.0, float(np.max(np.abs(current))))
        clean_ok, _ = evaluate_audit_gates(0.0, compute_psnr(current[exposed], current[exposed], span),
                                           compute_ssim(current[exposed], current[exposed], span),
                                           compute_clamping_violation_rate(current, current, motion[:, :, :2]))
        if not clean_ok:
            raise ValueError(f"clean synthetic control failed: {label}")
        for mode in modes:
            corrupted = inject_artificial_ghosting(current, prior, exposed, mode)
            passed, reasons = evaluate_audit_gates(
                safe_local_ratio(np.abs(corrupted - current).max(axis=2), contrast, exposed, f"{label}:{mode}"),
                compute_psnr(corrupted[exposed], current[exposed], span),
                compute_ssim(corrupted[exposed], current[exposed], span),
                compute_clamping_violation_rate(corrupted, current, motion[:, :, :2]))
            details[f"{label}:{mode}"], detected = {"detected": not passed, "reasons": reasons}, detected + int(not passed)
    total = len(modes) * 2
    if detected != total:
        raise ValueError(f"artificial ghosting detection rate {detected}/{total} < 100%")
    return {"total": total, "detected": detected, "detection_rate": detected / total, "cases": details}


def capture(client, base, sub, report, points, case, width=WIDTH, height=HEIGHT):
    validate_dimensions(width, height)
    sys.path.insert(0, str(client))
    from zenith.optics import contracts, egl32, temporal_reference as api

    for imported in (contracts, egl32, api):
        if not Path(imported.__file__).resolve().is_relative_to(client):
            raise ValueError("not frozen tree")
    modes = ("current", "current-only", "no-depth", "no-ray", "neither")
    frames = []
    outputs = {mode: [] for mode in (*modes, "gles")}
    backdrop, backz = background(case, width=width, height=height)
    histories = {}
    oldz = None
    old = STARTS[0]
    prev_shape = None
    with tempfile.TemporaryDirectory(dir=sub) as path, egl32.Context() as ctx:
        work = Path(path)
        report["gles_device"] = ctx.renderer
        for tick, index in enumerate(STARTS):
            present, depth, motion, mask = raster(points, index, old, case, width=width, height=height)
            cold_start = needs_cold_start(tick, prev_shape, present.shape[:2])
            if cold_start:
                histories = {key: np.zeros_like(present) for key in outputs}
                oldz = np.zeros_like(depth)
            frame = np.concatenate((present, depth[..., None], motion[:, :, :3], mask[..., None]), axis=2)
            frames.append(frame)
            for mode in modes:
                scene = histories[mode], present, motion, depth, oldz, None
                out, device = vulkan(base, work, api, scene, mode, cut=cold_start, width=width, height=height)
                outputs[mode].append(out)
                histories[mode] = validated_history(out, mode)
                report["vulkan_device"] = device
            gles_motion = motion.copy() if cold_start else motion
            if cold_start:
                gles_motion[:, :, 3] = 0.0
            scene = histories["gles"], present, gles_motion, depth, oldz, None
            output, _ = ctx.draw(contracts.VERTEX_ES, api.shader(),
                                 api.inputs(scene), width, height, 1, 3)
            actual = output[:, :, 0, :]
            outputs["gles"].append(actual)
            histories["gles"] = validated_history(actual, "gles")
            oldz = depth
            old = index
            prev_shape = present.shape[:2]
    screens = {name: np.stack(value) for name, value in outputs.items()}
    background_frame = np.concatenate((backdrop, backz[..., None]), axis=2)
    return np.stack(frames), screens, background_frame


def run(client, base, destination, case, width=WIDTH, height=HEIGHT):
    validate_dimensions(width, height)
    report = {"pid": os.getpid(), "case": case, "client": str(client),
              "width": width, "height": height, "start_ns": time.monotonic_ns()}
    sub = destination / ("fixed-case-" + str(case))
    sub.mkdir()
    keyframes, points = samples(base / "motion.so", case)
    inputs, outputs, ref = capture(client, base, sub, report, points, case, width=width, height=height)
    identity = np.max(np.abs(outputs["current-only"][:, :, :, :3] - inputs[:, :, :, :3]))
    if identity != 0 or np.any(outputs["current-only"][:, :, :, 3] != 0):
        raise ValueError("current-only incorrect")
    report.update(measure(outputs, inputs, ref, (STARTS[-1] - STARTS[0]) / 240, width=width, height=height))
    report["synthetic_controls"] = audit_synthetic_controls()
    report["cpu_gbuffer_sha256"] = hashlib.sha256(inputs.tobytes()).hexdigest()
    report["cross_backend_max_abs"] = float(np.max(np.abs(outputs["current"] - outputs["gles"])))
    names = ("current.spv", "quad.spv", "motion.so", "unclipped.spv", "draw")
    report["build"] = {name: sha(base / name) for name in names}
    report["build"]["ribbon_history.py"] = sha(Path(__file__))
    report["full_frame_hashes"] = {name: hashlib.sha256(raw.tobytes()).hexdigest()
                                   for name, raw in outputs.items()}
    report["first_motion_max"] = float(np.linalg.norm(inputs[0, :, :, 4:6], axis=-1).max())
    if report["first_motion_max"] != 0:
        raise ValueError("non-zero initial motion")
    report["source"] = {name: sha(client / name) for name in (
        "zenith/optics/optics_math.hlsl", "zenith/optics/temporal_math.hlsl",
        "zenith/optics/temporal_pixels.hlsl", "zenith/optics/temporal_reference.py",
        "zenith/optics/contracts.py", "zenith/optics/egl32.py", "tools/zenith_vulkan_temporal/draw.cpp",
        "tools/zenith_vulkan_temporal/p18_pass_timer.hpp",
        "tools/zenith_vulkan_temporal/fullscreen.hlsl", "engine_physics_next/zenith_bridge.h",
        "zenith/physics/vectors.hpp", "zenith/physics/motion_math.hpp",
        "engine_physics_next/zenith_motion.cpp", "zenith/physics/ribbon.hpp")}
    report["end_ns"] = time.monotonic_ns()
    out = sub / "raw.npz"
    region = np.any(inputs[..., 7] != 0, axis=0)
    with ZipFile(out, "x", compression=ZIP_LZMA) as bundle:
        members = dict(region=region, input=inputs[:, region], ref=ref[region],
                       control_keys=keyframes, native_ribbon=points)
        members.update({name: raw[:, region] for name, raw in outputs.items()})
        for name, array in members.items():
            with bundle.open(name + ".npy", "w") as stream:
                np.lib.format.write_array(stream, array, allow_pickle=False)
    report["region_pixels"] = int(region.sum())
    report["raw_sha256"] = sha(out)
    (sub / "receipt.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    print(report["case"], report["pid"], report["vulkan_device"], report["worst"],
          "local", report["local_worst"], "psnr", report["exposed_psnr"],
          "ssim", report["exposed_ssim"], "clamp", report["clamping_violation_rate"],
          report["cross_backend_max_abs"], "motion", report["peakForegroundMotion"],
          "raw", out.stat().st_size)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client", type=Path)
    parser.add_argument("base", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("case", type=int)
    parser.add_argument("--width", type=int, default=WIDTH)
    parser.add_argument("--height", type=int, default=HEIGHT)
    return parser.parse_args(argv)


if __name__ == "__main__":
    opts = parse_args()
    run(opts.client.resolve(), opts.base.resolve(), opts.destination.resolve(),
        opts.case, width=opts.width, height=opts.height)
