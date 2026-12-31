"""【模块职责】验证 oct 边向量尺度归一化、uv_atlas 法线维度校验与 dds.decode_unorm 有限正数校验。
【上游入口与下游输出】直接调用 zenith.mesh.{oct,uv_atlas,dds} 公开接口，输出 pytest 回归断言结果。
【线程模型与不变量】纯内存数组单测，不读写外部资源或磁盘状态。
【安全修改指南（供人类与轻量 AI 阅读）】改动 oct/uv_atlas/dds 数值与入口校验后运行 pytest 本文件。
"""

import math
import warnings

import numpy as np
import pytest

from zenith.mesh import dds, oct as mesh_oct, uv_atlas


def _unit_tetrahedron():
    positions = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    faces = np.array(
        [
            [0, 2, 1],
            [0, 1, 3],
            [0, 3, 2],
            [1, 2, 3],
        ],
        dtype=np.int32,
    )
    return positions, faces


@pytest.mark.parametrize("scale", [1e200, 1e-200])
def test_oct_outline_scale_invariance(scale):
    positions, faces = _unit_tetrahedron()
    base_codes, base_report = mesh_oct.outline(positions, faces)
    base_normals = mesh_oct.decode(base_codes)

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        scaled_codes, scaled_report = mesh_oct.outline(positions * scale, faces)

    scaled_normals = mesh_oct.decode(scaled_codes)
    assert np.isfinite(scaled_normals).all()
    norms = np.linalg.norm(scaled_normals, axis=1)
    assert np.all(np.abs(norms - 1.0) <= 1e-5)
    assert np.array_equal(scaled_codes, base_codes)
    assert np.allclose(scaled_normals, base_normals, atol=1e-5)
    assert scaled_report["degenerateFaces"] == base_report["degenerateFaces"] == 0


def test_oct_triangle_directions_handles_degenerate_zero_edge_face():
    positions, faces = _unit_tetrahedron()
    faces_with_degenerate = np.vstack([faces, np.array([[0, 0, 0]], dtype=np.int32)])

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        _, areas, good = mesh_oct.triangle_directions(positions * 1e200, faces_with_degenerate)

    assert np.isfinite(areas).all()
    assert good.tolist() == [True, True, True, True, False]


def test_uv_atlas_scene_atlas_rejects_1d_normals():
    coords = np.array([[0.1, 0.1], [0.9, 0.1], [0.5, 0.9]], dtype=np.float64)
    faces = np.array([[0, 1, 2]], dtype=np.int32)
    normals_1d = np.array([0.0, 0.0, 1.0], dtype=np.float64)

    with pytest.raises(ValueError):
        uv_atlas.scene_atlas(coords, faces, normals_1d, 16)


def test_uv_atlas_scene_atlas_rejects_3d_normals():
    coords = np.array([[0.1, 0.1], [0.9, 0.1], [0.5, 0.9]], dtype=np.float64)
    faces = np.array([[0, 1, 2]], dtype=np.int32)
    normals_3d = np.broadcast_to(np.array([0.0, 0.0, 1.0]), (3, 1, 3)).copy()

    with pytest.raises(ValueError):
        uv_atlas.scene_atlas(coords, faces, normals_3d, 16)


def test_uv_atlas_scene_atlas_valid_2d_normals_succeeds():
    coords = np.array([[0.1, 0.1], [0.9, 0.1], [0.5, 0.9]], dtype=np.float64)
    faces = np.array([[0, 1, 2]], dtype=np.int32)
    normals = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 1.0], [0.0, 0.0, 1.0]], dtype=np.float64)

    atlas_normals, valid, measures = uv_atlas.scene_atlas(coords, faces, normals, 16)
    assert valid.any()
    assert measures["pixels"] > 0
    assert np.allclose(atlas_normals[valid], [0.0, 0.0, 1.0], atol=1e-6)


@pytest.mark.parametrize(
    "bad_scale",
    [math.nan, math.inf, -math.inf, 0, 0.0, -1, -0.25, True, False, None, "1.0"],
)
def test_dds_decode_unorm_rejects_invalid_scale(bad_scale):
    samples = np.array([0, 32768, 65535], dtype="<u2")
    with pytest.raises(ValueError):
        dds.decode_unorm(samples, bad_scale)


@pytest.mark.parametrize("bad_value", [math.nan, math.inf, -math.inf])
def test_dds_decode_unorm_rejects_nonfinite_samples(bad_value):
    samples = np.array([0.0, bad_value, 65535.0], dtype=np.float64)
    with pytest.raises(ValueError):
        dds.decode_unorm(samples, 4.0)


def test_dds_decode_unorm_roundtrip():
    scale = 12.5
    distances = np.array([-12.5, -3.125, 0.0, 6.25, 12.5], dtype=np.float64)
    encoded = dds.encode_unorm(distances, scale)
    decoded = dds.decode_unorm(encoded, scale)
    assert np.isfinite(decoded).all()
    assert np.allclose(decoded, distances, atol=2.0 * scale / dds.UNORM_MAX)
