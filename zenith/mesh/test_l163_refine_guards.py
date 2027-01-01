"""【模块职责】验证 refine 入口 Surface 校验、尺度不变钉扎法线重建与非有限守卫。
【上游入口与下游输出】直接调用 zenith.mesh.refine 公开接口，输出 pytest 回归断言结果。
【线程模型与不变量】纯内存数组单测，不读写外部资源或磁盘状态。
【安全修改指南（供人类与轻量 AI 阅读）】改动 refine.py 校验或法线逻辑后运行 pytest 本文件。
"""

from dataclasses import replace
import math
import warnings

import numpy as np
import pytest

from zenith.mesh.native import Surface
from zenith.mesh.oct import unit
from zenith.mesh.refine import chart_data, constrain_motion, cosine_floor, normal_field, refine


def _tetrahedron_surface(scale=1.0):
    positions = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    ) * scale
    faces = np.array(
        [
            [0, 2, 1],
            [0, 1, 3],
            [0, 3, 2],
            [1, 2, 3],
        ],
        dtype=np.int64,
    )
    center = positions.mean(axis=0, keepdims=True)
    normals = unit(positions - center)
    uv = np.array(
        [[0.0, 0.0], [1.0, 0.0], [0.0, 1.0], [0.5, 0.5]],
        dtype=np.float64,
    )
    weights = np.ones((4, 1), dtype=np.float64)
    bones = np.empty(0, dtype=np.int64)
    materials = np.zeros(len(faces), dtype=np.int64)
    return Surface("tetra", "test", positions, normals, faces, uv, weights, bones, materials, False)


def _double_sided_crease_sheet():
    """Two back-to-back triangles folded 180 degrees along shared longest edge (0, 1)."""
    positions = np.array(
        [
            [0.0, 0.0, 0.0],
            [2.0, 0.0, 0.0],
            [0.8, 0.5, 0.0],
            [1.2, 0.5, 0.0],
        ],
        dtype=np.float64,
    )
    faces = np.array(
        [
            [0, 1, 2],
            [1, 0, 3],
        ],
        dtype=np.int64,
    )
    normals = np.array(
        [
            [0.0, 0.0, 1.0],
            [0.0, 0.0, 1.0],
            [0.0, 0.0, 1.0],
            [0.0, 0.0, -1.0],
        ],
        dtype=np.float64,
    )
    uv = np.array(
        [[0.0, 0.0], [1.0, 0.0], [0.0, 1.0], [1.0, 1.0]],
        dtype=np.float64,
    )
    weights = np.ones((4, 1), dtype=np.float64)
    bones = np.empty(0, dtype=np.int64)
    materials = np.zeros(len(faces), dtype=np.int64)
    return Surface("sheet180", "test", positions, normals, faces, uv, weights, bones, materials, False)


def _smooth_grid_with_opposite_interior_normals():
    """4x4 slightly curved grid whose interior edge endpoints have opposite normals."""
    xs, ys = np.meshgrid(np.linspace(0.0, 3.0, 4), np.linspace(0.0, 3.0, 4))
    zs = 0.05 * np.sin(xs) * np.sin(ys)
    positions = np.column_stack((xs.ravel(), ys.ravel(), zs.ravel()))
    faces = []
    for row in range(3):
        for col in range(3):
            v00 = row * 4 + col
            v10 = v00 + 1
            v01 = v00 + 4
            v11 = v01 + 1
            faces.append([v00, v10, v11])
            faces.append([v00, v11, v01])
    faces = np.asarray(faces, dtype=np.int64)
    normals = np.tile(np.array([[0.0, 0.0, 1.0]], dtype=np.float64), (16, 1))
    # Give interior vertices (5, 6, 9, 10) alternating opposite normals so interior
    # non-pinned midpoints have zero endpoint normal average.
    normals[5] = [0.0, 0.0, 1.0]
    normals[6] = [0.0, 0.0, -1.0]
    normals[9] = [0.0, 0.0, -1.0]
    normals[10] = [0.0, 0.0, 1.0]
    uv = positions[:, :2] / 3.0
    weights = np.ones((16, 1), dtype=np.float64)
    bones = np.empty(0, dtype=np.int64)
    materials = np.zeros(len(faces), dtype=np.int64)
    return Surface("grid", "test", positions, normals, faces, uv, weights, bones, materials, False)


def test_chart_data_rejects_negative_empty_oob_and_non_integer_faces():
    base = _tetrahedron_surface()

    neg_faces = base.faces.copy()
    neg_faces[0, 0] = -1
    with pytest.raises(ValueError):
        refine(replace(base, faces=neg_faces))

    empty_faces = np.empty((0, 3), dtype=np.int64)
    with pytest.raises(ValueError):
        refine(replace(base, faces=empty_faces, materials=np.empty(0, dtype=np.int64)))

    oob_faces = base.faces.copy()
    oob_faces[0, 2] = 99
    with pytest.raises(ValueError):
        refine(replace(base, faces=oob_faces))

    bool_faces = np.array([[True, False, True]], dtype=bool)
    with pytest.raises(ValueError):
        chart_data(replace(base, faces=bool_faces, materials=np.zeros(1, dtype=np.int64)))

    float_faces = base.faces.astype(np.float64)
    with pytest.raises(ValueError):
        chart_data(replace(base, faces=float_faces))


