"""【模块职责】验证 zenith.mesh.lod_preview 的加密位拦截、ZIP/JSON 异常收敛与多层字典结构校验。
【上游入口与下游输出】构造内存四级作者 LOD 包（v1–v5）及各类加密/损坏/畸形负例，直测 lod_preview 与只读 reply_lod 路径。
【线程模型与不变量】纯内存测试，不写入仓库或游戏资产目录；确保合法四级 LOD 输出与修改前逐元素一致。
【安全修改指南（供人类与轻量 AI 阅读）】新增任何预览包版本或校验字段时，同步补充异常负例与合法基线对照。
"""

from hashlib import sha256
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

from zenith.mesh import lod_preview

LEVEL_TRIANGLES = (20, 10, 5, 2)


def _sample_png():
    header = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    ihdr_body = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    return header + ihdr_body + b"\x00" * 16


def _sample_surface(triangles, with_slots=False):
    vertex_count = triangles + 2
    angles = np.linspace(0.0, 2.0 * np.pi, vertex_count, endpoint=False)
    positions = np.column_stack((np.cos(angles), np.sin(angles), np.zeros(vertex_count)))
    normals = np.tile(np.array([[0.0, 0.0, 1.0]]), (vertex_count, 1))
    uv = np.column_stack((
        (positions[:, 0] + 1.0) * 0.5,
        (positions[:, 1] + 1.0) * 0.5,
    ))
    faces = np.array([[0, idx + 1, idx + 2] for idx in range(triangles)], dtype=np.int64)
    surface = {"positions": positions, "indices": faces, "uv": uv, "normals": normals}
    if with_slots:
        surface["materialIds"] = np.array([idx % 2 for idx in range(triangles)], dtype=np.int64)
    return surface


def _sample_poses(surfaces, frame_count):
    frames = []
    for step in range(frame_count):
        offset = np.array([0.05 * step, 0.0, 0.0])
        frame = [
            {
                "positions": (surface["positions"] + offset).tolist(),
                "normals": surface["normals"].tolist(),
            }
            for surface in surfaces
        ]
        frames.append(frame)
    return frames


def _build_bundle_members(rigged=False, with_texture=False, with_poses=False, timed=False, with_slots=False):
    surfaces = [_sample_surface(tri, with_slots=with_slots) for tri in LEVEL_TRIANGLES]
    members = {}
    digests = {}
    receipt_levels = []
    for name, ratio, tri, surface in zip(lod_preview.LEVELS, lod_preview.RATIOS, LEVEL_TRIANGLES, surfaces, strict=True):
        member_name = name + ".json"
        members[member_name] = lod_preview.encode({key: surface[key].tolist() for key in lod_preview.FIELDS})
        digests[member_name] = sha256(members[member_name]).hexdigest()
        receipt_levels.append({"id": name, "targetRatio": ratio, "triangles": tri})
    receipt = {"complete": True, "meshSha256": "a" * 64, "levels": receipt_levels}
    if rigged:
        receipt["bindSha256"] = "b" * 64
    manifest = {"format": lod_preview.FORMAT, "levels": digests, "scope": "bind-pose" if rigged else "static"}
    if with_texture:
        png = _sample_png()
        members[lod_preview.TEXTURE] = png
        receipt["textureSha256"] = sha256(png).hexdigest()
        manifest["format"] = lod_preview.TEXTURED
    if with_poses:
        poses = _sample_poses(surfaces, 3 if timed else 2)
        receipt["poseSha256"] = "c" * 64
        if timed:
            members[lod_preview.POSES] = lod_preview.encode({"timesMs": [0, 50, 100], "frames": poses})
            manifest["format"] = lod_preview.TIMED
        else:
            members[lod_preview.POSES] = lod_preview.encode(poses)
            manifest["format"] = lod_preview.ANIMATED
        manifest["posesSha256"] = sha256(members[lod_preview.POSES]).hexdigest()
    if with_slots:
        members[lod_preview.SLOTS] = lod_preview.encode([s["materialIds"].tolist() for s in surfaces])
        manifest["slotsSha256"] = sha256(members[lod_preview.SLOTS]).hexdigest()
        manifest["format"] = lod_preview.SLOTTED
    members["receipt.json"] = lod_preview.encode(receipt)
    manifest["receiptSha256"] = sha256(members["receipt.json"]).hexdigest()
    members["preview.json"] = lod_preview.encode(manifest)
    return members, surfaces, receipt, manifest


def _pack_zip(members, compress=zipfile.ZIP_STORED):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=compress) as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)
    return buf.getvalue()


