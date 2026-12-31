"""【模块职责】用不等距球面和有钉扎的锐边证明面积归一余切 Taubin 不掩盖半径漂移。
【上游入口与下游输出】unittest 调真实 refine 滤波入口，核对二十轮、遍历尺度和均匀负对照。
【线程模型与不变量】完全合成；不改商业原件、不做事后缩放，运行期间固定稀疏算子与钉点。
【安全修改指南】保留非零改变与高频减弱，不能以空跑满足小漂移。
"""
import unittest

import numpy as np

from zenith.mesh.analytic import sphere
from zenith.mesh.cotangent import area_taubin, cotangent, smooth


def radius_drift(points):
    return abs(float(np.linalg.norm(points, axis=1).mean()) - 1.) * 100


class TaubinGeometry(unittest.TestCase):
    def test_nonuniform_twenty_pairs(self):
        for rows in (8, 9, 10, 11, 12):
            points, faces, _ = sphere(rows, 2 * rows, irregular=.62, azimuth_bias=.79)
            graph, degree, mass = cotangent(points, faces)
            pins = np.zeros(len(points), dtype=bool)
            output = area_taubin(points, graph, degree, mass, pins)
            self.assertLess(radius_drift(output), .05)
            self.assertGreater(float(np.linalg.norm(points - output)), 1.e-5)
            uniform = graph.copy()
            uniform.data[:] = 1.
            node_degree = np.asarray(uniform.sum(axis=1)).ravel()
            self.assertGreater(radius_drift(smooth(points, uniform, node_degree, pins, taubin=False)), 8.)

    def test_triangle_floor_and_pinning(self):
        points = np.asarray([(0., 0., 0.), (4., 0., 0.), (.2, .1, 0.)])
        faces = np.asarray([[0, 1, 2]])
        graph, degree, mass = cotangent(points, faces)
        self.assertEqual(float(graph[0, 1]), 1.e-4)
        pins = np.asarray([True, False, True])
        output = area_taubin(points, graph, degree, mass, pins)
        np.testing.assert_array_equal(output[pins], points[pins])
        with self.assertRaisesRegex(ValueError, "degenerate"):
            cotangent(points, np.asarray([[0, 1, 1]]))

    def test_finite_coordinates_can_overflow_cotangent_arithmetic(self):
        faces = np.asarray([[0, 1, 2]])
        coordinates = (
            [(0., 0., 0.), (1.e200, 1.e200, 0.), (1.e200, 1.e200, 1.e200)],
            [(0., 0., 0.), (1.e80, 0., 0.), (0., 1.e80, 0.)],
        )
        for points in coordinates:
            with self.subTest(points=points):
                with self.assertRaisesRegex(ValueError, "finite cotangent arithmetic"):
                    cotangent(np.asarray(points), faces)

    def test_removes_real_detail_without_post_scale(self):
        points, faces, _ = sphere(10, 20, azimuth_bias=1.)
        changes = .035 * (2 * (np.arange(len(points)) % 2) - 1)
        rough = points * (1 + changes[:, None])
        graph, degree, mass = cotangent(rough, faces)
        pins = np.zeros(len(points), dtype=bool)
        polished = area_taubin(rough, graph, degree, mass, pins)
        self.assertLess(float(np.linalg.norm(polished, axis=1).std()), .028)
        translated = 3 * rough + (8, -2, 5)
        graph, degree, mass = cotangent(translated, faces)
        scaled = area_taubin(translated, graph, degree, mass, pins)
        np.testing.assert_allclose(scaled, 3 * polished + (8, -2, 5), rtol=0, atol=2.e-14)


if __name__ == "__main__":
    unittest.main()