def test_chart_data_rejects_bad_materials_and_nonfinite_attributes():
    base = _tetrahedron_surface()

    with pytest.raises(ValueError):
        refine(replace(base, materials=np.zeros(len(base.faces) - 1, dtype=np.int64)))

    with pytest.raises(ValueError):
        refine(replace(base, materials=np.zeros((len(base.faces), 1), dtype=np.int64)))

    for bad_value in (math.nan, math.inf, -math.inf):
        bad_uv = base.uv.copy()
        bad_uv[0, 0] = bad_value
        with pytest.raises(ValueError):
            refine(replace(base, uv=bad_uv))

        bad_pos = base.positions.copy()
        bad_pos[1, 2] = bad_value
        with pytest.raises(ValueError):
            refine(replace(base, positions=bad_pos))

        bad_nrm = base.normals.copy()
        bad_nrm[2, 1] = bad_value
        with pytest.raises(ValueError):
            refine(replace(base, normals=bad_nrm))

        bad_w = base.weights.copy()
        bad_w[0, 0] = bad_value
        with pytest.raises(ValueError):
            refine(replace(base, weights=bad_w))


def test_refine_small_scale_tetrahedron_and_large_scale_normal_field():
    tiny = _tetrahedron_surface(scale=1e-6)
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        refined, report = refine(tiny, fraction=0.5, rounds=4)

    assert np.isfinite(refined.positions).all()
    assert np.isfinite(refined.normals).all()
    norms = np.linalg.norm(refined.normals, axis=1)
    assert np.allclose(norms, 1.0, atol=1e-12)
    assert report["triangles"] > report["sourceTriangles"]

    huge = _tetrahedron_surface(scale=1e160)
    fixed = np.zeros(len(huge.positions), dtype=bool)
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        rebuilt = normal_field(huge.positions, huge.faces, fixed, huge.normals)
        floor = cosine_floor(huge.positions, huge.faces, unit(np.cross(
            huge.positions[huge.faces][:, 1] / 1e160 - huge.positions[huge.faces][:, 0] / 1e160,
            huge.positions[huge.faces][:, 2] / 1e160 - huge.positions[huge.faces][:, 0] / 1e160,
        )))
    assert np.isfinite(rebuilt).all()
    assert np.allclose(np.linalg.norm(rebuilt, axis=1), 1.0, atol=1e-12)
    assert floor > 0.999


def test_refine_180_degree_double_sided_crease_sheet():
    sheet = _double_sided_crease_sheet()
    refined, report = refine(sheet, fraction=0.5, rounds=4)

    assert np.isfinite(refined.positions).all()
    assert np.isfinite(refined.normals).all()
    assert np.allclose(np.linalg.norm(refined.normals, axis=1), 1.0, atol=1e-12)
    assert report["hardCreases"] >= 1
    assert report["minimumCreaseRetention"] is not None
    assert report["minimumCreaseRetention"] > 0.99


def test_refine_non_pinned_opposite_endpoint_normals_succeeds():
    grid = _smooth_grid_with_opposite_interior_normals()
    refined, report = refine(grid, fraction=0.9, rounds=4)

    assert np.isfinite(refined.positions).all()
    assert np.isfinite(refined.normals).all()
    assert np.allclose(np.linalg.norm(refined.normals, axis=1), 1.0, atol=1e-12)
    assert report["triangles"] > report["sourceTriangles"]
    assert report["pinVertices"] < report["vertices"]


def test_refine_pinned_opposite_endpoint_normals_fallback_and_cancel_error():
    # Planar single-sided triangle with opposite normals on all boundary edges:
    # pinned midpoints have canceling endpoint normals but non-canceling +Z face normal.
    positions = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
    faces = np.array([[0, 1, 2]], dtype=np.int64)
    normals = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, -1.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    uv = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float64)
    surface = Surface("tri", "test", positions, normals, faces, uv,
                      np.ones((3, 1), dtype=np.float64), np.empty(0, dtype=np.int64),
                      np.zeros(1, dtype=np.int64), False)
    refined, _ = refine(surface, fraction=0.9, rounds=2)
    assert np.isfinite(refined.normals).all()
    assert np.allclose(np.linalg.norm(refined.normals, axis=1), 1.0, atol=1e-12)

    # 180-degree double-sided crease where only shared crease edge (0, 1) is split
    # and its endpoints have opposite normals: both endpoint average and face normal
    # sum cancel exactly -> ValueError.
    sheet = _double_sided_crease_sheet()
    canceling_normals = sheet.normals.copy()
    canceling_normals[1] = [0.0, 0.0, -1.0]
    with pytest.raises(ValueError):
        refine(replace(sheet, normals=canceling_normals), fraction=0.35, rounds=2)


def test_cosine_floor_and_constrain_motion_guard_nonfinite_inputs():
    base = _tetrahedron_surface()
    reference = unit(np.cross(
        base.positions[base.faces][:, 1] - base.positions[base.faces][:, 0],
        base.positions[base.faces][:, 2] - base.positions[base.faces][:, 0],
    ))

    for bad_value in (math.nan, math.inf, -math.inf):
        bad_pos = base.positions.copy()
        bad_pos[0, 0] = bad_value
        assert cosine_floor(bad_pos, base.faces, reference) == -1.0

        positions, factor, cosine = constrain_motion(base.positions, bad_pos, base.faces, reference)
        assert factor == 0.0
        assert cosine > 0.999
        assert np.isfinite(positions).all()
        assert np.array_equal(positions, base.positions)


def test_standard_tetrahedron_crease_retention_and_output_compatibility():
    tetra = _tetrahedron_surface(scale=1.0)
    refined, report = refine(tetra, fraction=0.35, rounds=10)

    assert np.isfinite(refined.positions).all()
    assert np.isfinite(refined.normals).all()
    assert np.allclose(np.linalg.norm(refined.normals, axis=1), 1.0, atol=1e-12)
    assert report["hardCreases"] == 6
    assert report["minimumCreaseRetention"] is not None
    assert report["minimumCreaseRetention"] > 0.99
    assert report["minNormalCosine"] > 0.07
