"""【模块职责】验证 uv_atlas 重心溢出与方向阴影守卫，以及 face_charts 的 UV 有限性与分级镜像配对。
【上游入口与下游输出】直接调用 zenith.mesh.{uv_atlas,face_charts} 公开接口，输出 pytest 回归断言结果。
【线程模型与不变量】纯内存数组单测，不读写外部资源或磁盘状态。
【安全修改指南（供人类与轻量 AI 阅读）】改动 uv_atlas 或 face_charts 守卫与匹配阈值后运行 pytest 本文件。
"""

from types import SimpleNamespace
import tracemalloc
import warnings

import numpy as np
import pytest

from zenith.mesh import face_charts, uv_atlas


def _make_grid_chart(rows, cols, sign):
    ys, zs = np.meshgrid(np.linspace(-1.0, 1.0, rows), np.linspace(-1.0, 1.0, cols), indexing="ij")
    xs = sign * (0.2 + 0.3 * np.abs(ys) + 0.2 * np.abs(zs))
    positions = np.stack((xs.ravel(), ys.ravel(), zs.ravel()), axis=-1).astype(np.float64)
    uv = np.stack(((ys.ravel() + 1.0) * 0.5, (zs.ravel() + 1.0) * 0.5), axis=-1).astype(np.float64)
    faces = []
    for r in range(rows - 1):
        for c in range(cols - 1):
            idx = r * cols + c
            faces.append([idx, idx + 1, idx + cols])
            faces.append([idx + 1, idx + cols + 1, idx + cols])
    return positions, uv, np.asarray(faces, dtype=np.int32)


def _make_symmetric_surface(rows, cols, uv_override=None, pos_override=None):
    left_pos, left_uv, left_faces = _make_grid_chart(rows, cols, -1.0)
    right_pos, right_uv, right_faces = _make_grid_chart(rows, cols, 1.0)
    perm = np.arange(len(right_pos) - 1, -1, -1)
    inv_perm = np.argsort(perm)
    right_pos = right_pos[perm]
    right_uv = right_uv[perm]
    right_faces = inv_perm[right_faces] + len(left_pos)

    extra_offset = len(left_pos) + len(right_pos)
    extra_pos = np.array([[0.0, 2.0, 0.0], [0.1, 2.1, 0.0], [0.0, 2.0, 0.1]], dtype=np.float64)
    extra_uv = np.array([[0.1, 0.1], [0.2, 0.1], [0.1, 0.2]], dtype=np.float64)
    extra_faces = np.array([[extra_offset, extra_offset + 1, extra_offset + 2]], dtype=np.int32)

    positions = np.vstack([left_pos, right_pos, extra_pos])
    uv = np.vstack([left_uv, right_uv, extra_uv])
    faces = np.vstack([left_faces, right_faces, extra_faces])
    if uv_override is not None:
        uv = uv_override(uv)
    if pos_override is not None:
        positions = pos_override(positions)
    return SimpleNamespace(positions=positions, uv=uv, faces=faces)


@pytest.mark.parametrize("scale", [1e160, 1e15, 1e308])
def test_scene_atlas_rejects_extreme_uv_without_warning(scale):
    coords = np.array([[0.0, 0.0], [scale, 0.0], [0.0, scale]], dtype=np.float64)
    faces = np.array([[0, 1, 2]], dtype=np.int32)
    normals = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 1.0], [0.0, 0.0, 1.0]], dtype=np.float64)

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        with pytest.raises(uv_atlas.AmbiguousAtlas) as exc_info:
            uv_atlas.scene_atlas(coords, faces, normals, 16)

    assert exc_info.value.metrics["pixels"] == 0
    assert exc_info.value.metrics["degenerateUvFaces"] == 1


def test_barycentric_preserves_normal_triangle_and_rejects_extreme_scale():
    pixels = np.array([[[0.25, 0.25], [0.8, 0.8]]], dtype=np.float64)
    normal_tri = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float64)
    weights = uv_atlas.barycentric(pixels, normal_tri)
    assert weights is not None
    assert np.allclose(weights[0, 0], [0.5, 0.25, 0.25])
    assert weights[0, 1, 0] < 0.0

    extreme_tri = np.array([[0.5, 0.5], [1e160, 0.5], [0.5, 1e160]], dtype=np.float64)
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        assert uv_atlas.barycentric(pixels, extreme_tri) is None


@pytest.mark.parametrize("bad_value", [np.nan, np.inf, -np.inf])
def test_directional_shadows_rejects_nonfinite_valid_normals(bad_value):
    normals = np.zeros((16, 16, 3), dtype=np.float64)
    valid = np.zeros((16, 16), dtype=bool)
    valid[4:8, 4:8] = True
    normals[valid] = [0.0, 0.0, 1.0]
    normals[5, 5, 0] = bad_value

    with pytest.raises(ValueError):
        uv_atlas.directional_shadows(normals, valid)


