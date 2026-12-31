# 【模块职责】验证 p18_accessible_colour 的 IEC 61966-2-1 精度、WCAG 对比度与严格输入守卫。
# 【上下游】直接导入 tools.common.p18_accessible_colour，供单测与回归门禁验证；不改动渲染产物。
# 【不变量】合法 [0,1] 有限浮点计算误差 < 1e-6；缺失 numpy 时显式跳过并报告缺口，不伪造通过。
# 【验证】有 numpy 环境运行 pytest/python3 全部通过；无 numpy 环境明确报告 skipped 原因。
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import numpy as np
    from tools.common import p18_accessible_colour as colour
except ModuleNotFoundError as exc:
    if exc.name == "numpy":
        np = None
        colour = None
    else:
        raise

SKIP_REASON = "numpy 未安装，跳过 p18_accessible_colour 数值精度与输入守卫测试（不伪造通过）"

# 7 组 WCAG 2.x / IEC 61966-2-1 sRGB -> 线性光参考向量 (srgb_val, expected_linear)
WCAG_LINEAR_VECTORS = (
    (0.0, 0.0),
    (0.04045, 0.04045 / 12.92),
    (0.04046, ((0.04046 + 0.055) / 1.055) ** 2.4),
    (0.25, ((0.25 + 0.055) / 1.055) ** 2.4),
    (0.5, ((0.5 + 0.055) / 1.055) ** 2.4),
    (0.75, ((0.75 + 0.055) / 1.055) ** 2.4),
    (1.0, 1.0),
)


