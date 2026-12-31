"""【模块职责】验证 rig/loose/face_rig 解析边界在畸形输入下只抛受控异常且合法基线不变。
【上游入口与下游输出】构造内存 ZIP、JSON 与合成 FE126/SB4 字节流，直测三个模块公开入口。
【线程模型与不变量】纯内存与临时目录只读测试，不修改游戏资产、不依赖外部私有样本。
【安全修改指南（供人类与轻量 AI 阅读）】每次新增解析边界同步补充负例与合法基线对照。
"""

import hashlib
from io import BytesIO
import json
from pathlib import Path
import struct
import sys
import zipfile

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT, ROOT / "tools", ROOT / "model_viewer_upgrade"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from p9_sb4 import Entry, Node
from zenith.mesh import face_rig, loose, rig
from zenith.mesh.native import Surface


def _pack_fe126(payload, root_node, version=5):
    buf = bytearray(payload)
    while len(buf) <= 20:
        buf.append(0)
    cut = len(buf)
    struct.pack_into("<II", buf, 0, 0xFE126, cut)
    struct.pack_into("<I", buf, 12, version)
    return bytes(buf) + bytes(root_node.dump())


def _append_utf16(buf, text):
    off = len(buf)
    raw = (text + "\0").encode("utf-16le")
    buf.extend(struct.pack("<I", len(raw)))
    buf.extend(raw)
    return off


def _append_u32(buf, value):
    off = len(buf)
    buf.extend(struct.pack("<I", value))
    return off


def _build_bone_blob(names=("Root", "Head"), empty_children=False, empty_matrix_entries=False):
    buf = bytearray(24)
    name_offs = tuple(_append_utf16(buf, name) for name in names)
    mat_offs = []
    for idx in range(len(names)):
        mat_offs.append(len(buf))
        buf.extend(b"\x00" * 12)
        ty = float(idx + 1)
        row_major = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, ty, 0.0, 1.0)
        buf.extend(struct.pack("<16f", *row_major))
    rel_offs = []
    for idx in range(len(names)):
        rel_offs.append(len(buf))
        buf.extend(struct.pack("<i", idx - 1))
    zeros = (0,) * len(names)
    n_node = Node([Entry(1, 0, name_offs, zeros)], [])
    m_entries = [] if empty_matrix_entries else [Entry(2, 0, tuple(mat_offs), zeros)]
    m_node = Node(m_entries, [])
    h_node = Node([Entry(3, 0, tuple(rel_offs), zeros)], [])
    children = [] if empty_children else [n_node, m_node, h_node]
    root = Node([Entry(33094894, 0, (), ())], [Node([], children)])
    return _pack_fe126(buf, root, version=5)


def _append_stream(buf, values, nested, variant_hash, declared_count):
    off = len(buf)
    if nested:
        buf.extend(struct.pack("<4I", variant_hash, 0, 0, declared_count))
    raw = np.asarray(values, dtype="<f4").tobytes()
    buf.extend(struct.pack("<I", len(raw)))
    buf.extend(raw)
    return off


def _anim_streams(buf, nested):
    streams = {
        "static_rot": ([[0.0, 0.0, 0.0, 1.0]], 1, loose.LAYOUTS["rot"][1]),
        "dyn_rot": ([[0.0, 0.0, 0.0, 1.0], [0.0, 0.0, 0.09983342, 0.99500417]], 2, loose.LAYOUTS["rot"][1]),
        "static_pos": ([[0.0, 1.0, 0.0]], 1, loose.LAYOUTS["pos"][1]),
        "dyn_pos": ([[0.0, 1.0, 0.0], [0.0, 1.2, 0.0]], 2, loose.LAYOUTS["pos"][1]),
        "static_scale": ([[1.0, 1.0, 1.0]], 1, loose.LAYOUTS["scale"][1]),
        "dyn_scale": ([[1.0, 1.0, 1.0], [1.0, 1.0, 1.0]], 2, loose.LAYOUTS["scale"][1]),
    }
    return {
        loose.CHANNELS[key]: _append_stream(buf, vals, nested, vhash, count)
        for key, (vals, count, vhash) in streams.items()
    }


