"""【模块职责】回归验证 cotangent.py 中 simplex、top_four、biharmonic 与 projected_energy 的有限性守卫与尺度稳定性。
【上游入口与下游输出】pytest 直接调用 zenith.mesh.cotangent 公开函数校验零除、非正质量、极端尺度与正常网格扩散。
【线程模型与不变量】纯函数内存测试，不修改外部资源；非法或溢出输入必抛 ValueError，合法网格输出有限单位单纯形权重。
【安全修改指南（供人类与轻量 AI 阅读）】新增用例时保留 1e17 平移不变、mass*1e-310 归一化、跨度溢出与基线一致性对照。
"""

import unittest

import numpy as np
from scipy import sparse

from zenith.mesh.cotangent import biharmonic, cotangent, projected_energy, simplex, top_four


def _grid_skin_fixture():
    xs, ys = np.meshgrid(np.linspace(0.0, 1.0, 3), np.linspace(0.0, 1.0, 3))
    positions = np.column_stack([xs.ravel(), ys.ravel(), np.zeros(9)])
    faces = np.array([
        [0, 1, 3], [1, 4, 3], [1, 2, 4], [2, 5, 4],
        [3, 4, 6], [4, 7, 6], [4, 5, 7], [5, 8, 7],
    ], dtype=np.int64)
    adjacency, degree, mass = cotangent(positions, faces)
    weights = np.full((9, 6), 1.0 / 6.0, dtype=np.float64)
    weights[0] = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    weights[2] = [0.0, 1.0, 0.0, 0.0, 0.0, 0.0]
    weights[6] = [0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
    weights[8] = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    pinned = np.array([True, False, True, False, False, False, True, False, True])
    return adjacency, degree, mass, weights, pinned


class CotangentGuardTests(unittest.TestCase):
    def test_simplex_large_equal_and_shifted_inputs_are_translation_invariant(self):
        equal = simplex(np.array([[1e17, 1e17]]))
        np.testing.assert_allclose(equal, np.array([[0.5, 0.5]]), rtol=0.0, atol=1e-15)

        base = np.array([[0.25, 0.75, -0.5, 0.125], [-2.0, -2.0, -2.0, -2.0]])
        shifted = base + float(2**40)
        np.testing.assert_allclose(simplex(shifted), simplex(base), atol=1e-12)

    def test_simplex_rejects_nonfinite_and_invalid_shape_inputs(self):
        invalid_inputs = (
            np.array([[np.nan, 0.5]]),
            np.array([[np.inf, 0.5]]),
            np.array([[-np.inf, 0.5]]),
            np.array([0.5, 0.5]),
            np.empty((0, 2)),
            np.empty((2, 0)),
        )
        for bad in invalid_inputs:
            with self.assertRaises(ValueError):
                simplex(bad)

    def test_top_four_rejects_zero_negative_and_nonfinite_rows(self):
        invalid_inputs = (
            np.zeros((1, 4)),
            np.array([[0.5, 0.5, 0.0, 0.0], [0.0, 0.0, 0.0, 0.0]]),
            np.array([[-0.1, 1.1, 0.0, 0.0]]),
            np.array([[np.nan, 1.0, 0.0, 0.0]]),
            np.array([[np.inf, 1.0, 0.0, 0.0]]),
            np.array([0.5, 0.5]),
            np.empty((0, 4)),
        )
        for bad in invalid_inputs:
            with self.assertRaises(ValueError):
                top_four(bad)

    def test_top_four_preserves_valid_renormalization(self):
        weights = np.array([[0.4, 0.25, 0.15, 0.1, 0.06, 0.04]])
        normalized, discarded = top_four(weights)
        self.assertTrue(np.isfinite(normalized).all())
        np.testing.assert_allclose(normalized.sum(axis=1), [1.0], atol=1e-15)
        self.assertAlmostEqual(discarded, 0.1, places=12)
        self.assertEqual(np.count_nonzero(normalized[0]), 4)

    def test_biharmonic_rejects_nonpositive_or_nonfinite_mass_degree_adjacency(self):
        adj, deg, mass, weights, pinned = _grid_skin_fixture()

        mass_zero = mass.copy()
        mass_zero[0] = 0.0
        mass_neg = mass.copy()
        mass_neg[1] = -1e-6
        mass_nan = mass.copy()
        mass_nan[2] = np.nan
        deg_nan = deg.copy()
        deg_nan[0] = np.nan
        adj_inf = adj.tocsr().copy()
        adj_inf.data[0] = np.inf

        cases = (
            (adj, deg, mass_zero),
            (adj, deg, mass_neg),
            (adj, deg, mass_nan),
            (adj, deg, mass[:-1]),
            (adj, deg_nan, mass),
            (adj, deg[:-1], mass),
            (adj_inf, deg, mass),
            (adj[:-1, :-1], deg, mass),
        )
        for test_adj, test_deg, test_mass in cases:
            with self.assertRaises(ValueError):
                biharmonic(test_adj, test_deg, test_mass, weights, pinned, steps=10)

    def test_biharmonic_tiny_uniform_mass_scale_matches_unscaled_baseline(self):
        adj, deg, mass, weights, pinned = _grid_skin_fixture()
        baseline, base_diag = biharmonic(adj, deg, mass, weights, pinned, steps=100)
        scaled, scaled_diag = biharmonic(adj, deg, mass * 1e-310, weights, pinned, steps=100)

        self.assertTrue(np.isfinite(scaled).all())
        np.testing.assert_allclose(scaled.sum(axis=1), 1.0, atol=1e-12)
        np.testing.assert_allclose(scaled[pinned], weights[pinned], atol=0.0)
        np.testing.assert_allclose(scaled, baseline, atol=1e-12)
        self.assertLessEqual(scaled_diag["energyFinal"], scaled_diag["energyInitial"] * (1.0 + 1e-9) + 1e-12)
        self.assertTrue(np.isfinite(base_diag["energyFinal"]))

    def test_biharmonic_extreme_mass_dynamic_range_raises_instead_of_nan(self):
        adj, deg, mass, weights, pinned = _grid_skin_fixture()
        extreme_mass = mass.copy()
        extreme_mass[0] = 1.0
        extreme_mass[4] = 1e-310
        with self.assertRaises(ValueError):
            biharmonic(adj, deg, extreme_mass, weights, pinned, steps=10)

    def test_biharmonic_normal_mesh_matches_reference_solution(self):
        adj, deg, mass, weights, pinned = _grid_skin_fixture()
        result, diag = biharmonic(adj, deg, mass, weights, pinned, steps=100)

        expected_center = np.array([0.33564483, 0.16435517, 0.16435517, 0.33564483, 0.0, 0.0])
        np.testing.assert_allclose(result[4], expected_center, atol=1e-8)
        np.testing.assert_allclose(result.sum(axis=1), 1.0, atol=1e-12)
        self.assertEqual(diag["maxPinnedChange"], 0.0)
        self.assertLess(diag["energyFinal"], diag["energyInitial"])

    def test_projected_energy_rejects_nonfinite_or_zero_stiffness(self):
        initial = np.array([[0.5, 0.5]])
        shift = np.zeros((1, 2))
        zero_op = sparse.csr_matrix((1, 1), dtype=np.float64)
        inf_op = sparse.csr_matrix(np.array([[1e200]], dtype=np.float64))

        with self.assertRaises(ValueError):
            projected_energy(zero_op, shift, initial, steps=5)
        with self.assertRaises(ValueError):
            projected_energy(inf_op, shift, initial, steps=5)


if __name__ == "__main__":
    unittest.main()
