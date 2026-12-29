"""【模块职责】对面部精确距离变换的锐边、稀疏点及空集约束作全像素验证。
【上游入口与下游输出】unittest 对比生产 signed/atlas 与暴力全图整数平方距离真值。
【线程模型与不变量】只用原创掩码；行、列与反向步长不更改距离；拒绝未定义空边界。
【安全修改指南】不能把编解码量化或商业美术阶段误算成原始像素距离。
"""
import unittest

import numpy as np

from zenith.mesh.edt import axis_pass, phase_sample, signed, squared
from zenith.mesh.face import bake
from zenith_mesh_oracle import brute_squared


def expected(mask):
    nearest_inside = brute_squared(mask)
    nearest_outside = brute_squared(~mask)
    return np.where(mask, np.sqrt(nearest_outside), -np.sqrt(nearest_inside))


class RowOnlyArray(np.ndarray):
    def tolist(self):
        if self.ndim > 1:
            raise AssertionError("axis pass materialized an entire frame as Python objects")
        return super().tolist()


class ExactDistance(unittest.TestCase):
    def test_mask_solid_sharp_sparse_and_reflected(self):
        vertical, horizontal = np.indices((31, 43))
        sharp = ((horizontal > 14) & (vertical >= 7)) | ((horizontal > 31) & (vertical >= 2))
        sparse = np.zeros((33, 41), dtype=bool)
        sparse[0, -1] = True
        for mask in (sharp, sharp[::-1], ~sharp.T, sparse, ~sparse):
            with self.subTest(shape=mask.shape, sites=int(mask.sum())):
                np.testing.assert_array_equal(squared(mask), brute_squared(mask))
                np.testing.assert_array_equal(signed(mask), expected(mask))
        self.assertEqual(squared(sparse)[-1, 0], 32 ** 2 + 40 ** 2)

    def test_entire_original_authored_direction_cycle(self):
        _, masks, actual = bake(32)
        for mask, field in zip(masks, actual, strict=True):
            np.testing.assert_array_equal(field, expected(mask))

    def test_axis_uses_row_sized_conversion(self):
        seed = np.asarray([[-1, 0, -1, -1], [-1, -1, -1, -1]], dtype=np.int32).view(RowOnlyArray)
        np.testing.assert_array_equal(axis_pass(seed), [[1, 0, 1, 4], [-1, -1, -1, -1]])

    def test_phase_sample_tiny_negative_rounds_at_cycle_boundary(self):
        for count in range(16, 33):
            frames = np.arange(count * 6, dtype=np.float64).reshape(count, 2, 3)
            for tiny in (-1e-18, -np.spacing(360.0) / 4, np.nextafter(0., -1.)):
                with self.subTest(count=count, tiny=tiny):
                    np.testing.assert_array_equal(phase_sample(frames, tiny), frames[0])
            np.testing.assert_array_equal(phase_sample(frames, 90), phase_sample(frames, 450))
            np.testing.assert_array_equal(phase_sample(frames, -1), phase_sample(frames, 359))

    def test_empty_classes_reject_without_finite_sentinel(self):
        for mask in (np.zeros((5, 7), dtype=bool), np.ones((5, 7), dtype=bool)):
            with self.assertRaises(ValueError):
                signed(mask)
        empty = np.zeros((1, 55), dtype=bool)
        with self.assertRaises(ValueError):
            squared(empty)
        np.testing.assert_array_equal(axis_pass(np.full((3, 7), -1, dtype=np.int32)),
                                      np.full((3, 7), -1, dtype=np.int32))


if __name__ == "__main__":
    unittest.main()
