"""【模块职责】验证 rig.py 与 lod_pose.py 的数值有限性、刚体正交校验及反序列化异常边界。
【上游入口与下游输出】构造内存 ZIP 归档、合成蒙皮 Surface 与作者刚体姿态 JSON，直测公开入口。
【线程模型与不变量】纯内存只读单元测试，无磁盘写入或外部资产依赖；确保合法姿态结果逐位等价。
【安全修改指南（供人类与轻量 AI 阅读）】调整边界校验后须以 -W error::RuntimeWarning 复跑本文件与既有 L163 守卫测试。
"""

import hashlib
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import sys
import warnings
import zipfile

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

ROOT = Path(__file__).resolve().parents[2]
for candidate in (ROOT, ROOT / "tools", ROOT / "model_viewer_upgrade"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from zenith.mesh import lod_pose, rig
from zenith.mesh.native import Surface


def _sample_surface(positions=None, weights=None, bones=None):
    pts = (
        np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
        if positions is None
        else np.asarray(positions, dtype=np.float64)
    )
    normals = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 1.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    faces = np.array([[0, 1, 2]], dtype=np.int64)
    uv = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float64)
    skin_weights = (
        np.array([[1.0, 0.0], [0.5, 0.5], [0.0, 1.0]], dtype=np.float64)
        if weights is None
        else np.asarray(weights, dtype=np.float64)
    )
    bone_ids = np.array([0, 1], dtype=np.int64) if bones is None else np.asarray(bones, dtype=np.int64)
    materials = np.zeros(1, dtype=np.int64)
    return Surface("guard_mesh", "test", pts, normals, faces, uv, skin_weights, bone_ids, materials, True)


def _sample_transforms(extra_bones=0):
    transforms = np.repeat(np.eye(4, dtype=np.float64)[None], 2 + extra_bones, axis=0)
    transforms[1, :3, :3] = Rotation.from_euler("z", 90.0, degrees=True).as_matrix()
    transforms[1, :3, 3] = np.array([2.0, -3.0, 4.0], dtype=np.float64)
    return transforms


def _make_zip(members):
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return stream.getvalue()


def _valid_rig_bundle(header_override=None, extra_source_files=None, omit_member=None):
    bone_bytes = b"BONE0123"
    mesh_bytes = b"MESH0123"
    anim_bytes = b"ANIM0123"
    source_files = {
        "bone": {"filename": "hero.bone", "size": len(bone_bytes), "sha256": hashlib.sha256(bone_bytes).hexdigest()},
        "mesh": {"filename": "hero.mesh", "size": len(mesh_bytes), "sha256": hashlib.sha256(mesh_bytes).hexdigest()},
        "anim": {"filename": "hero.anim", "size": len(anim_bytes), "sha256": hashlib.sha256(anim_bytes).hexdigest()},
    }
    if extra_source_files:
        source_files.update(extra_source_files)
    header = {"fps": 30.0, "counts": {"frame": 1}} if header_override is None else header_override
    doc = {
        "character": "hero",
        "source_files": source_files,
        "skeleton": {"bone_count": 2},
        "animation": {"parsed_anim": header},
        "padding": "x" * 64,
    }
    members = {
        "hero/hero_owner_rig_descriptor.json": json.dumps(doc).encode("utf-8"),
        "hero/hero.bone": bone_bytes,
        "hero/hero.mesh": mesh_bytes,
        "hero/hero.anim": anim_bytes,
    }
    if omit_member is not None:
        members.pop(omit_member, None)
    return _make_zip(members), "hero/hero_owner_rig_descriptor.json"


def _stub_rig_runtime(monkeypatch):
    monkeypatch.setattr(rig, "read_surface", lambda _data: _sample_surface())
    monkeypatch.setattr(
        rig,
        "skeleton",
        lambda _bone, _meta, _clip: (
            [{"name": "Root"}, {"name": "Head"}],
            [-1, 0],
            np.repeat(np.eye(4, dtype=np.float64)[None], 2, axis=0),
            {},
        ),
    )
    monkeypatch.setattr(rig, "animation", lambda _clip, _header, _bones: ((), ([1],), [0]))
    monkeypatch.setattr(rig, "pose", lambda _parents, *_arrays: np.repeat(np.eye(4, dtype=np.float64)[None, None], 2, axis=1))