def _build_anim_blob(names=("Root", "Head"), version=5, corrupt=None):
    nested = version == 6
    buf = bytearray(24)
    name_offs = tuple(_append_utf16(buf, name) for name in names)
    tags = {}
    counts = {"bone": len(names), "frame": 2, "start_looping": 0, "end_looping": 1,
              "after_stop": 0, "dyn_rot": 1, "dyn_pos": 1, "dyn_scale": 1}
    for key, label in loose.COUNTS.items():
        tags[label] = _append_u32(buf, counts[key])
    if not nested:
        for label in loose.STATIC.values():
            tags[label] = _append_u32(buf, 1)
    tags.update(_anim_streams(buf, nested))
    tags[12444261] = len(buf)
    buf.extend(struct.pack("<f", 30.0))
    tags[8448793] = _append_u32(buf, 0)
    if corrupt == "remap_oob":
        tags[30362205] = _append_u32(buf, len(names) * 4)
    else:
        tags[30362205] = _append_u32(buf, len(names) * 4)
        buf.extend(struct.pack("<2I", 0, (512 << 20) | (512 << 10) | 512))
    if corrupt == "missing_tag":
        tags.pop(12444261)
    entries = [Entry(h, 0, (off,), (0,)) for h, off in tags.items()]
    if corrupt == "empty_vec_a":
        entries.append(Entry(999999, 0, (), ()))
    bone_node = Node([Entry(1, 0, name_offs, (0,) * len(names))], [])
    links_node = Node([], [Node([], []) for _ in names])
    if corrupt == "empty_children":
        children = []
    elif corrupt == "missing_links":
        children = [Node([], []), bone_node]
    else:
        children = [Node([], []), bone_node, links_node]
    root = Node([Entry(8246869, 0, (), ())], [Node(entries, children)])
    return _pack_fe126(buf, root, version=version)


def _dummy_surface():
    positions = np.array([[0.0, 1.0, 0.0], [1.0, 1.0, 0.0], [0.0, 2.0, 0.0]], dtype=np.float64)
    normals = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 1.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    faces = np.array([[0, 1, 2]], dtype=np.int64)
    uv = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float64)
    weights = np.array([[1.0, 0.0], [0.5, 0.5], [0.0, 1.0]], dtype=np.float64)
    bones = np.array([0, 1], dtype=np.int64)
    materials = np.array([0], dtype=np.int64)
    return Surface("face", "0" * 64, positions, normals, faces, uv, weights, bones, materials, True)


def _make_zip(members, compress=zipfile.ZIP_STORED):
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w", compression=compress) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return stream.getvalue()


def _corrupt_deflate_zip(member_name, payload):
    raw = bytearray(_make_zip({member_name: payload}, compress=zipfile.ZIP_DEFLATED))
    with zipfile.ZipFile(BytesIO(raw), "r") as zf:
        info = zf.getinfo(member_name)
    name_len = struct.unpack_from("<H", raw, info.header_offset + 26)[0]
    extra_len = struct.unpack_from("<H", raw, info.header_offset + 28)[0]
    data_start = info.header_offset + 30 + name_len + extra_len
    data_end = data_start + info.compress_size
    for idx in range(data_start, min(data_start + 16, data_end)):
        raw[idx] ^= 0xFF
    return bytes(raw)


def _descriptor_payload(bone_blob, anim_blob, mesh_blob):
    spine = loose.bone_metadata(bone_blob)
    clip = loose.metadata(anim_blob)
    return {
        "character": "hero",
        "source_files": {
            "bone": {"filename": "hero.bone", "size": len(bone_blob), "sha256": hashlib.sha256(bone_blob).hexdigest()},
            "anim": {"filename": "hero.anim", "size": len(anim_blob), "sha256": hashlib.sha256(anim_blob).hexdigest()},
            "mesh": {"filename": "hero.mesh", "size": len(mesh_blob), "sha256": hashlib.sha256(mesh_blob).hexdigest()},
        },
        "skeleton": spine,
        "animation": {"parsed_anim": clip},
    }


def test_corrupted_deflate_zip_raises_controlled_error():
    payload = b"{" + b'"k": "v", ' * 60 + b'"end": 1}'
    bad_zip = _corrupt_deflate_zip("hero/hero_owner_rig_descriptor.json", payload)
    with zipfile.ZipFile(BytesIO(bad_zip), "r") as bundle:
        with pytest.raises((ValueError, zipfile.BadZipFile)):
            rig.descriptor(bundle, "hero/hero_owner_rig_descriptor.json")
    bad_member = _corrupt_deflate_zip("hero/hero.bone", b"A" * 512)
    info = {"filename": "hero.bone", "size": 512, "sha256": hashlib.sha256(b"A" * 512).hexdigest()}
    with zipfile.ZipFile(BytesIO(bad_member), "r") as bundle:
        with pytest.raises((ValueError, zipfile.BadZipFile)):
            rig.checked_member(bundle, Path("hero"), info)


def test_deeply_nested_and_non_dict_descriptor_json():
    deep_list = ("[" * 10000 + "]" * 10000).encode("utf-8")
    deep_obj = ('{"a":' * 10000 + "1" + "}" * 10000).encode("utf-8")
    non_dict_root = ("[" + "1," * 100 + "1]").encode("utf-8")
    bad_sources = json.dumps({"character": "hero", "source_files": [], "pad": "x" * 160}).encode("utf-8")
    for raw in (deep_list, deep_obj, non_dict_root, bad_sources):
        blob = _make_zip({"hero/hero_owner_rig_descriptor.json": raw})
        with zipfile.ZipFile(BytesIO(blob), "r") as bundle:
            with pytest.raises(ValueError):
                rig.descriptor(bundle, "hero/hero_owner_rig_descriptor.json")


