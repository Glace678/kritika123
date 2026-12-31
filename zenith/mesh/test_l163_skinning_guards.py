"""【模块职责】验证 face_rig、dqs、rig 入口的骨骼上下界与位置/平移矩阵有限性守卫。
【上游入口与下游输出】构造最小合成骨架、蒙皮 Surface 与刚体/仿射变换；验证非法输入抛 ValueError 且合法输出不变。
【线程模型与不变量】纯内存单元测试，无外部资源读取或写盘；不改变原蒙皮数学结果。
【安全修改指南（供人类与轻量 AI 阅读）】修改入口守卫后执行 pytest zenith/mesh/test_l163_skinning_guards.py 复验。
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

from zenith.mesh.dqs import deform
from zenith.mesh.face_rig import label_projection
from zenith.mesh.native import Surface
from zenith.mesh.rig import posed


def _sample_surface(positions=None, bones=None):
    pts = (
        np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
        if positions is None
        else np.asarray(positions, dtype=np.float64)
    )
    normals = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 1.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    faces = np.array([[0, 1, 2]], dtype=np.int64)
    uv = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float64)
    weights = np.array([[1.0, 0.0], [0.5, 0.5], [0.0, 1.0]], dtype=np.float64)
    bone_ids = np.array([0, 1], dtype=np.int64) if bones is None else np.asarray(bones, dtype=np.int64)
    materials = np.zeros(1, dtype=np.int64)
    return Surface("guard_mesh", "test", pts, normals, faces, uv, weights, bone_ids, materials, True)


def _sample_transforms():
    transforms = np.repeat(np.eye(4, dtype=np.float64)[None], 2, axis=0)
    transforms[1, :3, :3] = Rotation.from_euler("z", 90.0, degrees=True).as_matrix()
    transforms[1, :3, 3] = np.array([2.0, -3.0, 4.0], dtype=np.float64)
    return transforms


def _sample_spine_and_clip():
    spine = {
        "names": ["Root", "Head", "Jaw", "UnusedLeaf"],
        "hierarchy": [-1, 0, 1, 1],
    }
    clip = {
        "bone_table": ["Root", "Head", "Jaw"],
    }
    return spine, clip


@pytest.mark.parametrize("bad_bone", [999, -1, 3])
def test_face_rig_oob_bone_key_error(bad_bone):
    spine, clip = _sample_spine_and_clip()
    with pytest.raises(ValueError, match="Unbound mesh bone index"):
        label_projection(spine, clip, np.array([0, bad_bone], dtype=np.int64))


def test_face_rig_valid_label_projection_baseline():
    spine, clip = _sample_spine_and_clip()
    ordered, crosswalk, clip_parents, missing = label_projection(
        spine, clip, np.array([1, 2], dtype=np.int64)
    )
    assert ordered == [0, 1, 2]
    assert crosswalk == {0: 0, 1: 1, 2: 2}
    assert np.array_equal(clip_parents, np.array([-1, 0, 1]))
    assert missing == [3]


def test_dqs_deform_rejects_negative_bone_index():
    surface = _sample_surface(bones=[-1, 0])
    transforms = _sample_transforms()
    with pytest.raises(ValueError, match="Skin-compatible native transform required"):
        deform(surface, transforms)


@pytest.mark.parametrize("bad_value", [np.nan, np.inf, -np.inf])
def test_dqs_deform_rejects_nonfinite_positions(bad_value):
    positions = np.array([[bad_value, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    surface = _sample_surface(positions=positions)
    transforms = _sample_transforms()
    with pytest.raises(ValueError, match="Expected finite mesh positions"):
        deform(surface, transforms)


def test_dqs_deform_valid_baseline():
    surface = _sample_surface()
    transforms = _sample_transforms()
    result, checks = deform(surface, transforms)
    assert np.isfinite(result.positions).all()
    assert np.allclose(result.positions[0], surface.positions[0], atol=1e-12)
    expected_v2 = transforms[1, :3, :3] @ surface.positions[2] + transforms[1, :3, 3]
    assert np.allclose(result.positions[2], expected_v2, atol=1e-12)
    assert checks["maxBoundMatrixScaleDeviation"] < 1e-12


@pytest.mark.parametrize("bad_value", [np.nan, np.inf, -np.inf])
def test_rig_posed_rejects_nonfinite_translation_column(bad_value):
    surface = _sample_surface()
    transforms = _sample_transforms()
    transforms[1, 0, 3] = bad_value
    with pytest.raises(ValueError, match="Expected finite skin pose matrices"):
        posed(surface, transforms)


@pytest.mark.parametrize("bad_value", [np.nan, np.inf, -np.inf])
def test_rig_posed_rejects_nonfinite_positions(bad_value):
    positions = np.array([[1.0, bad_value, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    surface = _sample_surface(positions=positions)
    transforms = _sample_transforms()
    with pytest.raises(ValueError, match="Expected finite mesh positions"):
        posed(surface, transforms)


def test_rig_posed_valid_baseline():
    surface = _sample_surface()
    transforms = _sample_transforms()
    result = posed(surface, transforms)
    assert np.isfinite(result.positions).all()
    assert np.allclose(result.positions[0], surface.positions[0], atol=1e-12)
    expected_v2 = transforms[1, :3, :3] @ surface.positions[2] + transforms[1, :3, 3]
    assert np.allclose(result.positions[2], expected_v2, atol=1e-12)
    blended = 0.5 * transforms[0] + 0.5 * transforms[1]
    expected_v1 = blended[:3, :3] @ surface.positions[1] + blended[:3, 3]
    assert np.allclose(result.positions[1], expected_v1, atol=1e-12)