def _rigid_matrix(angle_deg=0.0, translation=(0.0, 0.0, 0.0)):
    mat = np.eye(4, dtype=np.float64)
    mat[:3, :3] = Rotation.from_euler("z", angle_deg, degrees=True).as_matrix()
    mat[:3, 3] = np.asarray(translation, dtype=np.float64)
    return mat


def _author_payload(frames, timed=False, limits=None):
    doc = {
        "format": "zenith-author-lod-timed-rigid-v1" if timed else "zenith-author-lod-rigid-v1",
        "meshSha256": "m" * 64,
        "bindSha256": "b" * 64,
        "boneIds": [0, 1],
        "frames": frames,
    }
    if timed:
        doc["timesMs"] = [0, 200]
    if limits is not None:
        doc["jointAngleLimitsDegrees"] = limits
    return json.dumps(doc)


@pytest.mark.parametrize("bad_value", [np.inf, -np.inf, np.nan])
def test_rig_posed_nonfinite_bound_transform_no_runtime_warning(bad_value):
    surface = _sample_surface()
    transforms = _sample_transforms()
    transforms[1, 0, 3] = bad_value
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        with pytest.raises(ValueError, match="Expected finite skin pose matrices"):
            rig.posed(surface, transforms)


@pytest.mark.parametrize("bad_value", [np.inf, -np.inf, np.nan])
def test_rig_posed_nonfinite_weights_no_runtime_warning(bad_value):
    weights = np.array([[bad_value, 0.0], [0.5, 0.5], [0.0, 1.0]], dtype=np.float64)
    surface = _sample_surface(weights=weights)
    transforms = _sample_transforms()
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        with pytest.raises(ValueError, match="Expected finite skin pose matrices"):
            rig.posed(surface, transforms)


def test_rig_posed_ignores_nonfinite_unused_bone_slot():
    surface = _sample_surface(bones=[0, 1])
    transforms = _sample_transforms(extra_bones=1)
    transforms[2, 0, 0] = np.nan
    transforms[2, 1, 3] = np.inf
    result = rig.posed(surface, transforms)
    assert np.isfinite(result.positions).all()
    assert np.isfinite(result.normals).all()