def test_directional_shadows_rejects_non_bool_and_bad_shape_masks():
    normals = np.zeros((16, 16, 3), dtype=np.float64)
    normals[..., 2] = 1.0

    int_mask = np.ones((16, 16), dtype=np.int32)
    with pytest.raises(ValueError):
        uv_atlas.directional_shadows(normals, int_mask)

    mask_1d = np.ones((16,), dtype=bool)
    with pytest.raises(ValueError):
        uv_atlas.directional_shadows(np.zeros((16, 3), dtype=np.float64), mask_1d)

    empty_mask = np.zeros((16, 16), dtype=bool)
    with pytest.raises(ValueError):
        uv_atlas.directional_shadows(normals, empty_mask)

    valid = np.zeros((16, 16), dtype=bool)
    valid[2, 2] = True
    with pytest.raises(ValueError):
        uv_atlas.directional_shadows(normals, valid, angles=True)
    with pytest.raises(ValueError):
        uv_atlas.directional_shadows(normals, valid, angles=8)


def test_directional_shadows_allows_uncovered_zero_or_invalid_pixels():
    normals = np.zeros((16, 16, 3), dtype=np.float64)
    valid = np.zeros((16, 16), dtype=bool)
    valid[4:8, 4:8] = True
    normals[valid] = [0.0, 0.0, 1.0]
    normals[0, 0] = [np.nan, 0.0, 0.0]

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        masks = uv_atlas.directional_shadows(normals, valid, angles=16)

    assert masks.shape == (16, 16, 16)
    assert masks.dtype == bool
    assert not np.any(masks[:, ~valid])
    assert np.any(masks[:, valid])


@pytest.mark.parametrize("bad_value", [np.nan, np.inf, -np.inf])
def test_face_charts_primary_pair_rejects_nonfinite_uv(bad_value):
    def corrupt_uv(uv):
        out = uv.copy()
        out[0, 0] = bad_value
        return out

    surface = _make_symmetric_surface(4, 4, uv_override=corrupt_uv)
    with pytest.raises(ValueError, match="finite"):
        face_charts.primary_pair(surface)


def test_face_charts_primary_pair_rejects_nonfinite_positions():
    def corrupt_pos(positions):
        out = positions.copy()
        out[0, 1] = np.nan
        return out

    surface = _make_symmetric_surface(4, 4, pos_override=corrupt_pos)
    with pytest.raises(ValueError, match="finite"):
        face_charts.primary_pair(surface)


def test_face_charts_opposite_sides_small_and_large_symmetric():
    small_surface = _make_symmetric_surface(6, 6)
    small_charts, small_report = face_charts.primary_pair(small_surface)
    assert len(small_charts) == 2
    assert small_report["matchedVertices"] == 36
    assert small_report["maxMirrorErrorSourceUnits"] < 1e-12
    assert small_report["maxPairedUvDelta"] < 1e-12

    # 50 * 50 = 2500 > EXACT_ASSIGNMENT_LIMIT (2048), exercises cKDTree path.
    large_surface = _make_symmetric_surface(50, 50)
    tracemalloc.start()
    try:
        large_charts, large_report = face_charts.primary_pair(large_surface)
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert len(large_charts) == 2
    assert large_report["matchedVertices"] == 2500
    assert large_report["maxMirrorErrorSourceUnits"] < 1e-12
    assert large_report["maxPairedUvDelta"] < 1e-12
    # Must stay far below the dense (2500, 2500, 3) float64 tensor (~143 MiB).
    assert peak_bytes < 32 * 1024 * 1024


def test_face_charts_opposite_sides_large_rejects_asymmetric_and_non_bijective():
    left_pos, _, _ = _make_grid_chart(50, 50, -1.0)
    right_pos, _, _ = _make_grid_chart(50, 50, 1.0)
    positions = np.vstack([left_pos, right_pos])
    group_a = np.arange(len(left_pos))
    group_b = np.arange(len(left_pos), len(positions))

    asym_positions = positions.copy()
    asym_positions[group_b[0], 1] += 1.0
    with pytest.raises(ValueError, match="mirror"):
        face_charts.opposite_sides(asym_positions, group_a, group_b)

    dup_positions = positions.copy()
    dup_positions[group_a[1]] = dup_positions[group_a[0]]
    with pytest.raises(ValueError, match="one-to-one"):
        face_charts.opposite_sides(dup_positions, group_a, group_b)