def _patch_flag_bits(raw_zip, target_name, local=False, central=False):
    buf = bytearray(raw_zip)
    target = target_name.encode("utf-8")
    if local:
        pos = 0
        while (idx := buf.find(b"PK\x03\x04", pos)) >= 0:
            name_len = struct.unpack_from("<H", buf, idx + 26)[0]
            if bytes(buf[idx + 30:idx + 30 + name_len]) == target:
                flags = struct.unpack_from("<H", buf, idx + 6)[0]
                struct.pack_into("<H", buf, idx + 6, flags | 0x1)
            pos = idx + 4
    if central:
        pos = 0
        while (idx := buf.find(b"PK\x01\x02", pos)) >= 0:
            name_len = struct.unpack_from("<H", buf, idx + 28)[0]
            if bytes(buf[idx + 46:idx + 46 + name_len]) == target:
                flags = struct.unpack_from("<H", buf, idx + 8)[0]
                struct.pack_into("<H", buf, idx + 8, flags | 0x1)
            pos = idx + 4
    return bytes(buf)


def _corrupt_member_crc(raw_zip, target_name):
    buf = bytearray(raw_zip)
    with zipfile.ZipFile(BytesIO(buf), "r") as archive:
        info = archive.getinfo(target_name)
    name_len = struct.unpack_from("<H", buf, info.header_offset + 26)[0]
    extra_len = struct.unpack_from("<H", buf, info.header_offset + 28)[0]
    data_start = info.header_offset + 30 + name_len + extra_len
    buf[data_start] ^= 0xFF
    return bytes(buf)


def test_encrypted_zip_members_rejected_as_value_error():
    members, _, _, _ = _build_bundle_members()
    valid_zip = _pack_zip(members)
    for local, central in ((True, True), (False, True), (True, False)):
        encrypted = _patch_flag_bits(valid_zip, "preview.json", local=local, central=central)
        with pytest.raises(ValueError, match="Encrypted"):
            lod_preview.load(encrypted)


def test_reply_lod_returns_422_for_encrypted_zip():
    import zenith_geometry

    members, _, _, _ = _build_bundle_members()
    encrypted = _patch_flag_bits(_pack_zip(members), "preview.json", local=True, central=True)
    captured = {}

    class _DummyHandler:
        def reply(self, body, content_type, status):
            captured["body"] = body
            captured["content_type"] = content_type
            captured["status"] = status

    assert zenith_geometry.reply_lod(_DummyHandler(), encrypted) is True
    assert captured["status"] == 422
    assert captured["content_type"] == "application/json"
    assert "error" in json.loads(captured["body"])


def test_corrupt_crc_non_zip_empty_and_non_bytes_raise_value_error():
    members, _, _, _ = _build_bundle_members()
    valid_zip = _pack_zip(members)
    with pytest.raises(ValueError):
        lod_preview.load(_corrupt_member_crc(valid_zip, "preview.json"))
    with pytest.raises(ValueError):
        lod_preview.load(_corrupt_member_crc(valid_zip, "lod0.json"))
    for bad in (b"", b"not-a-zip-file", valid_zip[:24], None, "not-bytes", 12345):
        with pytest.raises(ValueError):
            lod_preview.load(bad)


def test_corrupt_texture_crc_and_bad_texture_digest_raise_value_error():
    members, _, receipt, _ = _build_bundle_members(with_texture=True)
    with pytest.raises(ValueError):
        lod_preview.load(_corrupt_member_crc(_pack_zip(members), lod_preview.TEXTURE))
    for bad_digest in (None, 123, [], "not-a-sha256"):
        bad_members = dict(members)
        bad_receipt = dict(receipt)
        if bad_digest is None:
            bad_receipt.pop("textureSha256", None)
        else:
            bad_receipt["textureSha256"] = bad_digest
        bad_members["receipt.json"] = lod_preview.encode(bad_receipt)
        manifest = json.loads(bad_members["preview.json"])
        manifest["receiptSha256"] = sha256(bad_members["receipt.json"]).hexdigest()
        bad_members["preview.json"] = lod_preview.encode(manifest)
        with pytest.raises(ValueError):
            lod_preview.load(_pack_zip(bad_members))


def test_invalid_utf8_and_deep_recursion_json_raise_value_error():
    members, _, _, _ = _build_bundle_members()
    bad_utf8 = dict(members, **{"preview.json": b"\xff\xfe\x80truncated"})
    with pytest.raises(ValueError):
        lod_preview.load(_pack_zip(bad_utf8))
    deep_json = ("[" * 5000 + "]" * 5000).encode("utf-8")
    deep_members = dict(members, **{"preview.json": deep_json})
    with pytest.raises(ValueError):
        lod_preview.load(_pack_zip(deep_members))


