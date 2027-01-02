"""【模块职责】回归验证 zenith/mesh/volume.py 中 fair() 的 reference 规范化及大尺度溢出降级守卫。
【上游入口与下游输出】pytest 直接调用 zenith.mesh.volume.fair 校验序列入参、float32 量化漂移与世界体积还原边界。
【线程模型与不变量】纯内存闭合网格测试，不改动外部资产；常规尺度输出与原版数值一致，极端大尺度无 NaN/OverflowError。
【安全修改指南（供人类与轻量 AI 阅读）】新增用例时保留列表入参、1e40 float32 溢出、1e110 立方溢出及常规尺度数值对照。
"""

import math
import unittest
import warnings

import numpy as np

from zenith.mesh.analytic import sphere
from zenith.mesh.cotangent import cotangent
from zenith.mesh.volume import closed_domain, fair, volume


def _sphere_fixture(scale=1.0):
    unit_vertices, faces, _ = sphere(8, 16)
    adjacency, degree, _ = cotangent(unit_vertices, faces)
    pins = np.zeros(len(unit_vertices), dtype=bool)
    pins[[np.argmin(unit_vertices[:, 2]), np.argmax(unit_vertices[:, 2])]] = True
    return unit_vertices * scale, faces, adjacency, degree, pins


class VolumeFairGuardTests(unittest.TestCase):
    def test_fair_accepts_python_list_reference(self):
        vertices, faces, adjacency, degree, pins = _sphere_fixture(1.0)
        expected, expected_report = fair(vertices, vertices, faces, adjacency, degree, pins, rounds=5)
        actual, actual_report = fair(
            vertices.tolist(), vertices.tolist(), faces, adjacency, degree, pins.tolist(), rounds=5
        )
        np.testing.assert_array_equal(actual, expected)
        self.assertEqual(actual_report, expected_report)

    def test_fair_large_scale_1e40_degrades_float32_drift_to_none(self):
        vertices, faces, adjacency, degree, pins = _sphere_fixture(1e40)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            smoothed, report = fair(vertices, vertices, faces, adjacency, degree, pins, rounds=5)

        self.assertTrue(np.isfinite(smoothed).all())
        np.testing.assert_array_equal(smoothed[pins], vertices[pins])
        self.assertIsNone(report["relativeFloat32SignedVolumeDrift"])
        world_vol = report["targetSignedVolumeSourceUnitsCubed"]
        self.assertIsInstance(world_vol, float)
        self.assertTrue(math.isfinite(world_vol))
        self.assertEqual(caught, [])

    def test_fair_extreme_scale_1e110_avoids_overflow_error(self):
        vertices, faces, adjacency, degree, pins = _sphere_fixture(1e110)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            smoothed, report = fair(vertices, vertices, faces, adjacency, degree, pins, rounds=5)

        self.assertTrue(np.isfinite(smoothed).all())
        np.testing.assert_array_equal(smoothed[pins], vertices[pins])
        self.assertIsNone(report["relativeFloat32SignedVolumeDrift"])
        self.assertIsNone(report["targetSignedVolumeSourceUnitsCubed"])
        self.assertEqual(caught, [])

    def test_fair_normal_scale_diagnostics_match_reference_formula(self):
        vertices, faces, adjacency, degree, pins = _sphere_fixture(1.0)
        domain = closed_domain(vertices, faces)
        smoothed, report = fair(vertices, vertices, faces, adjacency, degree, pins, rounds=5)

        self.assertTrue(np.isfinite(smoothed).all())
        np.testing.assert_array_equal(smoothed[pins], vertices[pins])
        self.assertEqual(report["pinnedChanged"], 0)
        self.assertEqual(len(report["perRound"]), 5)

        quantized = domain.normalize(smoothed.astype(np.float32).astype(np.float64))
        expected_drift = volume(quantized, domain.faces) / domain.target - 1.0
        expected_world_volume = domain.target * domain.scale**3

        self.assertEqual(report["relativeFloat32SignedVolumeDrift"], expected_drift)
        self.assertEqual(report["targetSignedVolumeSourceUnitsCubed"], expected_world_volume)
        self.assertTrue(math.isfinite(report["relativeFloat32SignedVolumeDrift"]))
        self.assertTrue(math.isfinite(report["targetSignedVolumeSourceUnitsCubed"]))

        normalized_out = domain.normalize(smoothed)
        rel_vol_error = abs(volume(normalized_out, domain.faces) / domain.target - 1.0)
        self.assertLessEqual(rel_vol_error, 2e-10)


if __name__ == "__main__":
    unittest.main()
