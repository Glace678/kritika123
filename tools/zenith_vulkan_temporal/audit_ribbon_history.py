"""【模块职责】从原始像素独立复算刀光历史残影。
【上游入口与下游输出】消费冻结收据、源码和无损像素，输出每组最大值。
【线程模型与不变量】纯只读，重算掩码，不调用采集脚本或执行证物。
【安全修改指南】保留独立参照和深度反例，射线单独消融不要求失败。
"""
from hashlib import file_digest
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import numpy as np


def digest(file):
    with file.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


SOURCES = {
    "zenith/optics/optics_math.hlsl", "zenith/optics/temporal_math.hlsl",
    "zenith/optics/temporal_pixels.hlsl", "zenith/optics/temporal_reference.py",
    "zenith/optics/contracts.py", "zenith/optics/egl32.py", "tools/zenith_vulkan_temporal/draw.cpp",
    "tools/zenith_vulkan_temporal/p18_pass_timer.hpp",
    "tools/zenith_vulkan_temporal/fullscreen.hlsl", "engine_physics_next/zenith_bridge.h",
    "zenith/physics/vectors.hpp", "zenith/physics/motion_math.hpp",
    "engine_physics_next/zenith_motion.cpp", "zenith/physics/ribbon.hpp",
}
BUILDS = {"current.spv", "quad.spv", "motion.so", "unclipped.spv", "draw", "ribbon_history.py"}
MEMBERS = {"region", "input", "ref", "control_keys", "native_ribbon",
           "current", "current-only", "no-depth", "no-ray", "neither", "gles"}
DEFAULT_WIDTH = 80
DEFAULT_HEIGHT = 52
MAX_DIMENSION = 4096
RAW_BYTES_PER_ROI_PIXEL = (7 * 8 + 4 + 6 * 7 * 4) * 4
RAW_METADATA_ALLOWANCE = 64 * 1024
MAX_RAW_ARCHIVE_BYTES = 1024 * 1024 * 1024
PSNR_CEILING_DB = 120.0
EXPOSED_PSNR_MIN_DB = 45.0
EXPOSED_SSIM_MIN = 0.99
LOCAL_WORST_LIMIT = 0.005
CLAMPING_EPS = 1e-4
YCOCG_MATRIX = np.asarray([[0.25, 0.5, 0.25], [0.5, 0.0, -0.5], [-0.25, 0.5, -0.25]], dtype=np.float64)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def require_finite(array, label):
    values = np.asarray(array, dtype=np.float64)
    require(bool(np.all(np.isfinite(values))), f"non-finite {label}")
    return values


def compute_psnr(actual, target, data_range=1.0):
    span = float(data_range)
    require(np.isfinite(span) and span > 0.0, "invalid PSNR data_range")
    lhs = require_finite(actual, "psnr actual")
    rhs = require_finite(target, "psnr target")
    require(lhs.shape == rhs.shape and lhs.size > 0, "invalid PSNR shape")
    mse = float(np.mean((lhs - rhs) ** 2))
    require(np.isfinite(mse), "non-finite PSNR mse")
    if mse <= 0.0:
        return PSNR_CEILING_DB
    return min(PSNR_CEILING_DB, float(10.0 * np.log10((span * span) / mse)))


def compute_ssim(actual, target, data_range=1.0):
    span = float(data_range)
    require(np.isfinite(span) and span > 0.0, "invalid SSIM data_range")
    lhs = require_finite(actual, "ssim actual")
    rhs = require_finite(target, "ssim target")
    require(lhs.shape == rhs.shape and lhs.size > 0, "invalid SSIM shape")
    c1, c2 = (0.01 * span) ** 2, (0.03 * span) ** 2
    mu_x, mu_y = np.mean(lhs, axis=0), np.mean(rhs, axis=0)
    dx, dy = lhs - mu_x, rhs - mu_y
    var_x, var_y = np.mean(dx * dx, axis=0), np.mean(dy * dy, axis=0)
    cov_xy = np.mean(dx * dy, axis=0)
    num = (2.0 * mu_x * mu_y + c1) * (2.0 * cov_xy + c2)
    den = (mu_x * mu_x + mu_y * mu_y + c1) * (var_x + var_y + c2)
    score = float(np.mean(num / den))
    require(np.isfinite(score), "non-finite SSIM score")
    return score


