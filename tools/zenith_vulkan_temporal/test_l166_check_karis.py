"""【模块职责】验证 check.py 的 Karis 方差箱反例锚点、同源 CPU/GLES 参照与线性钳制零误报。
【上游入口与下游输出】读取冻结的 temporal_pixels.hlsl 与 temporal_reference，输出 unittest 判定。
【线程模型与不变量】纯 CPU 单进程确定性测试，使用临时目录隔离，不修改 zenith/optics/ 源文件。
【安全修改指南】保持 PIXEL_LIMIT/PSNR/SSIM/clamping 严格红线与精确锚点快速失败语义。
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

TOOL_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOL_DIR.parents[1]
OPTICS_DIR = REPO_ROOT / "zenith" / "optics"
for entry in (str(TOOL_DIR), str(REPO_ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import check  # noqa: E402
from zenith.optics import contracts, egl32, temporal_reference  # noqa: E402


def _scalar_hlsl_neighborhood(current_rgb, row, col):
    h, w, _ = current_rgb.shape
    raw_c = current_rgb[row, col]
    origin = np.zeros(3, dtype=np.float64)
    if np.all(np.isfinite(raw_c)):
        c_clamped = np.clip(raw_c, 0.0, 65504.0)
        y_c = temporal_reference.to_space(c_clamped)
        origin = y_c / (1.0 + max(y_c[0], 0.0))
    mean_off = np.zeros(3, dtype=np.float64)
    squared = np.zeros(3, dtype=np.float64)
    valid_count = 0.0
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            sy, sx = min(max(row + dy, 0), h - 1), min(max(col + dx, 0), w - 1)
            raw_s = current_rgb[sy, sx]
            if np.all(np.isfinite(raw_s)):
                s_clamped = np.clip(raw_s, 0.0, 65504.0)
                y_s = temporal_reference.to_space(s_clamped)
                comp = y_s / (1.0 + max(y_s[0], 0.0)) - origin
                mean_off += comp
                squared += comp * comp
                valid_count += 1.0
    if valid_count <= 0.0:
        return np.zeros(3, dtype=np.float64), np.zeros(3, dtype=np.float64)
    mean_off /= valid_count
    comp_std = np.sqrt(np.maximum(0.0, squared / valid_count - mean_off * mean_off))
    comp_mean = mean_off + origin
    inv_scale = 1.0 / max(1.0 - comp_mean[0], 1.0 / (1.0 + 65504.0))
    avg = np.clip(comp_mean * inv_scale, [0.0, -65504.0, -65504.0], 65504.0)
    raw_dev = np.array([comp_std[0] * inv_scale * inv_scale,
                        comp_std[1] * inv_scale, comp_std[2] * inv_scale], dtype=np.float64)
    return avg, np.clip(raw_dev, 0.0, 65504.0)


def _scalar_hlsl_karis_cpu(scene):
    old, current, movement, depth, past_depth, _ = scene
    h, w, _ = current.shape
    out = np.zeros((h, w, 4), dtype=np.float64)
    for r, c in np.ndindex(h, w):
        cur = np.where(np.isfinite(current[r, c]), np.clip(current[r, c], 0.0, 65504.0), 0.0)
        px, py = (c + 0.5) - float(movement[r, c, 0]), (r + 0.5) - float(movement[r, c, 1])
        pcol, prow = min(max(int(np.floor(px)), 0), w - 1), min(max(int(np.floor(py)), 0), h - 1)
        d0, d1 = float(depth[r, c]), float(past_depth[prow, pcol])
        allowed = (float(movement[r, c, 3]) > 0.0 and 0.5 <= px <= w - 0.5 and 0.5 <= py <= h - 0.5
                   and 0.0 <= d0 < 1.0 and 0.0 <= d1 < 1.0 and abs(d0 - d1) <= 0.03)
        if not allowed:
            out[r, c, :3] = cur
            continue
        avg, dev = _scalar_hlsl_neighborhood(current, r, c)
        prior_y = temporal_reference.to_space(np.clip(old[prow, pcol], 0.0, 65504.0))
        speed = min(float(np.linalg.norm(movement[r, c, :2])) / 8.0, 1.0)
        direction = prior_y - avg
        reach = temporal_reference.directional_limit(dev * (1.25 - 0.5 * speed), direction)
        box = avg + reach * direction
        rgb = np.clip([box[0] + box[1] - box[2], box[0] + box[2], box[0] - box[1] - box[2]], 0.0, 65504.0)
        alpha = 0.9 + (0.15 - 0.9) * speed
        out[r, c] = [*np.clip(cur + alpha * (rgb - cur), 0.0, 65504.0), alpha]
    return out


class TestL166CheckKaris(unittest.TestCase):
    def test_old_fragment_adapts_head_temporal_pixels_hlsl(self):
        hlsl_path = OPTICS_DIR / "temporal_pixels.hlsl"
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "negative.hlsl"
            check.old_fragment(hlsl_path, out_path)
            generated = out_path.read_text(encoding="utf-8")
            self.assertNotIn("float3 origin =", generated)
            self.assertNotIn("float3 centerColor;", generated)
            self.assertNotIn("- origin;", generated)
            self.assertNotIn("+ origin;", generated)
            self.assertIn("float3 compressed = compressYCoCg(toYCoCg(sampleColor));", generated)
            self.assertIn("float3 compressedMean = meanOffset;", generated)
            self.assertIn("invScale", generated)
            broken = Path(tmp) / "broken.hlsl"
            broken.write_text(generated, encoding="utf-8")
            with self.assertRaises(ValueError):
                check.old_fragment(broken, Path(tmp) / "should_fail.hlsl")

    def test_karis_gles_shader_replaces_stats_and_fails_fast(self):
        base_shader = temporal_reference.shader()
        patched = check.karis_gles_shader(base_shader)
        self.assertIn("compressYCoCg", patched)
        self.assertIn("tryCurrent", patched)
        self.assertIn("invScale", patched)
        self.assertNotIn("Center before squaring", patched)
        with self.assertRaises(ValueError):
            check.karis_gles_shader(patched)

    def test_karis_cpu_matches_hlsl_formula_and_eliminates_linear_drift(self):
        scenes = {
            "faint": check.faint([0.86, 0.859, 0.86]),
            "saturated": check.faint([0.91, 0.22, 0.38]),
            "motion": temporal_reference.moving_plate(),
            "whipPan": check.whip_pan(),
            "foregroundJump": check.foreground_jump(),
        }
        drifts = {}
        for name, scene in scenes.items():
            karis_out = check.karis_cpu(scene)
            hlsl_out = _scalar_hlsl_karis_cpu(scene)
            linear_out = temporal_reference.cpu(scene)
            self.assertLess(check.exact_error(karis_out, hlsl_out), 1e-12, f"{name} formula mismatch")
            span = max(1.0, float(np.max(np.abs(hlsl_out[:, :, :3]))))
            self.assertGreaterEqual(check.compute_psnr(karis_out[:, :, :3], hlsl_out[:, :, :3], span),
                                    check.PSNR_CPU_MIN_DB)
            self.assertGreaterEqual(check.compute_ssim(karis_out[:, :, :3], hlsl_out[:, :, :3], span),
                                    check.SSIM_CPU_MIN)
            drifts[name] = (check.exact_error(linear_out, hlsl_out),
                            check.compute_psnr(linear_out[:, :, :3], hlsl_out[:, :, :3], span))
        for name in ("motion", "whipPan", "foregroundJump"):
            max_err, linear_psnr = drifts[name]
            self.assertGreater(max_err, 0.002, f"{name} linear drift unexpectedly tiny")
            self.assertLess(linear_psnr, check.PSNR_CPU_MIN_DB, f"{name} linear PSNR unexpectedly >= 90 dB")

    def test_karis_finite_filtering_hdr_boundary_and_occlusion_controls(self):
        # NaN/Inf neighbor filtering & all-non-finite fallback
        rgb = np.full((5, 5, 3), 0.4, dtype=np.float64)
        rgb[2, 2] = [np.nan, 0.5, 0.5]
        rgb[1, 2] = [np.inf, 0.4, 0.4]
        avg, dev = check.karis_neighborhood(rgb)
        self.assertTrue(np.all(np.isfinite(avg)) and np.all(np.isfinite(dev)))
        all_nan = np.full((3, 3, 3), np.nan, dtype=np.float64)
        avg_nan, dev_nan = check.karis_neighborhood(all_nan)
        self.assertTrue(np.all(avg_nan == 0.0) and np.all(dev_nan == 0.0))

        # High-contrast HDR scene must not trigger linear clamping false positives
        old, present, vel, z, oldz, _ = check.whip_pan()
        hdr_present = present.astype(np.float64).copy()
        hdr_old = old.astype(np.float64).copy()
        hdr_present[18:28, 36:42] = [120.0, 24.0, 4.0]
        hdr_old[18:28, 10:16] = [120.0, 24.0, 4.0]
        hdr_out = check.karis_cpu((hdr_old, hdr_present, vel, z, oldz, None))[:, :, :3]
        self.assertEqual(check.clamping_violation_rate(hdr_out, hdr_present, vel[:, :, :2]), 0.0)

        # All standard scenes have 0.0 clamping violation and 100% occlusion detection
        for scene in (check.faint([0.86, 0.859, 0.86]), check.faint([0.91, 0.22, 0.38]),
                      temporal_reference.moving_plate(), check.whip_pan(), check.foreground_jump()):
            resolved = check.karis_cpu(scene)[:, :, :3]
            self.assertEqual(check.clamping_violation_rate(resolved, scene[1], scene[2][:, :, :2]), 0.0)
            controls = check.evaluate_negative_controls(check.karis_cpu, scene)
            if controls is not None:
                self.assertTrue(all(item["detected"] for item in controls.values()))

    def test_karis_gles_matches_karis_cpu_when_egl_available(self):
        os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
        os.environ.setdefault("LP_NUM_THREADS", "1")
        os.environ.setdefault("MESA_SHADER_CACHE_DISABLE", "true")
        try:
            ctx = egl32.Context()
        except Exception as exc:
            self.skipTest(f"EGL/GLES3 unavailable: {exc}")
        shader_src = check.karis_gles_shader(temporal_reference.shader())
        neg_shader = check.exact_replace(
            check.exact_replace(
                check.exact_replace(
                    shader_src,
                    "    if (tryCurrent(at, c)) { origin = compressYCoCg(toYCoCg(c)); }\n",
                    "",
                ),
                "            vec3 v = compressYCoCg(toYCoCg(s)) - origin;",
                "            vec3 v = compressYCoCg(toYCoCg(s));",
            ),
            "    vec3 cMean = meanOffset + origin;",
            "    vec3 cMean = meanOffset;",
        )
        scenes = {
            "faint": check.faint([0.86, 0.859, 0.86]),
            "saturated": check.faint([0.91, 0.22, 0.38]),
            "motion": temporal_reference.moving_plate(),
            "whipPan": check.whip_pan(),
            "foregroundJump": check.foreground_jump(),
        }
        with ctx:
            for name, scene in scenes.items():
                expected = check.karis_cpu(scene)
                h, w, _ = expected.shape
                textures = temporal_reference.inputs(scene)
                samples, _ = ctx.draw(contracts.VERTEX_ES, shader_src, textures, w, h, 1, 1)
                gles = samples[:, :, 0, :]
                self.assertLess(check.exact_error(gles, expected), check.PIXEL_LIMIT, f"{name} GLES vs CPU")
                span = max(1.0, float(np.max(np.abs(expected[:, :, :3]))))
                self.assertGreaterEqual(check.compute_psnr(gles[:, :, :3], expected[:, :, :3], span),
                                        check.PSNR_CPU_MIN_DB)
                self.assertGreaterEqual(check.compute_ssim(gles[:, :, :3], expected[:, :, :3], span),
                                        check.SSIM_CPU_MIN)
                self.assertEqual(check.clamping_violation_rate(gles[:, :, :3], scene[1], scene[2][:, :, :2]), 0.0)
                ang = check.angle(gles, expected, temporal_reference.to_space)
                self.assertLess(ang["maxDegrees"], check.ANGLE_LIMIT)
                self.assertGreater(ang["tested"], 0)
                if name == "faint":
                    neg_samples, _ = ctx.draw(contracts.VERTEX_ES, neg_shader, textures, w, h, 1, 1)
                    self.assertGreater(check.exact_error(neg_samples[:, :, 0, :], gles), check.PIXEL_LIMIT)


if __name__ == "__main__":
    unittest.main()
