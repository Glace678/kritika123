"""【模块职责】锁定轮廓像素边关系、对角格分离和环的普通闭合行为。
【上游入口与下游输出】直接调用自有 marching-squares 与指标入口；使用内存二值图。
【线程模型与不变量】边和环的输出顺序固定，对角触点不合并成一条线。
【安全修改指南】不得通过改变像素尺度、重复路径或轮廓定义来减小原计时。
"""
import unittest

import numpy as np
from zenith_mesh_contour import line_segments, metrics, rings


class ContourTests(unittest.TestCase):
    def test_diagonal_pixels_remain_two_closed_rings(self):
        for mask in (np.eye(2, dtype=bool), np.fliplr(np.eye(2, dtype=bool))):
            graph = line_segments(mask)
            self.assertTrue(all(len(links) == 2 for links in graph.values()))
            loops = rings(graph)
            self.assertEqual(len(loops), 2)
            for loop in loops:
                self.assertTrue(np.array_equal(loop[0], loop[-1]))
                self.assertEqual(len(loop), 5)

    def test_rectangle_inner_hole_and_exact_pixel_count(self):
        mask = np.ones((32, 48), dtype=bool)
        mask[8:24, 16:32] = False
        loops = rings(line_segments(mask))
        self.assertEqual(len(loops), 2)
        self.assertTrue(all(np.array_equal(loop[0], loop[-1]) for loop in loops))
        report = metrics(mask)
        self.assertEqual(report["pixels"], 1280)
        self.assertEqual(report["loops"], 2)
        self.assertGreater(report["samples"], 0)


if __name__ == "__main__":
    unittest.main()