def test_malformed_preview_manifest_structures_raise_value_error():
    members, _, _, manifest = _build_bundle_members()
    bad_manifests = [
        [],
        {},
        {**manifest, "receiptSha256": 12345},
        {**manifest, "receiptSha256": None},
        {**manifest, "levels": ["not-a-dict"]},
        {**manifest, "levels": {k: 999 for k in manifest["levels"]}},
    ]
    for bad in bad_manifests:
        mutated = dict(members, **{"preview.json": lod_preview.encode(bad)})
        with pytest.raises(ValueError):
            lod_preview.load(_pack_zip(mutated))


def test_malformed_receipt_structures_raise_value_error():
    members, _, receipt, manifest = _build_bundle_members()
    bad_receipts = [
        [],
        {},
        {**receipt, "complete": 1},
        {**receipt, "meshSha256": 12345},
        {**receipt, "levels": 4},
        {**receipt, "levels": ["bad", "bad", "bad", "bad"]},
        {**receipt, "levels": [{**row, "triangles": True} for row in receipt["levels"]]},
        {**receipt, "levels": [{k: v for k, v in row.items() if k != "triangles"} for row in receipt["levels"]]},
        {**receipt, "levels": [{**row, "targetRatio": True} for row in receipt["levels"]]},
    ]
    for bad in bad_receipts:
        mutated = dict(members)
        mutated["receipt.json"] = lod_preview.encode(bad)
        bad_manifest = dict(manifest, receiptSha256=sha256(mutated["receipt.json"]).hexdigest())
        mutated["preview.json"] = lod_preview.encode(bad_manifest)
        with pytest.raises(ValueError):
            lod_preview.load(_pack_zip(mutated))


def test_timed_and_animated_pose_structure_guards_raise_value_error():
    members, _, receipt, manifest = _build_bundle_members(rigged=True, with_poses=True, timed=True)
    for bad_frames in (123, None, [1, 2, 3]):
        mutated = dict(members)
        mutated[lod_preview.POSES] = lod_preview.encode({"timesMs": [0, 50, 100], "frames": bad_frames})
        bad_manifest = dict(manifest, posesSha256=sha256(mutated[lod_preview.POSES]).hexdigest())
        mutated["preview.json"] = lod_preview.encode(bad_manifest)
        with pytest.raises(ValueError):
            lod_preview.load(_pack_zip(mutated))
    for bad_pose_sha in (None, 42):
        mutated = dict(members)
        bad_receipt = dict(receipt)
        if bad_pose_sha is None:
            bad_receipt.pop("poseSha256", None)
        else:
            bad_receipt["poseSha256"] = bad_pose_sha
        mutated["receipt.json"] = lod_preview.encode(bad_receipt)
        bad_manifest = dict(manifest, receiptSha256=sha256(mutated["receipt.json"]).hexdigest())
        mutated["preview.json"] = lod_preview.encode(bad_manifest)
        with pytest.raises(ValueError):
            lod_preview.load(_pack_zip(mutated))


def test_valid_v1_to_v5_bundles_load_elementwise_exact():
    variants = [
        dict(rigged=False, with_texture=False, with_poses=False, timed=False, with_slots=False),
        dict(rigged=False, with_texture=True, with_poses=False, timed=False, with_slots=False),
        dict(rigged=True, with_texture=False, with_poses=True, timed=False, with_slots=False),
        dict(rigged=True, with_texture=True, with_poses=True, timed=True, with_slots=False),
        dict(rigged=True, with_texture=True, with_poses=True, timed=True, with_slots=True),
    ]
    for cfg in variants:
        members, expected_surfaces, _, _ = _build_bundle_members(**cfg)
        scope, levels, texture, frames, times, slots = lod_preview.load(_pack_zip(members))
        assert scope == ("bind-pose" if cfg["rigged"] else "static")
        assert len(levels) == 4
        for loaded, expected in zip(levels, expected_surfaces, strict=True):
            np.testing.assert_array_equal(loaded.positions, expected["positions"])
            np.testing.assert_array_equal(loaded.normals, expected["normals"])
            np.testing.assert_array_equal(loaded.uv, expected["uv"])
            np.testing.assert_array_equal(loaded.faces, expected["indices"])
        if cfg["with_texture"]:
            assert texture == (_sample_png(), (2, 2))
        else:
            assert texture is None
        if cfg["with_poses"]:
            assert frames is not None and len(frames) == (3 if cfg["timed"] else 2)
            assert times == ([0, 50, 100] if cfg["timed"] else None)
        if cfg["with_slots"]:
            assert slots is not None and slots["ids"] == [0, 1]
            assert len(slots["levels"]) == 4