def test_truncated_two_byte_fe126_raises_value_error(monkeypatch):
    tiny = b"\x26\xfe"
    with pytest.raises(ValueError):
        loose.bone_metadata(tiny)
    with pytest.raises(ValueError):
        loose.metadata(tiny)
    with pytest.raises(ValueError):
        face_rig.linked_parents(tiny, ["Root"], np.array([-1]))
    with pytest.raises(ValueError):
        face_rig.selected_tracks(tiny, {"remapping": [0]}, np.array([0]))
    valid_bone = _build_bone_blob()
    valid_anim = _build_anim_blob()
    spine = loose.bone_metadata(valid_bone)
    clip = loose.metadata(valid_anim)
    with pytest.raises(ValueError):
        face_rig.project_pose(tiny, valid_anim, spine, clip, _dummy_surface(), "Head")
    desc = _descriptor_payload(valid_bone, valid_anim, b"mesh")
    desc["source_files"]["bone"] = {"filename": "hero.bone", "size": 2, "sha256": hashlib.sha256(tiny).hexdigest()}
    desc_bytes = json.dumps(desc).encode("utf-8")
    archive = _make_zip({
        "hero/hero_owner_rig_descriptor.json": desc_bytes,
        "hero/hero.bone": tiny,
        "hero/hero.anim": valid_anim,
        "hero/hero.mesh": b"mesh",
    })
    monkeypatch.setattr(rig, "read_surface", lambda _data: _dummy_surface())
    with pytest.raises(ValueError):
        rig.load(BytesIO(archive), "hero/hero_owner_rig_descriptor.json")


def test_loose_empty_nodes_oob_remap_and_missing_tag():
    with pytest.raises(ValueError):
        loose.bone_metadata(_build_bone_blob(empty_children=True))
    with pytest.raises(ValueError):
        loose.bone_metadata(_build_bone_blob(empty_matrix_entries=True))
    with pytest.raises(ValueError):
        loose.metadata(_build_anim_blob(corrupt="empty_children"))
    with pytest.raises(ValueError):
        loose.metadata(_build_anim_blob(corrupt="remap_oob"))
    with pytest.raises(ValueError, match="Missing required SB4 tag"):
        loose.metadata(_build_anim_blob(corrupt="missing_tag"))
    counts = {"bone": 2, "frame": 2, "dyn_rot": 1}
    with pytest.raises(ValueError):
        loose.field_metadata(b"\x00" * 32, "dyn_rot", 28, dict(counts), True, 32)
    with pytest.raises(ValueError):
        loose.field_metadata(b"\x00" * 32, "dyn_rot", 30, dict(counts), False, 32)


def test_face_rig_empty_nodes_and_empty_vec_a():
    valid_bone = _build_bone_blob()
    valid_anim = _build_anim_blob()
    spine = loose.bone_metadata(valid_bone)
    clip = loose.metadata(valid_anim)
    with pytest.raises(ValueError):
        face_rig.linked_parents(_build_anim_blob(corrupt="missing_links"), clip["bone_table"], np.array([-1, 0]))
    with pytest.raises(ValueError):
        face_rig.selected_tracks(_build_anim_blob(corrupt="empty_vec_a"), clip, np.array([0, 1]))
    with pytest.raises(ValueError):
        face_rig.project_pose(_build_bone_blob(empty_matrix_entries=True), valid_anim, spine, clip,
                              _dummy_surface(), "Head")


def test_valid_baseline_rig_loose_and_face_rig(monkeypatch):
    valid_bone = _build_bone_blob()
    for version in (5, 6):
        valid_anim = _build_anim_blob(version=version)
        spine = loose.bone_metadata(valid_bone)
        clip = loose.metadata(valid_anim)
        assert spine["bone_count"] == 2
        assert spine["names"] == ["Root", "Head"]
        assert clip["counts"]["frame"] == 2
        assert clip["fps"] == pytest.approx(30.0)
        desc = _descriptor_payload(valid_bone, valid_anim, b"mesh")
        archive = _make_zip({
            "hero/hero_owner_rig_descriptor.json": json.dumps(desc).encode("utf-8"),
            "hero/hero.bone": valid_bone,
            "hero/hero.anim": valid_anim,
            "hero/hero.mesh": b"mesh",
        })
        monkeypatch.setattr(rig, "read_surface", lambda _data: _dummy_surface())
        motion = rig.load(BytesIO(archive), "hero/hero_owner_rig_descriptor.json")
        assert motion.bone_names == ("Root", "Head")
        assert motion.skin.shape == (2, 2, 4, 4)
        assert np.isfinite(motion.skin).all()
        frame1 = rig.mesh_at(motion, 1)
        assert np.isfinite(frame1.positions).all()
        assert np.isfinite(frame1.normals).all()
        face_motion = face_rig.project_pose(valid_bone, valid_anim, spine, clip, _dummy_surface(), "Head")
        assert face_motion.bone_names == ("Root", "Head")
        assert face_motion.skin.shape == (2, 2, 4, 4)
        assert np.isfinite(face_motion.skin).all()
