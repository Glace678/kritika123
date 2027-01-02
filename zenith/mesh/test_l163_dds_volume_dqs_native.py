"""【模块职责】验证 zenith.mesh.volume.fair 的序列入参规范化、float32 量化溢出降级与大尺度世界体积防溢出守卫。
【上游入口与下游输出】构造闭合解析球面与多尺度缩放夹具；验证常规尺度数值不变及极端大尺度无 OverflowError/AttributeError/NaN。
【线程模型与不变量】纯内存单元测试，无外部资源读取或写盘；不改变原版常规尺度保体积平滑语义。
【安全修改指南（供人类与轻量 AI 阅读）】修改 volume.fair 边界逻辑后执行 pytest zenith/mesh/test_l163_dds_volume_dqs_native.py 复验。
"""

from pathlib import Path
import sys
import warnings

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
for candidate in (str(ROOT), str(ROOT / "tools"), str(ROOT / "model_viewer_upgrade")):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

from zenith.mesh.analytic import sphere
from zenith.mesh.cotangent import cotangent
from zenith.mesh.volume import RELATIVE_VOLUME, closed_domain, fair, volume


def _closed_sphere_fixture():
    vertices, faces, _ = sphere(8, 16)
    pins = np.zeros(len(vertices), dtype=bool)
    pins[[int(np.argmin(vertices[:, 2])), int(np.argmax(vertices[:, 2]))]] = True
    adjacency, degree, _ = cotangent(vertices, faces)
    return vertices, faces, adjacency, degree, pins


def test_volume_fair_accepts_python_list_reference():
    vertices, faces, adjacency, degree, pins = _closed_sphere_fixture()
    expected_pos, expected_report = fair(vertices, vertices, faces, adjacency, degree, pins, rounds=5)
    actual_pos, actual_report = fair(
        vertices.tolist(),
        vertices.tolist(),
        faces.tolist(),
        adjacency,
        degree,
        pins.tolist(),
        rounds=5,
    )
    assert np.isfinite(actual_pos).all()
    assert np.array_equal(actual_pos, expected_pos)
    assert actual_report == expected_report


def test_volume_fair_scale_1e40_degrades_float32_drift_to_none():
    vertices, faces, adjacency, degree, pins = _closed_sphere_fixture()
    scaled = vertices * 1e40
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        result, report = fair(scaled, scaled, faces, adjacency, degree, pins, rounds=5)
    assert np.isfinite(result).all()
    assert np.array_equal(result[pins], scaled[pins])
    assert report["relativeFloat32SignedVolumeDrift"] is None
    assert report["targetSignedVolumeSourceUnitsCubed"] is not None
    assert np.isfinite(report["targetSignedVolumeSourceUnitsCubed"])
    assert abs(report["perRound"][-1]["relativeSignedVolumeDrift"]) <= 2 * RELATIVE_VOLUME


def test_volume_fair_scale_1e110_avoids_overflow_error():
    vertices, faces, adjacency, degree, pins = _closed_sphere_fixture()
    scaled = vertices * 1e110
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        result, report = fair(scaled, scaled, faces, adjacency, degree, pins, rounds=5)
    assert np.isfinite(result).all()
    assert np.array_equal(result[pins], scaled[pins])
    assert report["relativeFloat32SignedVolumeDrift"] is None
    assert report["targetSignedVolumeSourceUnitsCubed"] is None
    assert abs(report["perRound"][-1]["relativeSignedVolumeDrift"]) <= 2 * RELATIVE_VOLUME


def test_volume_fair_regular_scale_diagnostics_unchanged():
    vertices, faces, adjacency, degree, pins = _closed_sphere_fixture()
    domain = closed_domain(vertices, faces)
    result, report = fair(vertices, vertices, faces, adjacency, degree, pins, rounds=5)
    assert np.isfinite(result).all()
    assert np.array_equal(result[pins], vertices[pins])
    assert report["mode"] == "opt-in projected Taubin, not plain formula"
    assert report["pinnedChanged"] == 0
    assert len(report["perRound"]) == 5
    quantized = domain.normalize(result.astype(np.float32).astype(np.float64))
    expected_drift = volume(quantized, domain.faces) / domain.target - 1.0
    expected_world_volume = domain.target * domain.scale**3
    assert isinstance(report["relativeFloat32SignedVolumeDrift"], float)
    assert np.isfinite(report["relativeFloat32SignedVolumeDrift"])
    assert report["relativeFloat32SignedVolumeDrift"] == expected_drift
    assert isinstance(report["targetSignedVolumeSourceUnitsCubed"], float)
    assert np.isfinite(report["targetSignedVolumeSourceUnitsCubed"])
    assert report["targetSignedVolumeSourceUnitsCubed"] == expected_world_volume
    assert abs(report["perRound"][-1]["relativeSignedVolumeDrift"]) <= 2 * RELATIVE_VOLUME
