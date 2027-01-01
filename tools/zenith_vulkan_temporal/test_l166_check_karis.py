"""【模块职责】纯 Python/NumPy 验证 check.py 的 Karis 方差箱反例锚点、GLES 变体与 CPU 参照。
【上游入口与下游输出】读取 zenith/optics/temporal_pixels.hlsl 与 temporal_reference，运行 unittest 断言。
【线程模型与不变量】纯 CPU 单进程确定性测试，不修改 zenith/optics/，不依赖 Vulkan 或 DXC 硬件。
【安全修改指南】保持对精确单次替换、3e-6/90dB 阈值与人工遮挡 100% 检出率的严格断言。
"""
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

TOOL_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOL_DIR.parents[1]
for entry in (str(TOOL_DIR), str(REPO_ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import check
from zenith.optics import temporal_reference

HLSL_PATH = REPO_ROOT / "zenith/optics/temporal_pixels.hlsl"


def _scalar_hlsl_neighborhood(current, row, col):
    h, w, _ = current.shape
    def _try(rr, cc):
        raw = np.asarray(current[max(0, min(h - 1, rr)), max(0, min(w - 1, cc))], dtype=np.float64)
        if not np.all(np.isfinite(raw)):
            return None
        return np.clip(raw, 0.0, 65504.0)
    def _comp(rgb):
        center = 0.25 * (rgb[0] + rgb[2])
        ycc = np.array([center + 0.5 * rgb[1], 0.5 * (rgb[0] - rgb[2]), 0.5 * rgb[1] - center], dtype=np.float64)
        return ycc / (1.0 + max(ycc[0], 0.0))
    c0 = _try(row, col)
    origin = _comp(c0) if c0 is not None else np.zeros(3, dtype=np.float64)
    mean_off, sq, count = np.zeros(3), np.zeros(3), 0.0
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            sample = _try(row + dr, col + dc)
            if sample is not None:
                v = _comp(sample) - origin
                mean_off += v
                sq += v * v
                count += 1.0
    if count <= 0.0:
        return np.zeros(3), np.zeros(3)
    mean_off /= count
    c_std = np.sqrt(np.maximum(0.0, sq / count - mean_off * mean_off))
    c_mean = mean_off + origin
    inv_scale = 1.0 / max(1.0 - c_mean[0], 1.0 / (1.0 + 65504.0))
    avg = np.clip(c_mean * inv_scale, [0.0, -65504.0, -65504.0], 65504.0)
    dev = np.clip([c_std[0] * inv_scale * inv_scale, c_std[1] * inv_scale, c_std[2] * inv_scale], 0.0, 65504.0)
    return avg, dev


def _scalar_hlsl_frame(scene):
    old, current, movement, depth, past_depth, _ = scene
    h, w, _ = current.shape
    out = np.zeros((h, w, 4), dtype=np.float64)
    for r, c in np.ndindex(h, w):
        mv = np.asarray(movement[r, c], dtype=np.float64)
        cur = check.sanitize_hdr(current[r, c])
        px, py = c + 0.5 - mv[0], r + 0.5 - mv[1]
        if not (np.isfinite(px) and np.isfinite(py)):
            out[r, c, :3] = cur
            continue
        ix, iy = max(0, min(w - 1, int(np.floor(px)))), max(0, min(h - 1, int(np.floor(py))))
        d, pd = float(depth[r, c]), float(past_depth[iy, ix])
        ok = (0.5 <= px <= w - 0.5 and 0.5 <= py <= h - 0.5 and 0.0 <= d < 1.0
              and 0.0 <= pd < 1.0 and abs(d - pd) <= 0.03 and mv[3] > 0.0)
        if not ok:
            out[r, c, :3] = cur
            continue
        avg, dev = _scalar_hlsl_neighborhood(current, r, c)
        prior = check.reproject_linear(old, np.full((h, w), px), np.full((h, w), py))[r, c]
        speed = min(float(np.linalg.norm(mv[:2])) / 8.0, 1.0)
        gamma, alpha = 1.25 - 0.5 * speed, 0.9 + (0.15 - 0.9) * speed
        direction = (prior @ check.YCOCG_MATRIX.T) - avg
        ray = temporal_reference.directional_limit(np.maximum(dev, 0.0) * gamma, direction)
        clipped = check.sanitize_hdr((avg + ray * direction) @ check.FROM_YCOCG_MATRIX.T)
        out[r, c, :3] = check.sanitize_hdr(cur + alpha * (clipped - cur))
        out[r, c, 3] = alpha
    return out


def _f32_karis_faint(scene, centered):
    old, cur, mv, _, _, _ = scene
    old, cur, mv = np.asarray(old, np.float32), np.asarray(cur, np.float32), np.asarray(mv, np.float32)
    h, w, _ = cur.shape
    out = np.zeros((h, w, 4), dtype=np.float32)
    def _ycc(rgb):
        mid = np.float32(0.25) * (rgb[0] + rgb[2])
        return np.array([mid + np.float32(0.5) * rgb[1], np.float32(0.5) * (rgb[0] - rgb[2]),
                         np.float32(0.5) * rgb[1] - mid], dtype=np.float32)
    def _comp(y):
        return y / (np.float32(1.0) + max(y[0], np.float32(0.0)))
    for r, c in np.ndindex(h, w):
        px, py = np.float32(c + 0.5) - mv[r, c, 0], np.float32(r + 0.5) - mv[r, c, 1]
        if not (0.5 <= px <= w - 0.5 and 0.5 <= py <= h - 0.5):
            out[r, c, :3] = cur[r, c]
            continue
        origin = _comp(_ycc(cur[r, c])) if centered else np.zeros(3, dtype=np.float32)
        m, sq = np.zeros(3, dtype=np.float32), np.zeros(3, dtype=np.float32)
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                v = _comp(_ycc(cur[max(0, min(h - 1, r + dr)), max(0, min(w - 1, c + dc))]))
                if centered:
                    v = v - origin
                m, sq = m + v, sq + v * v
        m = m / np.float32(9.0)
        c_std = np.sqrt(np.maximum(np.float32(0.0), sq / np.float32(9.0) - m * m))
        c_mean = m + origin if centered else m
        inv = np.float32(1.0) / max(np.float32(1.0) - c_mean[0], np.float32(1.0) / np.float32(65505.0))
        avg = c_mean * inv
        dev = np.array([c_std[0] * inv * inv, c_std[1] * inv, c_std[2] * inv], dtype=np.float32)
        speed = min(np.float32(np.linalg.norm(mv[r, c, :2])) / np.float32(8.0), np.float32(1.0))
        ext = dev * (np.float32(1.25) - np.float32(0.5) * speed)
        direction = _ycc(old[int(np.floor(py)), int(np.floor(px))]) - avg
        ray = min([np.float32(1.0)] + [ext[i] / abs(direction[i]) for i in range(3) if abs(direction[i]) > ext[i]])
        yuv = avg + ray * direction
        off = yuv[0] - yuv[2]
        rgb = np.array([off + yuv[1], yuv[0] + yuv[2], off - yuv[1]], dtype=np.float32)
        alpha = np.float32(0.9) + (np.float32(0.15) - np.float32(0.9)) * speed
        out[r, c, :3], out[r, c, 3] = cur[r, c] + alpha * (rgb - cur[r, c]), alpha
    return out


class TestL166CheckKaris(unittest.TestCase):
    def test_old_fragment_matches_head_hlsl_and_fails_fast_on_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "negative.hlsl"
            check.old_fragment(HLSL_PATH, out)
            text = out.read_text(encoding="utf-8")
            self.assertNotIn("origin", text)
            self.assertIn("float3 compressed = compressYCoCg(toYCoCg(sampleColor));", text)
            self.assertIn("float3 compressedMean = meanOffset;", text)
            mutated = Path(tmp) / "mutated.hlsl"
            mutated.write_text(HLSL_PATH.read_text(encoding="utf-8").replace("compressedMean", "renamedMean"), encoding="utf-8")
            with self.assertRaises(ValueError):
                check.old_fragment(mutated, Path(tmp) / "fail.hlsl")

    def test_old_fragment_uncentered_karis_breaks_faint_threshold_in_f32(self):
        scene = check.faint([0.86, 0.859, 0.86])
        centered = _f32_karis_faint(scene, centered=True)
        uncentered = _f32_karis_faint(scene, centered=False)
        self.assertGreater(float(np.max(np.abs(centered - uncentered))), check.PIXEL_LIMIT)

    def test_karis_shader_replaces_stats_once_and_fails_fast(self):
        base = temporal_reference.shader()
        patched = check.karis_shader(base)
        self.assertNotIn("Center before squaring", patched)
        self.assertIn("compressYCoCg", patched)
        self.assertIn("invScale", patched)
        self.assertEqual(patched.count("void stats(ivec2 at, out vec3 mu, out vec3 sigma)"), 1)
        with self.assertRaises(ValueError):
            check.karis_shader(patched)

    def test_karis_cpu_matches_hlsl_formula_and_eliminates_linear_drift(self):
        scenes = {
            "faint": check.faint([0.86, 0.859, 0.86]),
            "saturated": check.faint([0.91, 0.22, 0.38]),
            "motion": temporal_reference.moving_plate(),
            "whipPan": check.whip_pan(),
            "foregroundJump": check.foreground_jump(),
        }
        for name, scene in scenes.items():
            actual = check.karis_cpu(scene)
            expected = _scalar_hlsl_frame(scene)
            err = float(np.max(np.abs(actual - expected)))
            self.assertLess(err, 1e-12, f"{name} Karis CPU diverged from HLSL formula: {err}")
            span = max(1.0, float(np.max(np.abs(expected[:, :, :3]))))
            self.assertGreaterEqual(check.compute_psnr(actual[:, :, :3], expected[:, :, :3], span), check.PSNR_CPU_MIN_DB)
            self.assertGreaterEqual(check.compute_ssim(actual[:, :, :3], expected[:, :, :3], span), check.SSIM_CPU_MIN)
            self.assertEqual(check.clamping_violation_rate(actual[:, :, :3], scene[1], scene[2][:, :, :2]), 0.0)
        for name in ("motion", "whipPan", "foregroundJump"):
            lin = temporal_reference.cpu(scenes[name])
            kar = check.karis_cpu(scenes[name])
            self.assertGreater(float(np.max(np.abs(lin - kar))), 0.002)

    def test_karis_cpu_handles_nan_inf_and_hdr_boundaries(self):
        old, cur, mv, z, oldz, _ = check.whip_pan(width=16, height=16)
        cur = cur.astype(np.float64)
        old = old.astype(np.float64)
        cur[2:5, 2:5] = [12000.0, 45.0, 0.5]
        cur[8, 8] = [np.nan, 0.5, 0.5]
        cur[12:15, 12:15] = np.nan
        old[8, 8] = [np.inf, 1.0, 1.0]
        scene = (old, cur, mv, z, oldz, None)
        out = check.karis_cpu(scene)
        self.assertTrue(np.all(np.isfinite(out)))
        self.assertLessEqual(float(np.max(out[:, :, :3])), check.HDR_MAX)
        self.assertGreaterEqual(float(np.min(out[:, :, :3])), 0.0)
        hdr_cur = np.where(np.isfinite(cur), cur, 0.0)
        hdr_scene = (np.where(np.isfinite(old), old, 0.0), hdr_cur, mv, z, oldz, None)
        hdr_out = check.karis_cpu(hdr_scene)
        self.assertEqual(check.clamping_violation_rate(hdr_out[:, :, :3], hdr_cur, mv[:, :, :2]), 0.0)

    def test_negative_controls_and_artificial_ghosting_100_percent_detected(self):
        for scene in (temporal_reference.moving_plate(), check.whip_pan(), check.foreground_jump()):
            controls = check.evaluate_negative_controls(check.karis_cpu, scene)
            self.assertIsNotNone(controls)
            self.assertTrue(all(item["detected"] for item in controls.values()))
        bg = np.full((16, 16, 3), 0.15, dtype=np.float64)
        ghost = bg.copy()
        ghost[4:8, 4:8] = [3.5, 0.4, 0.2]
        self.assertGreater(check.clamping_violation_rate(ghost, bg, np.zeros((16, 16, 2))), 0.0)


if __name__ == "__main__":
    unittest.main()
