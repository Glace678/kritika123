"""【模块职责】验证 dqs.py 大平移预缩放避免过早溢出，以及对偶四元数蒙皮全链路有限性守卫与刚体回归精度。
【上游入口与下游输出】构造大平移、非有限输入与常规/异号/160°扭转刚体骨骼，验证 rigid_palette、weighted_rotation、deform 行为。
【线程模型与不变量】纯内存单元测试，无外部资源读取或写盘；绝不静默返回 NaN/Inf 顶点或诊断指标。
【安全修改指南（供人类与轻量 AI 阅读）】修改 dqs.py 乘法顺序或有限性守卫后执行 pytest zenith/mesh/test_l163_dds_volume_dqs_native.py 复验。
"""

from pathlib import Path
import sys

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

ROOT = Path(__file__).resolve().parents[2]
for candidate in (str(ROOT), str(ROOT / "tools"), str(ROOT / "model_viewer_upgrade")):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

from zenith.mesh.dqs import deform, rigid_palette, weighted_rotation
from zenith.mesh.native import Surface


def _make_surface(weights=None, bones=None, positions=None):
    pts = (
        np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
        if positions is None
        else np.asarray(positions, dtype=np.float64)
    )
    normals = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 1.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    faces = np.array([[0, 1, 2]], dtype=np.int64)
    uv = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float64)
    bone_ids = np.array([0], dtype=np.int64) if bones is None else np.asarray(bones, dtype=np.int64)
    if weights is None:
        weights = np.ones((len(pts), len(bone_ids)), dtype=np.float64) / len(bone_ids)
    else:
        weights = np.asarray(weights, dtype=np.float64)
    materials = np.zeros(1, dtype=np.int64)
    return Surface("dqs_overflow_mesh", "test", pts, normals, faces, uv, weights, bone_ids, materials, True)


def _rigid_matrix(quat, translation):
    mat = np.eye(4, dtype=np.float64)
    mat[:3, :3] = Rotation.from_quat(quat).as_matrix()
    mat[:3, 3] = np.asarray(translation, dtype=np.float64)
    return mat


def test_rigid_palette_and_deform_large_translation_no_premature_overflow():
    transforms = np.array([_rigid_matrix([0.5, 0.5, 0.5, 0.5], [1.5e308, 1.5e308, 1.5e308])], dtype=np.float64)
    real, dual, deviation = rigid_palette(transforms)
    assert np.isfinite(real).all()
    assert np.isfinite(dual).all()
    assert np.isfinite(deviation)

    surface = _make_surface(weights=[[1.0], [1.0], [1.0]], bones=[0])
    result, checks = deform(surface, transforms)
    assert np.isfinite(result.positions).all()
    assert np.isfinite(result.normals).all()
    assert all(np.isfinite(value) for value in checks.values())
    assert np.allclose(result.positions, np.full((3, 3), 1.5e308, dtype=np.float64), rtol=1e-12, atol=0.0)


def test_deform_raises_value_error_on_extreme_translation_overflow():
    transforms = np.array([_rigid_matrix([0.5, 0.5, 0.5, 0.5], [1.79e308, 1.79e308, 1.79e308])], dtype=np.float64)
    huge_positions = np.full((3, 3), 1.0e308, dtype=np.float64)
    surface = _make_surface(weights=[[1.0], [1.0], [1.0]], bones=[0], positions=huge_positions)
    with pytest.raises(ValueError, match="Nonfinite DQS deformation output"):
        deform(surface, transforms)


@pytest.mark.parametrize("bad_value", [np.inf, -np.inf, np.nan])
def test_weighted_rotation_rejects_nonfinite_dual(bad_value):
    weights = np.array([[1.0, 0.0], [0.5, 0.5]], dtype=np.float64)
    real = np.array([[0.0, 0.0, 0.0, 1.0], [0.5, 0.5, 0.5, 0.5]], dtype=np.float64)
    dual = np.zeros((2, 4), dtype=np.float64)
    dual[1, 3] = bad_value
    with pytest.raises(ValueError, match="Expected finite dual quaternion palette"):
        weighted_rotation(weights, real, dual)


@pytest.mark.parametrize("bad_value", [np.inf, -np.inf, np.nan])
def test_weighted_rotation_rejects_nonfinite_real(bad_value):
    weights = np.array([[1.0, 0.0], [0.5, 0.5]], dtype=np.float64)
    real = np.array([[0.0, 0.0, 0.0, 1.0], [0.5, 0.5, bad_value, 0.5]], dtype=np.float64)
    dual = np.zeros((2, 4), dtype=np.float64)
    with pytest.raises(ValueError, match="Expected finite dual quaternion palette"):
        weighted_rotation(weights, real, dual)


def test_weighted_rotation_rejects_overflow_during_orthogonalization():
    weights = np.array([[0.5, 0.5]], dtype=np.float64)
    real = np.array([[0.5, 0.5, 0.5, 0.5], [0.5, 0.5, 0.5, 0.5]], dtype=np.float64)
    dual = np.full((2, 4), 1.0e308, dtype=np.float64)
    with pytest.raises(ValueError, match="Nonfinite weighted dual quaternion"):
        weighted_rotation(weights, real, dual)


def test_dqs_rigid_skinning_regression_single_bone_antipodal_and_twist():
    # Single bone exact rigid transform
    mat0 = np.eye(4, dtype=np.float64)
    mat1 = _rigid_matrix(Rotation.from_euler("xyz", [30.0, -45.0, 60.0], degrees=True).as_quat(), [3.5, -2.25, 7.0])
    transforms = np.array([mat0, mat1], dtype=np.float64)
    surface = _make_surface(weights=[[1.0, 0.0], [0.5, 0.5], [0.0, 1.0]], bones=[0, 1])

    result, checks = deform(surface, transforms)
    assert np.isfinite(result.positions).all()
    assert np.isfinite(result.normals).all()
    assert all(np.isfinite(value) for value in checks.values())
    assert np.allclose(result.positions[0], surface.positions[0], atol=1e-12)
    expected_v2 = mat1[:3, :3] @ surface.positions[2] + mat1[:3, 3]
    assert np.allclose(result.positions[2], expected_v2, atol=1e-12)
    assert checks["maxBoundMatrixScaleDeviation"] < 1e-12
    assert checks["maxDualOrthogonalityError"] < 1e-12
    assert checks["maxQuaternionUnitError"] < 1e-12

    # Antipodal hemisphere alignment + 160 degree twist
    q_a = Rotation.from_euler("z", 0.0, degrees=True).as_quat()
    q_b = -Rotation.from_euler("z", 160.0, degrees=True).as_quat()
    real = np.array([q_a, q_b], dtype=np.float64)
    dual = np.zeros((2, 4), dtype=np.float64)
    real_out, dual_out = weighted_rotation(np.array([[0.5, 0.5]], dtype=np.float64), real, dual)
    assert np.isfinite(real_out).all() and np.isfinite(dual_out).all()
    # Halfway along 160 degree z-rotation is 80 degrees
    expected_mid = Rotation.from_euler("z", 80.0, degrees=True).as_matrix()
    actual_mid = Rotation.from_quat(real_out[0]).as_matrix()
    assert np.allclose(actual_mid, expected_mid, atol=1e-12)
