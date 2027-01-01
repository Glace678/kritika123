"""【模块职责】验证 zenith.mesh.tangent 的尺度归一化、相对手性守卫、极端坐标防溢出与面索引边界校验。
【上游入口与下游输出】直接调用 tangent_sources 与 bake；覆盖多尺度旋转镜像接缝、微尺度与极大坐标及非法面索引。
【线程模型与不变量】纯内存合成夹具，不依赖私有资产；全流程禁止 RuntimeWarning 与 NaN 静默泄漏。
【安全修改指南（供人类与轻量 AI 阅读）】运行 pytest zenith/mesh/test_l163_tangent_tbn.py zenith/mesh/test_l163_tangent_scale_overflow.py -q 复验。
"""

import sys
import unittest
import warnings
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from zenith.mesh.oct import degrees, encode, unit
from zenith.mesh.tangent import bake, tangent_sources


def _make_surface(positions, faces, normals, uv):
    return SimpleNamespace(
        positions=np.asarray(positions, dtype=np.float64),
        faces=np.asarray(faces, dtype=np.int64),
        normals=np.asarray(normals, dtype=np.float64),
        uv=np.asarray(uv, dtype=np.float64),
    )


def _rotation_z(angle_rad):
    c, s = np.cos(angle_rad), np.sin(angle_rad)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


