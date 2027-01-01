"""【模块职责】验证 QEM8 初始化校验顺序、plane_quadrics QR 秩校验、条件 UV 归一化与有限性守卫。
【上游入口与下游输出】直接调用 zenith.mesh.qem8 与 zenith.mesh.qem_rigid_weights 公开接口，输出 pytest 回归结果。
【线程模型与不变量】纯内存合成网格单测，不读写外部资产；常规 [0, 1] UV 嵌入保持逐比特等价。
【安全修改指南（供人类与轻量 AI 阅读）】修改 qem8.py 入口校验、QR 秩阈值或 UV 归一化后运行 pytest 本文件。
"""

import math
import warnings

import numpy as np
import pytest

from zenith.mesh.oct import unit
from zenith.mesh.qem8 import ATTRIBUTE_UV, QEM8, UV_SAFE_LIMIT, plane_quadrics
from zenith.mesh.qem_rigid_weights import ConstantSkinQEM


def _grid_mesh(rows=4, uv_scale=1.0, constant_uv=None, constant_weights=False):
    x, y = np.meshgrid(np.linspace(-1.0, 1.0, rows), np.linspace(-1.0, 1.0, rows))
    z = 0.05 * np.cos(x * 2.0) * np.sin(y * 2.5)
    points = np.stack((x, y, z), axis=2).reshape(-1, 3)
    nx = 0.10 * np.sin(x * 2.0) * np.sin(y * 2.5)
    ny = -0.125 * np.cos(x * 2.0) * np.cos(y * 2.5)
    normals = unit(np.stack((nx, ny, np.ones_like(ny)), axis=2).reshape(-1, 3))
    if constant_uv is not None:
        uv = np.full((len(points), 2), constant_uv, dtype=np.float64)
    else:
        uv = np.stack(((x + 1.0) * 0.5, (y + 1.0) * 0.5), axis=2).reshape(-1, 2) * uv_scale
    faces = []
    for row in range(rows - 1):
        for col in range(rows - 1):
            first = row * rows + col
            faces.append((first, first + 1, first + rows + 1))
            faces.append((first, first + rows + 1, first + rows))
    faces = np.asarray(faces, dtype=np.int64)
    if constant_weights:
        weights = np.tile(np.array([[0.75, 0.25]], dtype=np.float64), (len(points), 1))
    else:
        weights = np.column_stack(((points[:, 0] + 1.0) * 0.5, (1.0 - points[:, 0]) * 0.5))
    return (points, faces, uv, weights), normals


@pytest.mark.parametrize("solver_cls", [QEM8, ConstantSkinQEM])
def test_qem8_init_rejects_out_of_range_face_index_with_value_error(solver_cls):
    (points, faces, uv, weights), normals = _grid_mesh(rows=3)
    bad_faces = faces.copy()
    bad_faces[0, 2] = 999
    with pytest.raises(ValueError):
        solver_cls((points, bad_faces, uv, weights), normals, shape_guard=False)


@pytest.mark.parametrize("solver_cls", [QEM8, ConstantSkinQEM])
def test_qem8_init_rejects_short_and_long_normals_with_value_error(solver_cls):
    mesh, normals = _grid_mesh(rows=3)
    with pytest.raises(ValueError):
        solver_cls(mesh, normals[:-1], shape_guard=False)
    extra = np.vstack([normals, np.array([[0.0, 0.0, 1.0]], dtype=np.float64)])
    with pytest.raises(ValueError):
        solver_cls(mesh, extra, shape_guard=False)


def test_qem8_init_rejects_wrong_ndim_and_invalid_normals():
    mesh, normals = _grid_mesh(rows=3)
    with pytest.raises(ValueError):
        QEM8(mesh, np.array([0.0, 0.0, 1.0], dtype=np.float64), shape_guard=False)
    with pytest.raises(ValueError):
        QEM8(mesh, normals[:, None, :], shape_guard=False)

    for bad_value in (math.nan, math.inf, -math.inf):
        bad_normals = normals.copy()
        bad_normals[0, 0] = bad_value
        with pytest.raises(ValueError):
            QEM8(mesh, bad_normals, shape_guard=False)

    zero_normals = normals.copy()
    zero_normals[0] = 0.0
    with pytest.raises(ValueError):
        QEM8(mesh, zero_normals, shape_guard=False)


def test_plane_quadrics_rejects_zero_collinear_nonfinite_and_bad_shapes():
    zero_tri = np.zeros((1, 3, 8), dtype=np.float64)
    with pytest.raises(ValueError):
        plane_quadrics(zero_tri)

    collinear_tri = np.array(
        [
            [
                [0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0],
                [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.5, 0.0],
                [2.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0],
            ]
        ],
        dtype=np.float64,
    )
    with pytest.raises(ValueError):
        plane_quadrics(collinear_tri)

    near_collinear = collinear_tri.copy()
    near_collinear[0, 2, 1] = 1e-14
    with pytest.raises(ValueError):
        plane_quadrics(near_collinear)

    for bad_value in (math.nan, math.inf, -math.inf):
        nonfinite = np.array(
            [
                [
                    [0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0],
                    [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0],
                    [0.0, 1.0, 0.0, 0.0, 0.0, 1.0, bad_value, 1.0],
                ]
            ],
            dtype=np.float64,
        )
        with pytest.raises(ValueError):
            plane_quadrics(nonfinite)

    for bad_shape in ((1, 3, 7), (1, 3, 9), (3, 8), (1, 2, 8)):
        with pytest.raises(ValueError):
            plane_quadrics(np.ones(bad_shape, dtype=np.float64))


