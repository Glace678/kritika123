"""【模块职责】验证 zenith.mesh.tangent 在近退化 UV、平行法线切线与非有限输入下的数值稳定性与正交性。
【上游入口与下游输出】直接测试 tangent_sources 与 bake；验证 TBN 正交误差、重建角误差、手性与失败顶点分类。
【线程模型与不变量】纯内存合成几何夹具，不依赖私有网格资产；覆盖右/左手正常 UV 岛回归与对抗用例。
【安全修改指南（供人类与轻量 AI 阅读）】运行 python3 -m unittest zenith/mesh/test_l163_tangent_tbn.py 复验。
"""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from zenith.mesh.oct import degrees, encode, outline, unit
from zenith.mesh.tangent import bake, tangent_sources


def make_surface(positions, faces, normals, uv):
    return SimpleNamespace(
        positions=np.asarray(positions, dtype=np.float64),
        faces=np.asarray(faces, dtype=np.int64),
        normals=np.asarray(normals, dtype=np.float64),
        uv=np.asarray(uv, dtype=np.float64),
    )


class TestTangentTbnStability(unittest.TestCase):
    def test_near_collinear_uv_does_not_hijack_shared_vertex(self):
        # Face 0: normal right-handed triangle in XY plane, tangent along +X, handedness +1.
        # Face 1: shares edge (0, 1) with near-collinear UV (|det| = 2e-12) pointing orthogonally.
        positions = np.array([
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [1.0, -1.0, 0.0],
        ], dtype=np.float64)
        faces = np.array([
            [0, 1, 2],
            [0, 3, 1],
        ], dtype=np.int64)
        normals = np.tile(np.array([0.0, 0.0, 1.0]), (4, 1))
        uv = np.array([
            [0.0, 0.0],
            [1.0, 0.0],
            [0.0, 1.0],
            [1.0, 2e-12],
        ], dtype=np.float64)
        surface = make_surface(positions, faces, normals, uv)
        object_codes, _ = outline(surface.positions, surface.faces, surface.normals)
        codes, tangents4, report = bake(surface, object_codes)

        self.assertEqual(report["uvDegenerateFaces"], 1)
        self.assertEqual(report["verticesMeasured"], 3)
        self.assertEqual(report["failedBasisVertices"], 1)
        self.assertLessEqual(report["tbnOrthogonalityError"], 1e-12)
        self.assertLess(report["maxReconstructionDegrees"], 0.05)

        expected_t = np.array([1.0, 0.0, 0.0])
        for vid in (0, 1, 2):
            angle_deg = float(degrees(tangents4[vid, :3], expected_t))
            self.assertLess(angle_deg, 0.1)
            self.assertEqual(tangents4[vid, 3], 1.0)
        self.assertTrue(np.array_equal(codes[3], np.array([-32768, -32768], dtype="<i2")))
        self.assertTrue(np.isfinite(tangents4).all())

    def test_small_area_near_degenerate_uv_above_threshold_is_bounded(self):
        # Face 1 has |det| = 2e-8 (passes relative threshold 1e-8) but tiny 3D area 1e-4.
        # Under area-weighted unit face tangents, Face 1 cannot hijack shared vertex 0 or 1.
        positions = np.array([
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, -1e-4, 0.0],
        ], dtype=np.float64)
        faces = np.array([
            [0, 1, 2],
            [0, 3, 1],
        ], dtype=np.int64)
        normals = np.tile(np.array([0.0, 0.0, 1.0]), (4, 1))
        uv = np.array([
            [0.0, 0.0],
            [1.0, 0.0],
            [0.0, 1.0],
            [1.0, -2e-8],
        ], dtype=np.float64)
        surface = make_surface(positions, faces, normals, uv)
        object_codes = encode(np.tile(np.array([0.2, 0.3, 0.9]), (4, 1)))
        _, tangents4, report = bake(surface, object_codes)

        expected_t = np.array([1.0, 0.0, 0.0])
        for vid in (0, 1, 2):
            angle_deg = float(degrees(tangents4[vid, :3], expected_t))
            self.assertLess(angle_deg, 0.1)
            self.assertEqual(tangents4[vid, 3], 1.0)
        self.assertLessEqual(report["tbnOrthogonalityError"], 1e-12)
        self.assertLess(report["maxReconstructionDegrees"], 0.05)

    def test_cm_scale_parallel_tangent_classified_as_failed_and_tbn_orthogonal(self):
        # Centimeter-scale mesh (100x). Island A (0,1,2) is valid; Island B (3,4,5) has
        # tangent along +X parallel to vertex normals -> classified as failedBasisVertices.
        positions = np.array([
            [0.0, 0.0, 0.0], [100.0, 0.0, 0.0], [0.0, 100.0, 0.0],
            [300.0, 0.0, 0.0], [400.0, 0.0, 0.0], [300.0, 0.0, 100.0],
        ], dtype=np.float64)
        faces = np.array([[0, 1, 2], [3, 4, 5]], dtype=np.int64)
        normals = np.array([
            [0.0, 0.0, 1.0], [0.0, 0.0, 1.0], [0.0, 0.0, 1.0],
            [1.0, 1e-13, 0.0], [1.0, -1e-13, 0.0], [1.0, 0.0, 1e-13],
        ], dtype=np.float64)
        uv = np.array([
            [0.0, 0.0], [1.0, 0.0], [0.0, 1.0],
            [0.0, 0.0], [1.0, 0.0], [0.0, 1.0],
        ], dtype=np.float64)
        surface = make_surface(positions, faces, normals, uv)
        directions = unit(np.array([
            [0.3, 0.4, 0.85], [-0.2, 0.5, 0.84], [0.1, -0.3, 0.94],
            [0.6, 0.5, 0.6], [0.6, 0.5, 0.6], [0.6, 0.5, 0.6],
        ], dtype=np.float64))
        codes, tangents4, report = bake(surface, encode(directions))

        self.assertEqual(report["verticesMeasured"], 3)
        self.assertEqual(report["failedBasisVertices"], 3)
        self.assertLessEqual(report["tbnOrthogonalityError"], 1e-5)
        self.assertLessEqual(report["tbnOrthogonalityError"], 1e-12)
        self.assertLess(report["maxReconstructionDegrees"], 0.05)

        for vid in (3, 4, 5):
            self.assertTrue(np.array_equal(codes[vid], np.array([-32768, -32768], dtype="<i2")))
            self.assertTrue(np.array_equal(tangents4[vid], np.zeros(4, dtype=np.float64)))
        self.assertTrue(np.isfinite(tangents4).all())

    def test_failed_dominant_vertices_excluded_from_report_metrics(self):
        # Island A (0, 1, 2): normal +Z, valid UV.
        # Island B (3, 4, 5): two mirrored faces sharing vertices 3, 4, 5 with opposite V directions
        # so accumulated tangent is +X (passes ortho check), but accumulated binormal cancels to 0 (~dominant).
        positions = np.array([
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [5.0, 0.0, 0.0],
            [6.0, 0.0, 0.0],
            [5.0, 1.0, 0.0],
            [5.0, -1.0, 0.0],
        ], dtype=np.float64)
        faces = np.array([
            [0, 1, 2],
            [3, 4, 5],
            [3, 6, 4],
        ], dtype=np.int64)
        normals = np.tile(np.array([0.0, 0.0, 1.0]), (7, 1))
        # Face [3, 4, 5]: +U = +X, +V = +Y (right-handed).
        # Face [3, 6, 4]: +U = +X, +V = -Y (left-handed, same 3D area) -> binormal cancels on vertices 3 and 4.
        uv = np.array([
            [0.0, 0.0],
            [1.0, 0.0],
            [0.0, 1.0],
            [0.0, 0.0],
            [1.0, 0.0],
            [0.0, 1.0],
            [0.0, 1.0],
        ], dtype=np.float64)
        surface = make_surface(positions, faces, normals, uv)
        object_codes = encode(np.tile(np.array([0.3, -0.4, 0.85]), (7, 1)))
        codes, tangents4, report = bake(surface, object_codes)

        self.assertEqual(report["verticesMeasured"], 5)
        self.assertEqual(report["failedBasisVertices"], 2)
        self.assertEqual(report["leftHandedMeasured"], 1)
        self.assertLessEqual(report["tbnOrthogonalityError"], 1e-12)
        self.assertLess(report["maxReconstructionDegrees"], 0.05)
        for vid in (3, 4):
            self.assertTrue(np.array_equal(codes[vid], np.array([-32768, -32768], dtype="<i2")))
            self.assertTrue(np.array_equal(tangents4[vid], np.zeros(4, dtype=np.float64)))

    def test_non_finite_uv_or_positions_raise_value_error(self):
        base_positions = np.array([
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
        ], dtype=np.float64)
        faces = np.array([[0, 1, 2]], dtype=np.int64)
        normals = np.tile(np.array([0.0, 0.0, 1.0]), (3, 1))
        base_uv = np.array([
            [0.0, 0.0],
            [1.0, 0.0],
            [0.0, 1.0],
        ], dtype=np.float64)
        object_codes = encode(normals)

        for bad_value in (np.inf, -np.inf, np.nan):
            bad_uv = base_uv.copy()
            bad_uv[1, 0] = bad_value
            with self.assertRaisesRegex(ValueError, "Expected finite mesh coordinates and UV"):
                tangent_sources(base_positions, faces, bad_uv)
            with self.assertRaisesRegex(ValueError, "Expected finite mesh coordinates and UV"):
                bake(make_surface(base_positions, faces, normals, bad_uv), object_codes)

            bad_pos = base_positions.copy()
            bad_pos[2, 1] = bad_value
            with self.assertRaisesRegex(ValueError, "Expected finite mesh coordinates and UV"):
                tangent_sources(bad_pos, faces, base_uv)
            with self.assertRaisesRegex(ValueError, "Expected finite mesh coordinates and UV"):
                bake(make_surface(bad_pos, faces, normals, base_uv), object_codes)

    def test_normal_right_and_left_handed_uv_islands_preserved(self):
        positions = np.array([
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [2.0, 0.0, 0.0],
            [3.0, 0.0, 0.0],
            [2.0, 1.0, 0.0],
        ], dtype=np.float64)
        faces = np.array([
            [0, 1, 2],
            [3, 4, 5],
        ], dtype=np.int64)
        normals = np.tile(np.array([0.0, 0.0, 1.0]), (6, 1))
        uv = np.array([
            [0.0, 0.0],
            [1.0, 0.0],
            [0.0, 1.0],
            [0.0, 0.0],
            [1.0, 0.0],
            [0.0, -1.0],
        ], dtype=np.float64)
        surface = make_surface(positions, faces, normals, uv)
        object_codes = encode(np.tile(np.array([0.25, -0.35, 0.9]), (6, 1)))
        codes, tangents4, report = bake(surface, object_codes)

        self.assertEqual(report["verticesMeasured"], 6)
        self.assertEqual(report["failedBasisVertices"], 0)
        self.assertEqual(report["uvDegenerateFaces"], 0)
        self.assertEqual(report["leftHandedMeasured"], 3)
        self.assertLessEqual(report["tbnOrthogonalityError"], 1e-12)
        self.assertLess(report["maxReconstructionDegrees"], 0.05)
        self.assertTrue(np.all(codes != -32768))
        for vid in range(6):
            self.assertLess(float(degrees(tangents4[vid, :3], np.array([1.0, 0.0, 0.0]))), 1e-9)
        self.assertTrue(np.all(tangents4[:3, 3] == 1.0))
        self.assertTrue(np.all(tangents4[3:, 3] == -1.0))


if __name__ == "__main__":
    unittest.main()
