"""【模块职责】回归验证 edt.py 中 phase_sample 负角取模回卷守卫与 parabola_row 有限整数输入校验。
【上游入口与下游输出】pytest 直接调用 zenith.mesh.edt.phase_sample 与 parabola_row 校验边界行为。
【线程模型与不变量】纯函数内存测试，不修改外部资源；非法输入必抛 ValueError，极小负角必平滑回卷至 frames[0]。
【安全修改指南（供人类与轻量 AI 阅读）】新增边界用例时保持对极小负角、360 边界与 NaN/Inf 污染的负对照覆盖。
"""

import math
import unittest

import numpy as np

from zenith.mesh.edt import parabola_row, phase_sample


class EdtGuardTests(unittest.TestCase):
    def test_phase_sample_tiny_negative_and_full_turn_wrap_to_frame_zero(self):
        boundary_degrees = (
            -1e-15,
            -1e-16,
            -1e-300,
            -2.842170943040401e-14,
            -0.0,
            360.0,
        )
        for frame_count in (2, 16, 24, 32):
            frames = np.arange(frame_count * 4, dtype=np.float64).reshape(frame_count, 2, 2)
            for degrees in boundary_degrees:
                with self.subTest(frame_count=frame_count, degrees=degrees):
                    actual = phase_sample(frames, degrees)
                    np.testing.assert_array_equal(actual, frames[0])

    def test_phase_sample_below_360_ulp_and_invalid_inputs(self):
        frames = np.arange(24 * 4, dtype=np.float64).reshape(24, 2, 2)
        near_full = math.nextafter(360.0, 0.0)
        sampled = phase_sample(frames, near_full)
        np.testing.assert_allclose(sampled, frames[0], atol=1e-10)

        for invalid in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                phase_sample(frames, invalid)
        with self.assertRaises(ValueError):
            phase_sample(frames[:1], 0.0)

    def test_parabola_row_rejects_nan_and_non_integer_values(self):
        invalid_rows = (
            [0, float("nan")],
            [float("nan")],
            [0, float("inf")],
            [0, float("-inf")],
            [0, True],
            [0, np.bool_(True)],
            [0, 1.5],
        )
        for row in invalid_rows:
            with self.subTest(row=row):
                with self.assertRaises(ValueError):
                    parabola_row(row)

    def test_parabola_row_accepts_int_and_numpy_integer_rows(self):
        self.assertEqual(parabola_row([-1, 0, -1, -1]), [1, 0, 1, 4])
        self.assertEqual(parabola_row([np.int32(-1), np.int32(0), np.int32(-1)]), [1, 0, 1])
        self.assertEqual(parabola_row([-1, -1]), [-1, -1])


if __name__ == "__main__":
    unittest.main()
