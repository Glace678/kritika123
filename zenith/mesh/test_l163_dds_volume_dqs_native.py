"""【模块职责】验证 DQS 大平移先缩放避免过早溢出，以及 rigid_palette/weighted_rotation/deform 全链路有限性守卫。
【上游入口与下游输出】构造合成刚体矩阵、对偶四元数与蒙皮 Surface；验证极端输入不静默产生 NaN/Inf 且常规蒙皮精度回归通过。
【线程模型与不变量】纯内存单元测试，无外部资源读取或写盘；不改变原版角色骨骼变形数学语义。
【安全修改指南（供人类与轻量 AI 阅读）】修改 dqs.py 乘法顺序或有限性校验后执行 pytest zenith/mesh/test_l163_dds_volume_dqs_native.py 复验。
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


def _single_bone_surface(positions=None):
    pts = (
        np.array([[0.0, 0.0, 0.0], [1.0, 2.0, -1.0]], dtype=np.float64)
        if positions is None
        else np.asarray(positions, dtype=np.float64)
    )
    normals = np.repeat(np.array([[0.0, 0.0, 1.0]], dtype=np.float64), len(pts), axis=0)
    faces = np.zeros((1, 3), dtype=np.int64)
    uv = np.zeros((len(pts), 2), dtype=np.float64)
    weights = np.ones((len(pts), 1), dtype=np.float64)
    bones = np.array([0], dtype=np.int64)
    materials = np.zeros(1, dtype=np.int64)
    return Surface("dqs_guard_mesh", "test", pts, normals, faces, uv, weights, bones, materials, True)


def _large_translation_transform(translation_xyz):
    transform = np.eye(4, dtype=np.float64)[None].copy()
    transform[0, :3, :3] = Rotation.from_quat([0.5, 0.5, 0.5, 0.5]).as_matrix()
    transform[0, :3, 3] = np.asarray(translation_xyz, dtype=np.float64)
    return transform


def test_rigid_palette_and_deform_large_finite_translation_no_premature_overflow():
    transforms = _large_translation_transform([1.5e308, 1.5e308, 1.5e308])
    real, dual, deviation = rigid_palette(transforms)
    assert np.isfinite(real).all()
    assert np.isfinite(dual).all()
    assert np.isfinite(deviation)

    surface = _single_bone_surface(positions=[[0.0, 0.0, 0.0], [1.0, -2.0, 3.0]])
    try:
        result, checks = deform(surface, transforms)
    except ValueError:
        return
    assert np.isfinite(result.positions).all()
    assert np.isfinite(result.normals).all()
    assert all(np.isfinite(value) for value in checks.values())
    assert np.allclose(result.positions[0], transforms[0, :3, 3], rtol=1e-12, atol=0.0)


def test_deform_extreme_overflow_raises_controlled_value_error():
    transforms = _large_translation_transform([1.7e308, 1.7e308, 1.7e308])
    surface = _single_bone_surface(positions=[[1.0e308, 1.0e308, 1.0e308]])
    with pytest.raises(ValueError, match="nonfinite"):
        deform(surface, transforms)


@pytest.mark.parametrize("bad_value", [np.inf, -np.inf, np.nan])
def test_weighted_rotation_rejects_nonfinite_dual(bad_value):
    weights = np.array([[1.0]], dtype=np.float64)
    real = np.array([[0.5, 0.5, 0.5, 0.5]], dtype=np.float64)
    dual = np.array([[0.0, 0.0, 0.0, bad_value]], dtype=np.float64)
    with pytest.raises(ValueError, match="Expected finite dual quaternion palette"):
        weighted_rotation(weights, real, dual)


@pytest.mark.parametrize("bad_value", [np.inf, -np.inf, np.nan])
def test_weighted_rotation_rejects_nonfinite_real(bad_value):
    weights = np.array([[1.0]], dtype=np.float64)
    real = np.array([[bad_value, 0.5, 0.5, 0.5]], dtype=np.float64)
    dual = np.zeros((1, 4), dtype=np.float64)
    with pytest.raises(ValueError, match="Expected finite dual quaternion palette"):
        weighted_rotation(weights, real, dual)


def test_weighted_rotation_rejects_overflow_during_orthogonalization():
    weights = np.array([[1.0]], dtype=np.float64)
    real = np.array([[0.5, 0.5, 0.5, 0.5]], dtype=np.float64)
    dual = np.array([[1.5e308, 1.5e308, 1.5e308, 1.5e308]], dtype=np.float64)
    with pytest.raises(ValueError, match="Nonfinite weighted dual quaternion"):
        weighted_rotation(weights, real, dual)


def test_regular_rigid_skinning_accuracy_and_antipodal_invariance():
    transforms = np.repeat(np.eye(4, dtype=np.float64)[None], 2, axis=0)
    transforms[1, :3, :3] = Rotation.from_euler("z", 160.0, degrees=True).as_matrix()
    transforms[1, :3, 3] = np.array([1.25, -2.5, 3.75], dtype=np.float64)

    pts = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float64)
    normals = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float64)
    faces = np.array([[0, 1, 2]], dtype=np.int64)
    uv = np.zeros((3, 2), dtype=np.float64)
    weights = np.array([[1.0, 0.0], [0.0, 1.0], [0.5, 0.5]], dtype=np.float64)
    bones = np.array([0, 1], dtype=np.int64)
    surface = Surface("dqs_reg", "test", pts, normals, faces, uv, weights, bones, np.zeros(1, dtype=np.int64), True)

    result, checks = deform(surface, transforms)
    assert np.allclose(result.positions[0], pts[0], atol=1e-12)
    expected_v1 = transforms[1, :3, :3] @ pts[1] + transforms[1, :3, 3]
    assert np.allclose(result.positions[1], expected_v1, atol=1e-12)
    assert all(np.isfinite(value) for value in checks.values())
    assert checks["maxDualOrthogonalityError"] < 1e-12
    assert checks["maxQuaternionUnitError"] < 1e-12

    real, dual, _ = rigid_palette(transforms)
    base_real, base_dual = weighted_rotation(weights, real, dual)
    flipped_real, flipped_dual = weighted_rotation(
        weights,
        np.array([real[0], -real[1]]),
        np.array([dual[0], -dual[1]]),
    )
    assert np.allclose(base_real[0], flipped_real[0], atol=1e-12)
    assert np.allclose(base_real[1], -flipped_real[1], atol=1e-12)
    assert np.allclose(base_dual[1], -flipped_dual[1], atol=1e-12)
    assert np.allclose(base_real[2], flipped_real[2], atol=1e-12)
    assert np.allclose(base_dual[2], flipped_dual[2], atol=1e-12)
