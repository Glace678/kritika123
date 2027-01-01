"""【模块职责】冷编 Vulkan 片元原件，与 GLES 和独立 CPU 按纹素核对。
【上游入口与下游输出】显式源码、Vulkan SDK/ICD、DXC 和新输出目录；生成三轮证词及反例。
【线程模型与不变量】每轮独立进程、CPU 软件设备、三个小合成场景；不可覆盖既有输出。
【安全修改指南】保留五纹理绑定，Mac/DirectX 未运行不签 EO‑08；不引入游戏资源。
"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

import numpy as np

NAMES = ("currentColor", "oldColor", "velocity", "currentDepth", "oldDepth")
PIXEL_LIMIT = 3e-6
ANGLE_LIMIT = .05
CHROMA_FLOOR = 1e-4
PSNR_CEILING_DB = 120.0
PSNR_CPU_MIN_DB = 90.0
SSIM_CPU_MIN = 0.9999
EXPOSED_PSNR_MIN_DB = 45.0
EXPOSED_SSIM_MIN = 0.99
CLAMPING_EPS = 1e-4
HDR_MAX = 65504.0
KARIS_MIN_DENOM = 1.0 / (1.0 + HDR_MAX)
YCOCG_MATRIX = np.asarray([[0.25, 0.5, 0.25], [0.5, 0.0, -0.5], [-0.25, 0.5, -0.25]], dtype=np.float64)
MAX_DIMENSION = 4096

OLD_GLES_STATS = (
    "void stats(ivec2 at, out vec3 mu, out vec3 sigma) {\n"
    "    // Center before squaring to preserve faint texture on bright surfaces.\n"
    "    vec3 origin = toYCoCg(current(at));\n    mu = vec3(0);\n    vec3 second = vec3(0);\n"
    "    for(int y=-1; y<=1; ++y) {\n      for(int x=-1; x<=1; ++x) {\n"
    "        vec3 value = toYCoCg(current(at+ivec2(x,y))) - origin;\n"
    "        mu += value;\n        second += value * value;\n      }\n    }\n"
    "    mu /= 9.0;\n    sigma = sqrt(max(vec3(0), second/9.0-mu*mu));\n    mu += origin;\n}"
)

KARIS_GLES_STATS = (
    "bool tryCurrent(ivec2 at, out vec3 color) {\n"
    "    vec3 raw = current(at);\n"
    "    if (!isFinite3(raw)) { color = vec3(0.0); return false; }\n"
    "    color = clamp(raw, vec3(0.0), vec3(65504.0)); return true;\n}\n"
    "vec3 compressYCoCg(vec3 y) { return y / (1.0 + max(y.x, 0.0)); }\n"
    "void stats(ivec2 at, out vec3 mu, out vec3 sigma) {\n"
    "    vec3 c, origin = vec3(0.0), meanOffset = vec3(0.0), second = vec3(0.0);\n"
    "    if (tryCurrent(at, c)) { origin = compressYCoCg(toYCoCg(c)); }\n"
    "    float validCount = 0.0;\n"
    "    for (int y = -1; y <= 1; ++y) { for (int x = -1; x <= 1; ++x) {\n"
    "        vec3 s; if (tryCurrent(at + ivec2(x, y), s)) {\n"
    "            vec3 v = compressYCoCg(toYCoCg(s)) - origin;\n"
    "            meanOffset += v; second += v * v; validCount += 1.0;\n"
    "        }\n    }}\n"
    "    if (validCount <= 0.0) { mu = vec3(0.0); sigma = vec3(0.0); return; }\n"
    "    meanOffset /= validCount;\n"
    "    vec3 cStd = sqrt(max(vec3(0.0), second / validCount - meanOffset * meanOffset));\n"
    "    vec3 cMean = meanOffset + origin;\n"
    "    float invScale = 1.0 / max(1.0 - cMean.x, 1.0 / (1.0 + 65504.0));\n"
    "    mu = clamp(cMean * invScale, vec3(0.0, -65504.0, -65504.0), vec3(65504.0));\n"
    "    sigma = clamp(vec3(cStd.x * invScale * invScale, cStd.y * invScale, cStd.z * invScale), vec3(0.0), vec3(65504.0));\n}"
)


def validate_dimensions(width, height):
    if isinstance(width, bool) or isinstance(height, bool):
        raise ValueError("Dimensions must be integers")
    if not isinstance(width, int) or not isinstance(height, int):
        raise ValueError("Dimensions must be integers")
    if width < 1 or height < 1 or width > MAX_DIMENSION or height > MAX_DIMENSION:
        raise ValueError(f"Dimensions out of range [1, {MAX_DIMENSION}]: {width}x{height}")
    return width, height


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def exact_replace(text, old, new, reason="Cannot construct old unstable-variance control on this source"):
    if text.count(old) != 1:
        raise ValueError(reason)
    return text.replace(old, new, 1)


def old_fragment(source, output):
    text = source.read_text(encoding="utf-8")
    origin_block = ("    float3 centerColor;\n    float3 origin = float3(0.0, 0.0, 0.0);\n"
                    "    if (tryFrameColor(pixel, centerColor)) {\n        origin = compressYCoCg(toYCoCg(centerColor));\n    }\n")
    text = exact_replace(text, origin_block, "")
    text = exact_replace(text, "                float3 compressed = compressYCoCg(toYCoCg(sampleColor)) - origin;",
                         "                float3 compressed = compressYCoCg(toYCoCg(sampleColor));")
    text = exact_replace(text, "    float3 compressedMean = meanOffset + origin;\n", "    float3 compressedMean = meanOffset;\n")
    output.write_text(text, encoding="utf-8")


def karis_gles_shader(source_text):
    return exact_replace(source_text, OLD_GLES_STATS, KARIS_GLES_STATS,
                         reason="Cannot patch GLES stats() to Karis variance box on this source")


def karis_neighborhood(current_rgb):
    raw = np.asarray(current_rgb, dtype=np.float64)
    finite = np.all(np.isfinite(raw), axis=-1)
    ycocg = np.where(finite[..., None], np.clip(raw, 0.0, HDR_MAX), 0.0) @ YCOCG_MATRIX.T
    comp = np.where(finite[..., None], ycocg / (1.0 + np.maximum(ycocg[..., 0], 0.0))[..., None], 0.0)
    win_c = np.lib.stride_tricks.sliding_window_view(np.pad(comp, ((1, 1), (1, 1), (0, 0)), mode="edge"), (3, 3), axis=(0, 1))
    win_v = np.lib.stride_tricks.sliding_window_view(np.pad(finite.astype(np.float64), ((1, 1), (1, 1)), mode="edge"), (3, 3), axis=(0, 1))
    diff = (win_c - comp[:, :, :, None, None]) * win_v[:, :, None, :, :]
    count = np.sum(win_v, axis=(-2, -1))
    valid = count > 0.0
    denom = np.where(valid, count, 1.0)[..., None]
    mean_off = np.sum(diff, axis=(-2, -1)) / denom
    comp_std = np.sqrt(np.maximum(0.0, np.sum(diff * diff, axis=(-2, -1)) / denom - mean_off * mean_off))
    comp_mean = mean_off + comp
    inv_scale = 1.0 / np.maximum(1.0 - comp_mean[..., 0], KARIS_MIN_DENOM)
    avg = np.clip(comp_mean * inv_scale[..., None], [0.0, -HDR_MAX, -HDR_MAX], HDR_MAX)
    dev = np.clip(np.stack((comp_std[..., 0] * inv_scale * inv_scale, comp_std[..., 1] * inv_scale,
                            comp_std[..., 2] * inv_scale), axis=-1), 0.0, HDR_MAX)
    return np.where(valid[..., None], avg, 0.0), np.where(valid[..., None], dev, 0.0)


def _sample_prior(old_rgb, prev_x, prev_y):
    h, w, _ = old_rgb.shape
    fin = np.all(np.isfinite(old_rgb), axis=-1)
    safe = np.where(fin[..., None], np.clip(old_rgb, 0.0, HDR_MAX), 0.0)
    bx, by = np.where(np.isfinite(prev_x), prev_x - 0.5, 0.0), np.where(np.isfinite(prev_y), prev_y - 0.5, 0.0)
    ax, ay = np.floor(bx).astype(np.int64), np.floor(by).astype(np.int64)
    px, py = np.clip(bx - ax, 0.0, 1.0), np.clip(by - ay, 0.0, 1.0)
    accum, w_sum = np.zeros((h, w, 3), dtype=np.float64), np.zeros((h, w), dtype=np.float64)
    for dx, dy, wt in ((0, 0, (1.0 - px) * (1.0 - py)), (1, 0, px * (1.0 - py)), (0, 1, (1.0 - px) * py), (1, 1, px * py)):
        cx, cy = np.clip(ax + dx, 0, w - 1), np.clip(ay + dy, 0, h - 1)
        use = np.where((wt > 0.0) & fin[cy, cx], wt, 0.0)
        accum += use[..., None] * safe[cy, cx]
        w_sum += use
    valid = (w_sum > 0.0) & np.isfinite(prev_x) & np.isfinite(prev_y)
    return np.where(valid[..., None], np.clip(accum / np.where(valid, w_sum, 1.0)[..., None], 0.0, HDR_MAX), 0.0)


def karis_cpu(scene, ignore_depth=False, cut=False):
    old, current, movement, depth, past_depth, _ = scene
    cur_raw = np.asarray(current, dtype=np.float64)
    cur_safe = np.where(np.isfinite(cur_raw), np.clip(cur_raw, 0.0, HDR_MAX), 0.0)
    h, w, _ = cur_safe.shape
    rows, cols = np.indices((h, w), dtype=np.float64)
    mov = np.asarray(movement, dtype=np.float64)
    prev_x, prev_y = cols + 0.5 - mov[..., 0], rows + 0.5 - mov[..., 1]
    pfin = np.isfinite(prev_x) & np.isfinite(prev_y)
    pcol = np.where(pfin, np.clip(np.floor(np.where(pfin, prev_x, 0.0)).astype(np.int64), 0, w - 1), 0)
    prow = np.where(pfin, np.clip(np.floor(np.where(pfin, prev_y, 0.0)).astype(np.int64), 0, h - 1), 0)
    d_cur, d_old = np.asarray(depth, dtype=np.float64), np.asarray(past_depth, dtype=np.float64)[prow, pcol]
    allowed = (np.bool_(not cut) & (mov[..., 3] > 0.0) & pfin
               & (prev_x >= 0.5) & (prev_x <= w - 0.5) & (prev_y >= 0.5) & (prev_y <= h - 0.5)
               & (d_cur >= 0.0) & (d_cur < 1.0) & (d_old >= 0.0) & (d_old < 1.0)
               & (np.abs(d_cur - d_old) <= (1.0 if ignore_depth else 0.03)))
    avg, dev = karis_neighborhood(cur_raw)
    prior_y = _sample_prior(np.asarray(old, dtype=np.float64), prev_x, prev_y) @ YCOCG_MATRIX.T
    speed = np.where(np.isfinite(mov[..., 0]) & np.isfinite(mov[..., 1]), np.clip(np.hypot(mov[..., 0], mov[..., 1]) / 8.0, 0.0, 1.0), 1.0)
    extent, direction = dev * (1.25 - 0.5 * speed)[..., None], prior_y - avg
    dist = np.abs(direction)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratios = np.where((dist <= extent) | (dist == 0.0), 1.0, extent / dist)
    box = avg + np.minimum(1.0, np.min(ratios, axis=-1))[..., None] * direction
    offset = box[..., 0] - box[..., 2]
    clipped = np.clip(np.stack((offset + box[..., 1], box[..., 0] + box[..., 2], offset - box[..., 1]), axis=-1), 0.0, HDR_MAX)
    alpha = np.clip(0.9 + (0.15 - 0.9) * speed, 0.0, 1.0)
    blended = np.clip(cur_safe + alpha[..., None] * (clipped - cur_safe), 0.0, HDR_MAX)
    out = np.zeros((h, w, 4), dtype=np.float64)
    out[..., :3], out[..., 3] = np.where(allowed[..., None], blended, cur_safe), np.where(allowed, alpha, 0.0)
    return out


def invoke(args, directory):
    result = subprocess.run(args, cwd=directory, check=True, capture_output=True,
                            text=True, timeout=60)
    return result.stdout + result.stderr


def build(opts, work):
    src = opts.source / "zenith/optics"
    tool = Path(__file__).resolve().parent
    invoke([opts.cxx, "-std=c++17", "-O2", "-I", opts.sdk, tool / "draw.cpp",
            "-Wl,-l:libvulkan.so.1", "-o", work / "draw"], work)
    flags = [opts.dxc, "-spirv", "-fspv-target-env=vulkan1.0", "-I", src]
    compile_shader = lambda kind, entry, source, output: invoke(
        [*flags, "-T", kind, "-E", entry, source, "-Fo", work / output], work)
    fragment = src / "temporal_pixels.hlsl"
    compile_shader("vs_6_0", "Fullscreen", tool / "fullscreen.hlsl", "fullscreen.spv")
    compile_shader("ps_6_0", "TemporalMain", fragment, "temporal.spv")
    old = work / "negative.hlsl"
    old_fragment(fragment, old)
    compile_shader("ps_6_0", "TemporalMain", old, "negative.spv")


def faint(color, width=32, height=24):
    validate_dimensions(width, height)
    y, x = np.indices((height, width))
    noise = np.stack([np.sin(x * 3.1 + y), np.cos(x - y * 1.2), np.sin(y * 2.7 + x)], 2)
    present = (np.asarray(color) + noise * 9e-5).astype("f4")
    old = (np.roll(present, -1, axis=1) + np.array([.04, -.02, .02])).astype("f4")
    depth = np.full(x.shape, .58, dtype="f4")
    motion = np.zeros((*x.shape, 4), dtype="f4")
    motion[:, :, 3] = 1
    h1, h2 = height // 3, (2 * height) // 3
    w1, w2 = width // 16, (3 * width) // 8
    motion[h1:h2, w1:w2, 0] = 1
    motion[h2:height, w1:w2, 0] = 8
    return old, present, motion, depth, depth, None


def whip_pan(width=64, height=48):
    y, x = np.indices((height, width))
    bg = np.stack((.15 + .04 * np.sin(x * 1.7), .22 + .05 * np.cos(y * 1.3),
                   .38 + .06 * np.sin((x + y) * 1.1)), axis=2).astype("f4")
    prior, current = bg.copy(), bg.copy()
    strip = (y >= 10) & (y < 38)
    before = strip & (x >= 8) & (x <= 18)
    after = strip & (x >= 34) & (x <= 44)
    emissive = np.asarray([.96, .18, .06], dtype="f4")
    prior[before], current[after] = emissive, emissive
    vel = np.zeros((height, width, 4), dtype="f4")
    vel[after, 0] = 26.0
    vel[:, :, 3] = 1.0
    z = np.full((height, width), .78, dtype="f4")
    oldz = np.full((height, width), .78, dtype="f4")
    z[after], oldz[before] = .26, .26
    return prior, current, vel, z, oldz, before & ~after


def foreground_jump(width=64, height=48):
    y, x = np.indices((height, width))
    bg = np.stack((.12 + .03 * np.cos(x * 1.4), .18 + .04 * np.sin(y * 1.6),
                   .34 + .05 * np.cos((x - y) * 1.2)), axis=2).astype("f4")
    prior, current = bg.copy(), bg.copy()
    block = (y >= 12) & (y < 36) & (x >= 20) & (x < 40)
    prior[block] = np.asarray([.92, .14, .08], dtype="f4")
    current[block] = np.asarray([.12, .88, .96], dtype="f4")
    vel = np.zeros((height, width, 4), dtype="f4")
    vel[block, 0] = 12.0
    vel[:, :, 3] = 1.0
    z = np.full((height, width), .78, dtype="f4")
    oldz = np.full((height, width), .78, dtype="f4")
    z[block], oldz[block] = .22, .62
    return prior, current, vel, z, oldz, block


def compute_psnr(actual, target, data_range=1.0):
    lhs = np.asarray(actual, dtype=np.float64)
    rhs = np.asarray(target, dtype=np.float64)
    if not (np.all(np.isfinite(lhs)) and np.all(np.isfinite(rhs))):
        raise ValueError("Non-finite PSNR input")
    mse = float(np.mean((lhs - rhs) ** 2))
    if mse <= 0.0:
        return PSNR_CEILING_DB
    return min(PSNR_CEILING_DB, float(10.0 * np.log10((data_range * data_range) / mse)))


def compute_ssim(actual, target, data_range=1.0):
    lhs = np.asarray(actual, dtype=np.float64)
    rhs = np.asarray(target, dtype=np.float64)
    if not (np.all(np.isfinite(lhs)) and np.all(np.isfinite(rhs))):
        raise ValueError("Non-finite SSIM input")
    c1, c2 = (0.01 * data_range) ** 2, (0.03 * data_range) ** 2
    axes = (0, 1) if lhs.ndim == 3 else (0,)
    mu_x, mu_y = np.mean(lhs, axis=axes), np.mean(rhs, axis=axes)
    dx, dy = lhs - mu_x, rhs - mu_y
    var_x, var_y = np.mean(dx * dx, axis=axes), np.mean(dy * dy, axis=axes)
    cov_xy = np.mean(dx * dy, axis=axes)
    num = (2.0 * mu_x * mu_y + c1) * (2.0 * cov_xy + c2)
    den = (mu_x * mu_x + mu_y * mu_y + c1) * (var_x + var_y + c2)
    return float(np.mean(num / den))


def clamping_violation_rate(output_rgb, current_rgb, motion, fast_at=8.0, eps=CLAMPING_EPS):
    out_y = np.asarray(output_rgb, dtype=np.float64) @ YCOCG_MATRIX.T
    cur_y = np.asarray(current_rgb, dtype=np.float64) @ YCOCG_MATRIX.T
    padded = np.pad(cur_y, ((1, 1), (1, 1), (0, 0)), mode="edge")
    patches = np.lib.stride_tricks.sliding_window_view(padded, (3, 3), axis=(0, 1))
    centered = patches - cur_y[:, :, :, None, None]
    mean_d = np.mean(centered, axis=(-2, -1))
    sigma = np.sqrt(np.maximum(0.0, np.mean(centered * centered, axis=(-2, -1)) - mean_d * mean_d))
    mu = cur_y + mean_d
    speed = np.clip(np.linalg.norm(np.asarray(motion, dtype=np.float64), axis=-1) / float(fast_at), 0.0, 1.0)
    gamma = (1.25 - 0.5 * speed)[..., None]
    low = np.minimum(cur_y, mu - gamma * sigma) - float(eps)
    high = np.maximum(cur_y, mu + gamma * sigma) + float(eps)
    return float(np.mean(np.any((out_y < low) | (out_y > high), axis=-1)))


def evaluate_negative_controls(cpu_fn, scene):
    old, present, motion, _, _, exposed = scene
    if exposed is None or not np.any(exposed):
        return None
    span = max(1.0, float(np.max(np.abs(present))))
    no_depth = cpu_fn(scene, ignore_depth=True)[:, :, :3]
    wrong_blend = np.asarray(present, dtype=np.float64).copy()
    wrong_blend[exposed] = 0.35 * wrong_blend[exposed] + 0.65 * np.asarray(old, dtype=np.float64)[exposed]
    controls = {}
    for label, candidate in (("noDepth", no_depth), ("wrongBlend", wrong_blend)):
        psnr = compute_psnr(candidate[exposed], present[exposed], span)
        ssim = compute_ssim(candidate[exposed], present[exposed], span)
        clamp = clamping_violation_rate(candidate, present, motion[:, :, :2])
        peak = float(np.max(np.abs(candidate[exposed] - present[exposed])))
        detected = (peak >= 0.005) or (psnr < EXPOSED_PSNR_MIN_DB) or (ssim < EXPOSED_SSIM_MIN) or (clamp > 0.0)
        if not detected:
            raise ValueError(f"Artificial occlusion negative control {label} unexpectedly passed")
        controls[label] = {"detected": detected, "peakAbs": peak, "exposedPsnr": psnr,
                           "exposedSsim": ssim, "clampingViolationRate": clamp}
    return controls


def angle(actual, expected, transform):
    chroma_a = transform(actual[:, :, :3])[:, :, 1:]
    chroma_b = transform(expected[:, :, :3])[:, :, 1:]
    left = np.linalg.norm(chroma_a, axis=-1)
    right = np.linalg.norm(chroma_b, axis=-1)
    valid = (left >= CHROMA_FLOOR) & (right >= CHROMA_FLOOR)
    cross = chroma_a[..., 0] * chroma_b[..., 1] - chroma_a[..., 1] * chroma_b[..., 0]
    dot = np.sum(chroma_a * chroma_b, axis=-1)
    degrees = np.abs(np.degrees(np.arctan2(cross[valid], dot[valid])))
    return {"maxDegrees": float(degrees.max(initial=0)), "tested": int(valid.sum()),
            "excluded": int((~valid).sum())}


def read_vulkan(work, case, shape, pixel_shader):
    h, w, _ = shape
    output = case.with_suffix("." + pixel_shader + ".pixels")
    log = invoke([work / "draw", str(w), str(h), work / "fullscreen.spv",
                  work / (pixel_shader + ".spv"), case, output], work)
    return np.frombuffer(output.read_bytes(), dtype="<f4").reshape(shape), log.strip(), sha(output)


def exact_error(actual, expected):
    if not np.all(np.isfinite(actual)):
        raise ValueError("Non-finite shader output")
    return float(np.max(np.abs(actual - expected)))


def measure(ctx, api, scene, name, root, work):
    expected = api["cpu"](scene)
    h, w, _ = expected.shape
    textures = api["inputs"](scene)
    samples, _ = ctx.draw(api["vertex"], api["shader"](), textures, w, h, 1, 3)
    gles = samples[:, :, 0, :]
    source = root / (name + ".input")
    frame = struct.pack("<5fI8x", w, h, 8, .03, .9, 0)
    source.write_bytes(b"".join(textures[key].tobytes() for key in NAMES) + frame)
    actual, device, digest = read_vulkan(work, source, expected.shape, "temporal")
    span = max(1.0, float(np.max(np.abs(expected[:, :, :3]))))
    clamp_rate = clamping_violation_rate(actual[:, :, :3], scene[1], scene[2][:, :, :2])
    psnr_cpu = compute_psnr(actual[:, :, :3], expected[:, :, :3], span)
    ssim_cpu = compute_ssim(actual[:, :, :3], expected[:, :, :3], span)
    result = {"pixels": h * w, "input": sha(source), "rgba": digest, "vulkan": device,
              "vulkanGles": exact_error(actual, gles), "vulkanCpu": exact_error(actual, expected),
              "angle": angle(actual, expected, api["transform"]), "clampingViolationRate": clamp_rate,
              "psnrCpu": psnr_cpu, "ssimCpu": ssim_cpu}
    if max(result["vulkanGles"], result["vulkanCpu"]) >= PIXEL_LIMIT:
        raise ValueError("Texture backends disagree")
    if result["angle"]["maxDegrees"] >= ANGLE_LIMIT or not result["angle"]["tested"]:
        raise ValueError("Texture chroma comparison failed")
    if clamp_rate > 0.0 or psnr_cpu < PSNR_CPU_MIN_DB or ssim_cpu < SSIM_CPU_MIN:
        raise ValueError("Clamping or fidelity check failed")
    negatives = evaluate_negative_controls(api["cpu"], scene)
    if negatives is not None:
        result["negativeControls"] = negatives
    if name == "faint":
        negative, _, _ = read_vulkan(work, source, expected.shape, "negative")
        result["negativeVulkanGles"] = exact_error(negative, gles)
        if result["negativeVulkanGles"] <= PIXEL_LIMIT:
            raise ValueError("Unstable variance negative unexpectedly passed")
    return result


def worker(source, root, work, width=None, height=None):
    sys.path.insert(0, str(source))
    from zenith.optics import contracts, egl32, temporal_reference
    for module in (contracts, egl32, temporal_reference):
        if not Path(module.__file__).resolve().is_relative_to(source):
            raise ValueError("Module was not imported from the frozen source tree")
    api = {"cpu": karis_cpu, "inputs": temporal_reference.inputs,
           "shader": lambda: karis_gles_shader(temporal_reference.shader()),
           "transform": temporal_reference.to_space,
           "vertex": contracts.VERTEX_ES}
    if width is not None or height is not None:
        validate_dimensions(width, height)
        faint_w, faint_h = width, height
        motion_scene = temporal_reference.moving_plate(width=width, height=height)
    else:
        faint_w, faint_h = 32, 24
        motion_scene = temporal_reference.moving_plate()
    scenes = {"faint": faint([.86, .859, .86], width=faint_w, height=faint_h),
              "saturated": faint([.91, .22, .38], width=faint_w, height=faint_h),
              "motion": motion_scene, "whipPan": whip_pan(),
              "foregroundJump": foreground_jump()}
    with egl32.Context() as ctx:
        report = {name: measure(ctx, api, case, name, root, work) for name, case in scenes.items()}
        report["glesDevice"] = ctx.renderer
    report["pid"] = os.getpid()
    (root / "report.json").write_text(json.dumps(report, indent=2) + "\n")


def launch(opts):
    if opts.width is not None or opts.height is not None:
        validate_dimensions(opts.width, opts.height)
    source = opts.source.resolve(strict=True)
    destination = opts.output.resolve()
    if destination.is_relative_to(source):
        raise ValueError("Output must not be inside frozen source")
    opts.sdk = opts.sdk.resolve(strict=True)
    opts.dxc = opts.dxc.resolve(strict=True)
    opts.icd = opts.icd.resolve(strict=True)
    opts.source = source
    destination.mkdir()
    build(opts, destination)
    os.environ.update(LIBGL_ALWAYS_SOFTWARE="1", LP_NUM_THREADS="1", MESA_SHADER_CACHE_DISABLE="true",
                      VK_DRIVER_FILES=str(opts.icd), PYTHONDONTWRITEBYTECODE="1")
    reports = []
    size_args = []
    if opts.width is not None:
        size_args = ["--width", str(opts.width), "--height", str(opts.height)]
    for index in range(3):
        root = destination / str(index + 1)
        root.mkdir()
        invoke([sys.executable, "-I", "-B", str(Path(__file__).resolve()),
                "--worker", str(source), str(root), str(destination), *size_args], destination)
        reports.append(json.loads((root / "report.json").read_text()))
    names = ("faint", "saturated", "motion", "whipPan", "foregroundJump")
    for name in names:
        if len({(r[name]["input"], r[name]["rgba"]) for r in reports}) != 1:
            raise ValueError("Independent runs disagreed on exact inputs or outputs")
    bindings = source / "zenith/optics"
    hashes = {name: sha(bindings / name) for name in
              ("temporal_pixels.hlsl", "temporal_math.hlsl", "optics_math.hlsl", "temporal_reference.py")}
    (destination / "summary.json").write_text(json.dumps({"runs": reports, "source": hashes,
        "vulkanFragment": sha(destination / "temporal.spv"), "metalRuntime": False,
        "directXRuntime": False}, indent=2) + "\n")


def main():
    if sys.argv[1:2] == ["--worker"]:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--worker", action="store_true")
        parser.add_argument("source", type=Path)
        parser.add_argument("root", type=Path)
        parser.add_argument("work", type=Path)
        parser.add_argument("--width", type=int, default=None)
        parser.add_argument("--height", type=int, default=None)
        wopts = parser.parse_args()
        worker(wopts.source, wopts.root, wopts.work, width=wopts.width, height=wopts.height)
        return
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "sdk", "dxc", "icd", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--cxx", default="g++")
    parser.add_argument("--width", type=int, default=None)
    parser.add_argument("--height", type=int, default=None)
    launch(parser.parse_args())


if __name__ == "__main__":
    main()