def test_plane_quadrics_empty_batch_and_valid_triangle():
    empty = plane_quadrics(np.zeros((0, 3, 8), dtype=np.float64))
    assert empty.shape == (0, 9, 9)
    assert empty.dtype == np.float64

    section = np.array(
        [
            [
                [0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0],
                [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0],
                [0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 1.0],
            ]
        ],
        dtype=np.float64,
    )
    quadric = plane_quadrics(section)[0]
    assert quadric.shape == (9, 9)
    assert np.isfinite(quadric).all()
    in_plane = np.r_[section[0].mean(axis=0), 1.0]
    off_plane = in_plane.copy()
    off_plane[6] += 1.0
    assert abs(float(in_plane @ quadric @ in_plane)) <= 1e-12
    assert float(off_plane @ quadric @ off_plane) >= 0.49


def test_qem8_huge_uv_1e77_has_no_nan_in_quadrics_or_candidates():
    mesh, normals = _grid_mesh(rows=4, uv_scale=1e77)
    original_uv = mesh[2].copy()

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        solver = QEM8(mesh, normals, shape_guard=False)
        ranked = solver.candidates()

    assert solver.uv_scale > UV_SAFE_LIMIT
    assert np.array_equal(solver.texture_uv[solver.faces], original_uv[mesh[1]])
    assert np.isfinite(solver.embedding).all()
    assert np.isfinite(solver.quadrics8).all()
    assert len(ranked) > 0
    costs = [entry[0] for entry in ranked]
    assert all(math.isfinite(cost) for cost in costs)
    assert costs == sorted(costs)


def test_qem8_constant_huge_uv_translates_without_zero_division():
    mesh, normals = _grid_mesh(rows=4, constant_uv=1e77)
    original_uv = mesh[2].copy()

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        solver = QEM8(mesh, normals, shape_guard=False)
        ranked = solver.candidates()

    assert np.array_equal(solver.uv_origin, np.array([1e77, 1e77]))
    assert solver.uv_scale == 1.0
    assert np.array_equal(solver.texture_uv[solver.faces], original_uv[mesh[1]])
    assert np.all(solver.embedding[:, 6:] == 0.0)
    assert np.isfinite(solver.quadrics8).all()
    assert len(ranked) > 0
    assert all(math.isfinite(entry[0]) for entry in ranked)


def test_qem8_extreme_opposite_sign_uv_avoids_span_overflow():
    (points, faces, uv, weights), normals = _grid_mesh(rows=3)
    extreme_uv = (uv - 0.5) * 2.0 * 1e308

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        solver = QEM8((points, faces, extreme_uv, weights), normals, shape_guard=False)
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        ranked = solver.candidates()

    assert np.isfinite(solver.uv_origin).all()
    assert math.isfinite(solver.uv_scale) and solver.uv_scale > 0.0
    assert np.isfinite(solver.embedding).all()
    assert np.isfinite(solver.quadrics8).all()
    assert len(ranked) > 0
    assert all(math.isfinite(entry[0]) for entry in ranked)


@pytest.mark.parametrize("bad_value", [math.nan, math.inf])
def test_qem8_candidates_and_score_reject_nonfinite_costs(bad_value):
    mesh, normals = _grid_mesh(rows=4)
    solver = QEM8(mesh, normals, shape_guard=False)
    solver.quadrics8[:] = bad_value

    with pytest.raises(ValueError):
        solver.candidates()


def test_standard_uv_bit_exact_embedding_and_constant_skin_qem_reduction():
    mesh, normals = _grid_mesh(rows=5, uv_scale=1.0, constant_weights=True)
    solver = QEM8(mesh, normals, shape_guard=False)
    assert np.array_equal(solver.uv_origin, np.zeros(2, dtype=np.float64))
    assert solver.uv_scale == 1.0
    assert np.array_equal(solver.embedding[:, 6:], solver.texture_uv * ATTRIBUTE_UV)

    baseline_edges = np.asarray(sorted(solver.lock_edges))
    baseline_world = solver.world[baseline_edges].copy()
    reduced_mesh, reduced_normals, info = solver.reduce(max(1, len(mesh[1]) // 2))
    assert info["merges"] > 0
    assert np.isfinite(reduced_mesh[0]).all()
    assert np.isfinite(reduced_mesh[2]).all()
    assert np.isfinite(reduced_normals).all()
    assert float(np.max(np.abs(baseline_world - solver.world[baseline_edges]))) == 0.0

    rigid_solver = ConstantSkinQEM(mesh, normals, shape_guard=False)
    rigid_mesh, rigid_normals, rigid_info = rigid_solver.reduce(max(1, len(mesh[1]) // 2))
    assert rigid_info["merges"] == info["merges"]
    assert np.array_equal(rigid_mesh[0], reduced_mesh[0])
    assert np.array_equal(rigid_mesh[1], reduced_mesh[1])
    assert np.array_equal(rigid_mesh[2], reduced_mesh[2])
    assert np.array_equal(rigid_mesh[3], reduced_mesh[3])
    assert np.array_equal(rigid_normals, reduced_normals)