@unittest.skipIf(np is None, SKIP_REASON)
class TestP18AccessibleColourGuard(unittest.TestCase):
    def test_wcag_reference_vectors_precision(self):
        for s_val, expected in WCAG_LINEAR_VECTORS:
            got_lin = float(colour.linear(s_val))
            self.assertLess(abs(got_lin - expected), 1e-6, (s_val, got_lin, expected))
            got_srgb = float(colour.srgb(got_lin))
            self.assertLess(abs(got_srgb - s_val), 1e-6, (s_val, got_srgb))
        red_lab = colour.lab([1.0, 0.0, 0.0])
        ref_lab = np.array([0.62795536, 0.22486306, 0.12584630])
        self.assertLess(float(np.max(np.abs(red_lab - ref_lab))), 1e-7)

    def test_contrast_black_white_and_symmetry(self):
        bw = colour.contrast([0.0, 0.0, 0.0], [1.0, 1.0, 1.0])
        wb = colour.contrast([1.0, 1.0, 1.0], [0.0, 0.0, 0.0])
        self.assertAlmostEqual(bw, 21.0, places=9)
        self.assertAlmostEqual(wb, 21.0, places=9)
        a = [0.18, 0.41, 0.27]
        b = [0.87, 0.85, 0.73]
        c_ab = colour.contrast(a, b)
        c_ba = colour.contrast(b, a)
        self.assertEqual(c_ab, c_ba)
        self.assertGreaterEqual(c_ab, 1.0)
        self.assertLessEqual(c_ab, 21.0)

    def test_linear_and_srgb_reject_out_of_range_and_non_finite(self):
        bad_inputs = (
            [-0.01, 0.5, 0.5],
            [0.5, 1.01, 0.5],
            [255.0, 128.0, 0.0],
            [float("nan"), 0.2, 0.3],
            [float("inf"), 0.2, 0.3],
            [float("-inf"), 0.2, 0.3],
        )
        for bad in bad_inputs:
            with self.assertRaises(ValueError, msg=f"linear({bad})"):
                colour.linear(bad)
            with self.assertRaises(ValueError, msg=f"srgb({bad})"):
                colour.srgb(bad)

    def test_lab_and_unlab_guards(self):
        for bad in ([-0.1, 0.0, 0.0], [1.1, 0.0, 0.0], [255, 0, 0], [np.nan, 0.0, 0.0], [np.inf, 0.0, 0.0]):
            with self.assertRaises(ValueError, msg=f"lab({bad})"):
                colour.lab(bad)
        for bad_lab in ([np.nan, 0.0, 0.0], [0.5, np.inf, 0.0], [0.5, 0.0, -np.inf]):
            with self.assertRaises(ValueError, msg=f"unlab({bad_lab})"):
                colour.unlab(bad_lab)

    def test_perceived_mode_and_rgb_guards(self):
        valid_rgb = [0.2, 0.4, 0.6]
        for bad_mode in (-1, -4, 4, 99, True, False, 1.5, "1"):
            with self.assertRaises(ValueError, msg=f"mode={bad_mode!r}"):
                colour.perceived(valid_rgb, bad_mode)
        for bad_rgb in ([-0.05, 0.2, 0.3], [0.2, 1.2, 0.3], [np.nan, 0.2, 0.3], [np.inf, 0.2, 0.3]):
            with self.assertRaises(ValueError, msg=f"perceived({bad_rgb})"):
                colour.perceived(bad_rgb, 1)

    def test_contrast_prevents_zero_division_and_nan_asymmetry(self):
        zero_div_rgb = [-0.05, -0.05, -0.05]
        with self.assertRaises(ValueError):
            colour.contrast(zero_div_rgb, zero_div_rgb)
        with self.assertRaises(ValueError):
            colour.contrast([0.5, 0.5, 0.5], [np.nan, 0.5, 0.5])
        with self.assertRaises(ValueError):
            colour.contrast([np.nan, 0.5, 0.5], [0.5, 0.5, 0.5])
        with self.assertRaises(ValueError):
            colour.contrast([255.0, 255.0, 255.0], [0.0, 0.0, 0.0])
        with self.assertRaises(ValueError):
            colour.contrast([np.inf, 0.0, 0.0], [0.0, 0.0, 0.0])

    def test_corrected_guards_and_valid_pipeline(self):
        rgb = np.array([[[0.57, 0.22, 0.16], [0.18, 0.41, 0.27]]])
        tag = np.zeros((1, 2, 4), dtype=float)
        tag[0, 0] = [1.0, 1.0, 0.0, 0.0]
        tag[0, 1] = [1.0, 2.0, 1.0, 0.0]
        for mode in (0, 1, 2, 3):
            out = colour.corrected(rgb, tag, mode, 1.0)
            self.assertEqual(out.shape, rgb.shape)
            self.assertTrue(np.isfinite(out).all())
            self.assertTrue(np.all((out >= 0.0) & (out <= 1.0)))
        with self.assertRaises(ValueError):
            colour.corrected(rgb, tag, -1, 0.0)
        with self.assertRaises(ValueError):
            colour.corrected(rgb, tag, True, 0.5)
        with self.assertRaises(ValueError):
            colour.corrected(rgb, tag, 1, 1.5)
        with self.assertRaises(ValueError):
            colour.corrected(rgb, tag, 0, float("nan"))
        bad_tag = tag.copy()
        bad_tag[0, 0, 0] = float("nan")
        with self.assertRaises(ValueError):
            colour.corrected(rgb, bad_tag, 0, 0.0)
        with self.assertRaises(ValueError):
            colour.corrected(np.array([[[255.0, 0.0, 0.0]]]), tag[:, :1, :], 1, 1.0)

    def test_protected_guards_and_valid_step(self):
        cand = np.array([0.9, 0.9, 0.9])
        prev = np.array([0.18, 0.18, 0.18])
        out = colour.protected(cand, prev, 1 / 60)
        self.assertTrue(np.isfinite(out).all())
        self.assertTrue(np.all((out >= 0.0) & (out <= 1.0)))
        for bad_call in (
            ([-0.1, 0.2, 0.2], prev, 1 / 60, 0.36),
            (cand, [1.2, 0.2, 0.2], 1 / 60, 0.36),
            ([np.nan, 0.2, 0.2], prev, 1 / 60, 0.36),
            (cand, prev, -0.01, 0.36),
            (cand, prev, float("nan"), 0.36),
            (cand, prev, float("inf"), 0.36),
            (cand, prev, 1 / 60, -0.1),
            (cand, prev, 1 / 60, float("nan")),
            (cand, prev, 1 / 60, float("inf")),
        ):
            with self.assertRaises(ValueError, msg=f"protected{bad_call}"):
                colour.protected(*bad_call)


if __name__ == "__main__":
    unittest.main(verbosity=2)