class TestTangentScaleAndOverflowGuards(unittest.TestCase):
    def test_rotated_mirrored_uv_seam_rejected_consistently_across_scales(self):
        base_positions = np.array([
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [5.0, 0.0, 0.0],
            [6.0, 0.0, 0.0],
            [5.0, 1.0, 0.0],
            [5.0, -1.0, 0.0],
        ], dtype=np.float64)
        faces = np.array([[0, 1, 2], [3, 4, 5], [3, 6, 4]], dtype=np.int64)
        uv = np.array([
            [0.0, 0.0], [1.0, 0.0], [0.0, 1.0],
            [0.0, 0.0], [1.0, 0.0], [0.0, 1.0], [0.0, 1.0],
        ], dtype=np.float64)
        rot = _rotation_z(0.7)
        rotated = base_positions @ rot.T
        normals = np.tile(np.array([0.0, 0.0, 1.0]), (7, 1))
        object_codes = encode(np.tile(np.array([0.3, -0.4, 0.85]), (7, 1)))

        for scale in (1.0, 100.0, 1000.0):
            with self.subTest(scale=scale):
                surface = _make_surface(rotated * scale, faces, normals, uv)
                with warnings.catch_warnings():
                    warnings.simplefilter("error", RuntimeWarning)
                    codes, tangents4, report = bake(surface, object_codes)
                self.assertEqual(report["verticesMeasured"], 5)
                self.assertEqual(report["failedBasisVertices"], 2)
                self.assertEqual(report["leftHandedMeasured"], 1)
                self.assertLessEqual(report["tbnOrthogonalityError"], 1e-12)
                self.assertLess(report["maxReconstructionDegrees"], 0.05)
                self.assertTrue(np.isfinite(tangents4).all())
                for seam_vid in (3, 4):
                    self.assertTrue(np.array_equal(codes[seam_vid], np.array([-32768, -32768], dtype="<i2")))
                    self.assertTrue(np.array_equal(tangents4[seam_vid], np.zeros(4, dtype=np.float64)))

    def test_small_scale_5e_minus_7_triangle_passes_bake(self):
        scale = 5e-7
        positions = np.array([
            [0.0, 0.0, 0.0],
            [scale, 0.0, 0.0],
            [0.0, scale, 0.0],
        ], dtype=np.float64)
        faces = np.array([[0, 1, 2]], dtype=np.int64)
        normals = np.tile(np.array([0.0, 0.0, 1.0]), (3, 1))
        uv = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float64)
        surface = _make_surface(positions, faces, normals, uv)
        object_codes = encode(np.tile(np.array([0.2, 0.3, 0.9]), (3, 1)))

        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            codes, tangents4, report = bake(surface, object_codes)

        self.assertEqual(report["verticesMeasured"], 3)
        self.assertEqual(report["failedBasisVertices"], 0)
        self.assertEqual(report["uvDegenerateFaces"], 0)
        self.assertLessEqual(report["tbnOrthogonalityError"], 1e-12)
        self.assertLess(report["maxReconstructionDegrees"], 0.05)
        self.assertTrue(np.all(codes != -32768))
        self.assertTrue(np.isfinite(tangents4).all())
        for vid in range(3):
            self.assertLess(float(degrees(tangents4[vid, :3], np.array([1.0, 0.0, 0.0]))), 1e-9)
            self.assertEqual(tangents4[vid, 3], 1.0)

    def test_extreme_1e160_coordinates_produce_no_nan_or_warning(self):
        scale = 1e160
        positions = np.array([
            [0.0, 0.0, 0.0],
            [scale, 0.0, 0.0],
            [0.0, scale, 0.0],
        ], dtype=np.float64)
        faces = np.array([[0, 1, 2]], dtype=np.int64)
        normals = np.tile(np.array([0.0, 0.0, 1.0]), (3, 1))
        uv = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float64)
        surface = _make_surface(positions, faces, normals, uv)
        object_codes = encode(np.tile(np.array([0.25, -0.35, 0.9]), (3, 1)))

        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            tangents, binormals, good = tangent_sources(positions, faces, uv)
            codes, tangents4, report = bake(surface, object_codes)

        self.assertTrue(np.isfinite(tangents).all())
        self.assertTrue(np.isfinite(binormals).all())
        self.assertTrue(np.all(good))
        self.assertTrue(np.isfinite(tangents4).all())
        self.assertEqual(report["verticesMeasured"], 3)
        self.assertEqual(report["failedBasisVertices"], 0)
        self.assertLessEqual(report["tbnOrthogonalityError"], 1e-12)
        self.assertLess(report["maxReconstructionDegrees"], 0.05)
        self.assertTrue(np.all(codes != -32768))

    def test_extreme_1e308_opposite_coordinates_no_nan_or_warning(self):
        positions = np.array([
            [-1e308, 0.0, 0.0],
            [1e308, 0.0, 0.0],
            [0.0, 1e308, 0.0],
        ], dtype=np.float64)
        faces = np.array([[0, 1, 2]], dtype=np.int64)
        normals = np.tile(np.array([0.0, 0.0, 1.0]), (3, 1))
        uv = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float64)
        surface = _make_surface(positions, faces, normals, uv)
        object_codes = encode(np.tile(np.array([0.2, 0.3, 0.9]), (3, 1)))

        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            _, tangents4, report = bake(surface, object_codes)

        self.assertTrue(np.isfinite(tangents4).all())
        self.assertEqual(report["verticesMeasured"], 3)
        self.assertLessEqual(report["tbnOrthogonalityError"], 1e-12)

    def test_invalid_faces_and_shapes_raise_value_error(self):
        positions = np.array([
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
        ], dtype=np.float64)
        uv = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float64)
        valid_faces = np.array([[0, 1, 2]], dtype=np.int64)

        bad_faces_cases = [
            np.array([[0, 1, 3]], dtype=np.int64),
            np.array([[-1, 1, 2]], dtype=np.int64),
            np.zeros((0, 3), dtype=np.int64),
            np.array([[0, 1]], dtype=np.int64),
            np.array([[0.0, 1.0, 2.0]], dtype=np.float64),
            np.array([[True, False, True]], dtype=bool),
        ]
        for bad_faces in bad_faces_cases:
            with self.subTest(bad_faces=bad_faces), self.assertRaises(ValueError):
                tangent_sources(positions, bad_faces, uv)

        with self.assertRaises(ValueError):
            tangent_sources(positions[:, :2], valid_faces, uv)
        with self.assertRaises(ValueError):
            tangent_sources(positions, valid_faces, uv[:2])
        with self.assertRaises(ValueError):
            tangent_sources(positions, valid_faces, uv[:, :1])

    def test_zero_span_coincident_points_handled_without_division_by_zero(self):
        positions = np.tile(np.array([42.0, -7.0, 3.5]), (3, 1))
        faces = np.array([[0, 1, 2]], dtype=np.int64)
        normals = np.tile(np.array([0.0, 0.0, 1.0]), (3, 1))
        uv = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float64)
        surface = _make_surface(positions, faces, normals, uv)
        object_codes = encode(normals)

        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            tangents, binormals, good = tangent_sources(positions, faces, uv)
            self.assertTrue(np.array_equal(tangents, np.zeros_like(positions)))
            self.assertTrue(np.array_equal(binormals, np.zeros_like(positions)))
            self.assertTrue(np.array_equal(good, np.zeros(1, dtype=bool)))
            with self.assertRaisesRegex(ValueError, "No valid UV orientation"):
                bake(surface, object_codes)

    def test_mixed_degenerate_and_valid_faces_preserve_standard_mesh_tbn(self):
        positions = np.array([
            [0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [1.0, 1.0, 0.0],
            [2.0, 0.0, 0.0], [2.0, 0.0, 0.0], [2.0, 0.0, 0.0],
            [4.0, 0.0, 0.0], [5.0, 0.0, 0.0], [4.0, 1.0, 0.0],
        ], dtype=np.float64)
        faces = np.array([
            [0, 1, 2],
            [1, 3, 2],
            [4, 5, 6],
            [7, 8, 9],
        ], dtype=np.int64)
        normals = np.tile(np.array([0.0, 0.0, 1.0]), (10, 1))
        uv = np.array([
            [0.0, 0.0], [1.0, 0.0], [0.0, 1.0], [1.0, 1.0],
            [0.0, 0.0], [1.0, 0.0], [0.0, 1.0],
            [0.0, 0.0], [1.0, 0.0], [0.0, -1.0],
        ], dtype=np.float64)
        surface = _make_surface(positions, faces, normals, uv)
        directions = unit(np.array([
            [0.2, 0.3, 0.9], [-0.3, 0.2, 0.9], [0.1, -0.4, 0.9], [0.4, 0.1, 0.9],
            [0.0, 0.0, 1.0], [0.0, 0.0, 1.0], [0.0, 0.0, 1.0],
            [-0.2, -0.3, 0.9], [0.3, -0.2, 0.9], [-0.1, 0.4, 0.9],
        ], dtype=np.float64))

        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            codes, tangents4, report = bake(surface, encode(directions))

        self.assertEqual(report["uvDegenerateFaces"], 1)
        self.assertEqual(report["verticesMeasured"], 7)
        self.assertEqual(report["failedBasisVertices"], 3)
        self.assertEqual(report["leftHandedMeasured"], 3)
        self.assertLessEqual(report["tbnOrthogonalityError"], 1e-12)
        self.assertLess(report["maxReconstructionDegrees"], 0.05)
        self.assertTrue(np.isfinite(tangents4).all())
        for bad_vid in (4, 5, 6):
            self.assertTrue(np.array_equal(codes[bad_vid], np.array([-32768, -32768], dtype="<i2")))
            self.assertTrue(np.array_equal(tangents4[bad_vid], np.zeros(4, dtype=np.float64)))


if __name__ == "__main__":
    unittest.main()