def _interior_mask(region):
    padded = np.pad(np.asarray(region, dtype=np.bool_), 1, mode="edge")
    return np.all(np.lib.stride_tricks.sliding_window_view(padded, (3, 3)), axis=(-2, -1))


def roi_clamping_violation_rate(region, output_seq, frame_seq, eps=CLAMPING_EPS):
    inner = _interior_mask(region)
    if not np.any(inner):
        return 0.0
    ys, xs = np.nonzero(region)
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    sub_region = region[y0:y1, x0:x1]
    sub_inner = inner[y0:y1, x0:x1]
    sh, sw = sub_region.shape
    worst = 0.0
    for tick in range(frame_seq.shape[0]):
        cur_2d = np.zeros((sh, sw, 3), dtype=np.float64)
        out_2d = np.zeros((sh, sw, 3), dtype=np.float64)
        vel_2d = np.zeros((sh, sw, 2), dtype=np.float64)
        cur_2d[sub_region] = frame_seq[tick, :, :3]
        out_2d[sub_region] = output_seq[tick, :, :3]
        vel_2d[sub_region] = frame_seq[tick, :, 4:6]
        cur_y = cur_2d @ YCOCG_MATRIX.T
        out_y = out_2d @ YCOCG_MATRIX.T
        padded = np.pad(cur_y, ((1, 1), (1, 1), (0, 0)), mode="edge")
        patches = np.lib.stride_tricks.sliding_window_view(padded, (3, 3), axis=(0, 1))
        centered = patches - cur_y[:, :, :, None, None]
        mean_d = np.mean(centered, axis=(-2, -1))
        sigma = np.sqrt(np.maximum(0.0, np.mean(centered * centered, axis=(-2, -1)) - mean_d * mean_d))
        mu = cur_y + mean_d
        speed = np.clip(np.linalg.norm(vel_2d, axis=-1) / 8.0, 0.0, 1.0)
        gamma = (1.25 - 0.5 * speed)[..., None]
        low = np.minimum(cur_y, mu - gamma * sigma) - float(eps)
        high = np.maximum(cur_y, mu + gamma * sigma) + float(eps)
        violated = np.any((out_y < low) | (out_y > high), axis=-1)
        worst = max(worst, float(np.mean(violated[sub_inner])))
    return worst


def _receipt_dimensions(receipt):
    width = receipt.get("width", DEFAULT_WIDTH)
    height = receipt.get("height", DEFAULT_HEIGHT)
    require(not isinstance(width, bool) and not isinstance(height, bool)
            and isinstance(width, int) and isinstance(height, int),
            "receipt dimensions must be integers")
    require(1 <= width <= MAX_DIMENSION and 1 <= height <= MAX_DIMENSION,
            f"receipt dimensions out of range [1, {MAX_DIMENSION}]: {width}x{height}")
    return width, height


def raw_size_limit(width=DEFAULT_WIDTH, height=DEFAULT_HEIGHT, region_pixels=None):
    require(not isinstance(width, bool) and not isinstance(height, bool)
            and isinstance(width, int) and isinstance(height, int)
            and 1 <= width <= MAX_DIMENSION and 1 <= height <= MAX_DIMENSION,
            "invalid raw archive dimensions")
    canvas_pixels = width * height
    if region_pixels is None:
        roi_pixels = canvas_pixels
    else:
        require(not isinstance(region_pixels, bool) and isinstance(region_pixels, int)
                and 0 <= region_pixels <= canvas_pixels,
                "invalid receipt region_pixels")
        roi_pixels = region_pixels
    theoretical_max = canvas_pixels + roi_pixels * RAW_BYTES_PER_ROI_PIXEL + RAW_METADATA_ALLOWANCE
    return min(theoretical_max, MAX_RAW_ARCHIVE_BYTES)


def validate_raw(raw, width=DEFAULT_WIDTH, height=DEFAULT_HEIGHT, region_pixels=None):
    limit = raw_size_limit(width=width, height=height, region_pixels=region_pixels)
    require(0 < raw.stat().st_size <= limit, "unbounded raw archive")
    with ZipFile(raw) as archive:
        children = archive.infolist()
        require(len(children) == len(MEMBERS), "duplicate raw members")
        require({child.filename for child in children} == {name + ".npy" for name in MEMBERS},
                "incomplete or unexpected raw members")
        require(sum(child.file_size for child in children) <= limit, "unbounded raw tensors")