def test_rig_posed_rejects_overflow_points_and_singular_linear():
    positions = np.array([[1e200, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    surface = _sample_surface(positions=positions)
    transforms = _sample_transforms()
    transforms[0, :3, :3] = np.eye(3, dtype=np.float64) * 1e200
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        with pytest.raises(ValueError, match="Expected finite posed positions"):
            rig.posed(surface, transforms)

    singular_transforms = _sample_transforms()
    singular_transforms[0, :3, :3] = 0.0
    with pytest.raises(ValueError, match="Singular skin pose matrix"):
        rig.posed(_sample_surface(), singular_transforms)


def test_rig_missing_archive_members_raise_value_error():
    blob, entry = _valid_rig_bundle(omit_member="hero/hero_owner_rig_descriptor.json")
    with zipfile.ZipFile(BytesIO(blob), "r") as bundle:
        with pytest.raises(ValueError, match="Missing archive member"):
            rig.descriptor(bundle, entry)
    with pytest.raises(ValueError, match="Missing archive member"):
        rig.load(BytesIO(blob), entry)

    blob_missing_bone, entry = _valid_rig_bundle(omit_member="hero/hero.bone")
    with zipfile.ZipFile(BytesIO(blob_missing_bone), "r") as bundle:
        info = {"filename": "hero.bone", "size": 8, "sha256": hashlib.sha256(b"BONE0123").hexdigest()}
        with pytest.raises(ValueError, match="Missing archive member"):
            rig.checked_member(bundle, PurePosixPath("hero"), info)
    with pytest.raises(ValueError, match="Missing archive member"):
        rig.load(BytesIO(blob_missing_bone), entry)


@pytest.mark.parametrize(
    "header_override",
    [
        "not-a-dict",
        {"fps": 30.0, "counts": "not-a-dict"},
        {"fps": 30.0, "counts": {"frame": True}},
        {"fps": 30.0, "counts": {"frame": "1"}},
        {"fps": True, "counts": {"frame": 1}},
        {"fps": None, "counts": {"frame": 1}},
        {"fps": "bad", "counts": {"frame": 1}},
        {"counts": {"frame": 1}},
    ],
)
def test_rig_load_rejects_malformed_header(monkeypatch, header_override):
    _stub_rig_runtime(monkeypatch)
    blob, entry = _valid_rig_bundle(header_override=header_override)
    with pytest.raises(ValueError):
        rig.load(BytesIO(blob), entry)


@pytest.mark.parametrize(
    "extra_source_files",
    [
        {"extra": "not-a-dict"},
        {"extra": {"filename": "x.bin"}},
        {"extra": {"sha256": 12345}},
    ],
)
def test_rig_load_rejects_malformed_source_files_entry(monkeypatch, extra_source_files):
    _stub_rig_runtime(monkeypatch)
    blob, entry = _valid_rig_bundle(extra_source_files=extra_source_files)
    with pytest.raises(ValueError):
        rig.load(BytesIO(blob), entry)


def test_lod_pose_authored_transforms_rejects_zero_and_shear_without_timing():
    eye = _rigid_matrix(0.0).tolist()
    zero = np.zeros((4, 4), dtype=np.float64).tolist()
    zero_affine = np.zeros((4, 4), dtype=np.float64)
    zero_affine[3, 3] = 1.0
    shear = np.eye(4, dtype=np.float64)
    shear[0, 1] = 0.5

    for bad_matrix in (zero, zero_affine.tolist(), shear.tolist()):
        raw = _author_payload([[eye, eye], [eye, bad_matrix]], timed=False, limits=None)
        with pytest.raises(ValueError):
            lod_pose.authored_transforms(raw, "m" * 64, "b" * 64, [0, 1])


@pytest.mark.parametrize(
    "raw",
    [
        None,
        123,
        "{not-json",
        _author_payload({"bad": 1}),
        _author_payload([[1, 2], [3]]),
    ],
)
def test_lod_pose_authored_transforms_deser_errors_raise_value_error(raw):
    with pytest.raises(ValueError):
        lod_pose.authored_transforms(raw, "m" * 64, "b" * 64, [0, 1])


def test_lod_pose_authored_transforms_valid_rigid_baseline():
    f0 = [_rigid_matrix(0.0).tolist(), _rigid_matrix(0.0).tolist()]
    f1 = [_rigid_matrix(0.0).tolist(), _rigid_matrix(45.0, (0.5, -0.25, 0.1)).tolist()]
    values, times = lod_pose.authored_transforms(_author_payload([f0, f1]), "m" * 64, "b" * 64, [0, 1])
    assert times is None
    assert values.shape == (2, 2, 4, 4)
    assert np.allclose(values[1, 1], _rigid_matrix(45.0, (0.5, -0.25, 0.1)), atol=1e-12)

    timed_values, timed_ms = lod_pose.authored_transforms(
        _author_payload([f0, f1], timed=True, limits=[10, 60]), "m" * 64, "b" * 64, [0, 1]
    )
    assert timed_ms == [0, 50, 100, 150, 200]
    assert timed_values.shape == (5, 2, 4, 4)


def test_lod_pose_restore_rejects_malformed_types_and_preserves_valid_baseline():
    model = _sample_surface()
    valid_row = lod_pose.pose_arrays(model)

    for bad_frame in ({"bad": 1}, 123, None, [valid_row, valid_row]):
        with pytest.raises(ValueError):
            lod_pose.restore_poses([model], [bad_frame, [valid_row]])
        with pytest.raises(ValueError):
            lod_pose.one_restored_pose([model], bad_frame)

    for bad_row in (
        {"positions": {"bad": 1}, "normals": valid_row["normals"]},
        {"positions": valid_row["positions"], "normals": "bad"},
        {"positions": [[1.0, 2.0], [3.0]], "normals": valid_row["normals"]},
    ):
        with pytest.raises(ValueError):
            lod_pose.restore_surface(model, bad_row)
        with pytest.raises(ValueError):
            lod_pose.restore_poses([model], [[bad_row], [valid_row]])

    restored = lod_pose.restore_poses([model], [[valid_row], [valid_row]])
    assert len(restored) == 2
    assert np.allclose(restored[0][0].positions, model.positions, atol=1e-12)
    assert np.allclose(restored[0][0].normals, model.normals, atol=1e-12)