def _verify_receipt_hashes(where, frozen, build, tool, index):
    receipt = json.loads((where / "receipt.json").read_text())
    require(receipt["case"] == index, "bound case ordinal")
    width, height = _receipt_dimensions(receipt)
    raw = where / "raw.npz"
    validate_raw(raw, width=width, height=height, region_pixels=receipt.get("region_pixels"))
    require(digest(raw) == receipt["raw_sha256"], "raw digest changed")
    require(set(receipt["source"]) == SOURCES, "source list changed")
    require(set(receipt["build"]) == BUILDS, "build list changed")
    require(receipt["client"] == str(frozen), "frozen input root")
    for name, expected in receipt["source"].items():
        require(expected == digest(frozen / name), "same pinned source")
    for name, expected in receipt["build"].items():
        origin = tool if name == "ribbon_history.py" else build
        require(expected == digest(origin / name), "same built artifact")
    return receipt, raw


def _recompute_method(method, picture, frames, region, exposed, backdrop, greatest, ref_span):
    require(picture.shape == frames.shape[:2] + (4,), "same backend footprint")
    pic = require_finite(picture, f"{method} image")
    residual = np.abs(pic[..., :3] - backdrop).max(axis=2)
    denom = require_finite(greatest[exposed], f"{method} contrast")
    require(bool(np.all(denom > 0.0)), f"non-positive contrast denominator in {method}")
    ratio = require_finite(residual[exposed] / denom, f"{method} local ratio")
    local_score = float(np.max(ratio))
    min_psnr, min_ssim = PSNR_CEILING_DB, 1.0
    for tick in range(frames.shape[0]):
        sel = exposed[tick]
        if not np.any(sel):
            continue
        min_psnr = min(min_psnr, compute_psnr(pic[tick, sel, :3], backdrop[0, sel], ref_span))
        min_ssim = min(min_ssim, compute_ssim(pic[tick, sel, :3], backdrop[0, sel], ref_span))
    roi_clamp = roi_clamping_violation_rate(region, pic, frames)
    return local_score, min_psnr, min_ssim, roi_clamp


def _verify_thresholds(receipt, values, exp_psnr, exp_ssim, roi_clamp):
    require(values["current"] < LOCAL_WORST_LIMIT and values["gles"] < LOCAL_WORST_LIMIT,
            "GV-40 strict residual")
    require(values["no-depth"] >= LOCAL_WORST_LIMIT and values["neither"] >= LOCAL_WORST_LIMIT,
            "missing depth fails")
    require(exp_psnr["current"] >= EXPOSED_PSNR_MIN_DB and exp_psnr["gles"] >= EXPOSED_PSNR_MIN_DB,
            "strict exposed PSNR")
    require(exp_ssim["current"] >= EXPOSED_SSIM_MIN and exp_ssim["gles"] >= EXPOSED_SSIM_MIN,
            "strict exposed SSIM")
    require(roi_clamp["current"] == 0.0 and roi_clamp["gles"] == 0.0, "strict ROI clamping violation rate")
    for neg in ("no-depth", "neither"):
        neg_failed = (values[neg] >= LOCAL_WORST_LIMIT or exp_psnr[neg] < EXPOSED_PSNR_MIN_DB
                      or exp_ssim[neg] < EXPOSED_SSIM_MIN)
        require(neg_failed, f"negative control {neg} must fail")
    if "clamping_violation_rate" in receipt:
        rates = receipt["clamping_violation_rate"]
        require(rates["current"] == 0.0 and rates["gles"] == 0.0, "strict full-frame clamping rate")


def _visibility_thresholds(width, height):
    area_scale = (width * height) / (DEFAULT_WIDTH * DEFAULT_HEIGHT)
    return min(60, int(60 * area_scale)), min(120, int(120 * area_scale))


def verify(root, frozen, build, tool, index):
    where = root / f"fixed-case-{index}"
    receipt, raw = _verify_receipt_hashes(where, frozen, build, tool, index)
    width, height = _receipt_dimensions(receipt)
    values, exp_psnr, exp_ssim, roi_clamp = {}, {}, {}, {}
    with np.load(raw, allow_pickle=False) as clip:
        region, frames = clip["region"], clip["input"]
        require(region.shape == (height, width) and region.dtype == np.bool_, "authored measurement region")
        roi_count = int(np.count_nonzero(region))
        if "region_pixels" in receipt:
            require(roi_count == receipt["region_pixels"], "receipt region_pixels mismatch")
        require(np.isfinite(frames).all() and np.isin(frames[..., 7], (0, 1)).all(), "finite owned pixels")
        require(frames.shape == (7, roi_count, 8), "raw tensor footprint")
        require(np.array_equal(clip["current-only"][..., :3], frames[..., :3]), "current-only color")
        require(np.all(clip["current-only"][..., 3] == 0), "current-only weight")
        require(np.all(frames[0, :, 4:6] == 0), "first motion is zero")
        require(np.max(np.linalg.norm(frames[1:, :, 4:6], axis=2)) >= 8, "actual high speed")
        mask = frames[..., 7] > 0
        old = np.logical_or.accumulate(mask, axis=0)
        exposed = np.vstack((np.zeros_like(old[0]), old[:-1])) & ~mask
        just = mask[:-1] & ~mask[1:]
        min_just, min_exposed = _visibility_thresholds(width, height)
        require(np.count_nonzero(just) > min_just and np.count_nonzero(exposed) > min_exposed,
                "nontrivial visibility change")
        backdrop = require_finite(clip["ref"][None, ..., :3], "ref backdrop")
        ref_span = max(1.0, float(np.max(np.abs(backdrop))))
        contrast = np.abs(frames[..., :3] - backdrop).max(axis=2)
        greatest = np.maximum.accumulate(np.where(mask, contrast, 0.0), axis=0)
        for method in ["current", "no-depth", "no-ray", "neither", "gles"]:
            score, psnr, ssim, clamp = _recompute_method(
                method, clip[method], frames, region, exposed, backdrop, greatest, ref_span)
            require(np.isclose(score, receipt["local_worst"][method], rtol=1e-5, atol=1e-10),
                    "independent score matches")
            if "exposed_psnr" in receipt:
                require(np.isclose(psnr, receipt["exposed_psnr"][method], rtol=1e-5, atol=1e-6),
                        "independent exposed_psnr matches")
            if "exposed_ssim" in receipt:
                require(np.isclose(ssim, receipt["exposed_ssim"][method], rtol=1e-5, atol=1e-6),
                        "independent exposed_ssim matches")
            if "roi_clamping_violation_rate" in receipt:
                require(np.isclose(clamp, receipt["roi_clamping_violation_rate"][method],
                                   rtol=1e-5, atol=1e-10), "independent roi clamping matches")
            values[method], exp_psnr[method], exp_ssim[method], roi_clamp[method] = score, psnr, ssim, clamp
        _verify_thresholds(receipt, values, exp_psnr, exp_ssim, roi_clamp)
        require(np.max(np.abs(clip["current"] - clip["gles"])) < 3e-6, "backend pixel agreement")
        require("SwiftShader" in receipt["vulkan_device"], "SwiftShader renderer")
        values.update(roi=int(region.sum()), samples=int(exposed.sum()), new=int(just.sum()))
    return dict(pid=receipt["pid"], case=index, values=values, exposed_psnr=exp_psnr,
                exposed_ssim=exp_ssim, roi_clamping_violation_rate=roi_clamp,
                clamping_violation_rate=receipt.get("clamping_violation_rate", {}),
                start=receipt["start_ns"], end=receipt["end_ns"])


def review(root, frozen, build, tool):
    results = [verify(root, frozen, build, tool, index) for index in range(3)]
    require(len({row["pid"] for row in results}) == 3, "three independent processes")
    for preceding, following in zip(results[:-1], results[1:], strict=True):
        require(preceding["start"] < preceding["end"] < following["start"], "ordered independent windows")
    return results


if __name__ == "__main__":
    roots = [Path(value).resolve(strict=True) for value in sys.argv[1:]]
    print(json.dumps(review(*roots), indent=2))
