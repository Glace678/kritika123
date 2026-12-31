"""【模块职责】验证 zenith.mesh.rig 有界流式 ZIP 读取、压缩白名单与单次加载总解压预算。
【上游入口与下游输出】构造内存中的正常与伪造头 ZIP 动作包，直接测试 _read_bounded_member、descriptor、checked_member 与 load。
【线程模型与不变量】纯内存测试，不写入仓库或游戏目录；在缺少 numpy/scipy 时以最小只读占位导入 rig 模块。
【安全修改指南（供人类与轻量 AI 阅读）】调整预算或分块上限时须同步保持炸弹峰值内存 < 2 MiB 与合法包逐字节一致。
"""

import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import tracemalloc
import types
import unittest
import zipfile
import zlib


def _ensure_rig_module():
    root = str(Path(__file__).resolve().parents[2])
    if root not in sys.path:
        sys.path.insert(0, root)
    if "zenith.mesh.rig" in sys.modules:
        return sys.modules["zenith.mesh.rig"]
    try:
        import zenith.mesh.rig as rig_mod

        return rig_mod
    except ModuleNotFoundError:
        pass
    if "numpy" not in sys.modules:
        np_mod = types.ModuleType("numpy")
        np_mod.ndarray = object
        np_mod.isfinite = lambda val: True
        np_mod.count_nonzero = lambda val: sum(1 for item in val if item)
        sys.modules["numpy"] = np_mod
    if "p9_native_clip" not in sys.modules:
        clip_mod = types.ModuleType("p9_native_clip")
        clip_mod.animation = lambda *args, **kwargs: None
        clip_mod.pose = lambda *args, **kwargs: None
        clip_mod.skeleton = lambda *args, **kwargs: None
        sys.modules["p9_native_clip"] = clip_mod
    if "kritika_skin_addon" not in sys.modules:
        skin_mod = types.ModuleType("kritika_skin_addon")
        skin_mod.parse_mesh_bytes = lambda data: None
        sys.modules["kritika_skin_addon"] = skin_mod
    import zenith.mesh.rig as rig_mod

    return rig_mod


rig = _ensure_rig_module()


class _FakePoseArray:
    def __init__(self, frames=1):
        self.shape = (frames, 1, 4, 4)

    def __matmul__(self, other):
        return self

    def __len__(self):
        return self.shape[0]

    def all(self):
        return True


class _FakeIndexArray:
    def min(self):
        return 0

    def max(self):
        return 0

    def __len__(self):
        return 1


class _FakeSurface:
    has_skin = True
    bones = _FakeIndexArray()


def _descriptor_bytes(character, file_specs):
    doc = {
        "character": character,
        "source_files": file_specs,
        "skeleton": {"bone_count": 1, "names": ["root"], "hierarchy": [-1]},
        "animation": {"parsed_anim": {"fps": 30.0, "counts": {"frame": 1}}},
        "padding": "x" * 64,
    }
    return json.dumps(doc).encode("utf-8")


def _patch_zip_uncompressed_size(raw_zip, target_name, spoofed_size, spoofed_crc=None):
    buf = bytearray(raw_zip)
    target_bytes = target_name.encode("utf-8")
    pos = 0
    local_patched = 0
    central_patched = 0
    while True:
        idx = buf.find(b"PK\x03\x04", pos)
        if idx < 0:
            break
        name_len = struct.unpack_from("<H", buf, idx + 26)[0]
        name = bytes(buf[idx + 30:idx + 30 + name_len])
        if name == target_bytes:
            struct.pack_into("<I", buf, idx + 22, spoofed_size)
            if spoofed_crc is not None:
                struct.pack_into("<I", buf, idx + 14, spoofed_crc)
            local_patched += 1
        pos = idx + 4
    pos = 0
    while True:
        idx = buf.find(b"PK\x01\x02", pos)
        if idx < 0:
            break
        name_len = struct.unpack_from("<H", buf, idx + 28)[0]
        name = bytes(buf[idx + 46:idx + 46 + name_len])
        if name == target_bytes:
            struct.pack_into("<I", buf, idx + 24, spoofed_size)
            if spoofed_crc is not None:
                struct.pack_into("<I", buf, idx + 16, spoofed_crc)
            central_patched += 1
        pos = idx + 4
    assert local_patched == 1 and central_patched == 1
    return bytes(buf)


def _build_bundle(payloads, compression=zipfile.ZIP_DEFLATED, character="hero", declared_sizes=None):
    declared_sizes = declared_sizes or {}
    specs = {}
    for key, (filename, data) in payloads.items():
        specs[key] = {
            "filename": filename,
            "size": declared_sizes.get(key, len(data)),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    entry_name = f"{character}/{character}_owner_rig_descriptor.json"
    desc_bytes = _descriptor_bytes(character, specs)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=compression) as archive:
        archive.writestr(entry_name, desc_bytes)
        for filename, data in payloads.values():
            archive.writestr(f"{character}/{filename}", data)
    return stream.getvalue(), entry_name, desc_bytes


class TestRigZipBounds(unittest.TestCase):
    def test_spoofed_file_size_deflate_bomb_bounded_memory(self):
        bomb_payload = b"\x00" * (20 * 1024 * 1024)
        spoofed_size = 100
        small = b"valid-small-asset"
        raw_zip, entry_name, _ = _build_bundle(
            {
                "bone": ("hero.bone", small),
                "mesh": ("hero.mesh", bomb_payload),
                "anim": ("hero.anim", small),
            },
            compression=zipfile.ZIP_DEFLATED,
            declared_sizes={"mesh": spoofed_size},
        )
        tampered = _patch_zip_uncompressed_size(raw_zip, "hero/hero.mesh", spoofed_size)
        self.assertLess(len(tampered), 64 * 1024)

        tracemalloc.start()
        try:
            with zipfile.ZipFile(io.BytesIO(tampered), "r") as bundle:
                member = bundle.getinfo("hero/hero.mesh")
                self.assertEqual(member.file_size, spoofed_size)
                with self.assertRaises(ValueError):
                    rig._read_bounded_member(bundle, member, rig.MAX_FILE_BYTES)
                directory, record, _ = rig.descriptor(bundle, entry_name)
                with self.assertRaises(ValueError):
                    rig.checked_member(bundle, directory, record["source_files"]["mesh"])
            with self.assertRaises(ValueError):
                rig.load(io.BytesIO(tampered), entry_name)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        self.assertLess(peak, 2 * 1024 * 1024)

    def test_spoofed_file_size_and_crc_deflate_bomb_bounded_memory(self):
        bomb_payload = b"\x00" * (20 * 1024 * 1024)
        spoofed_size = 100
        spoofed_crc = zlib.crc32(bomb_payload[:spoofed_size]) & 0xFFFFFFFF
        small = b"valid-small-asset"
        raw_zip, entry_name, _ = _build_bundle(
            {
                "bone": ("hero.bone", small),
                "mesh": ("hero.mesh", bomb_payload),
                "anim": ("hero.anim", small),
            },
            compression=zipfile.ZIP_DEFLATED,
            declared_sizes={"mesh": spoofed_size},
        )
        tampered = _patch_zip_uncompressed_size(raw_zip, "hero/hero.mesh", spoofed_size, spoofed_crc=spoofed_crc)

        tracemalloc.start()
        try:
            with self.assertRaisesRegex(ValueError, "Bundle member exceeds byte limit"):
                rig.load(io.BytesIO(tampered), entry_name)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        self.assertLess(peak, 2 * 1024 * 1024)

    def test_spoofed_descriptor_deflate_bomb_bounded_memory(self):
        bomb_desc = b"{" + (b" " * (20 * 1024 * 1024)) + b"}"
        entry_name = "hero/hero_owner_rig_descriptor.json"
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(entry_name, bomb_desc)
        tampered = _patch_zip_uncompressed_size(stream.getvalue(), entry_name, 200)

        tracemalloc.start()
        try:
            with self.assertRaises(ValueError):
                rig.load(io.BytesIO(tampered), entry_name)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        self.assertLess(peak, 2 * 1024 * 1024)

    def _load_with_runtime(self, raw_zip, entry_name):
        captured = {}
        saved = (rig.read_surface, rig.skeleton, rig.animation, rig.pose, rig.np.isfinite)
        try:
            def read_mesh(data):
                captured["mesh"] = data
                return _FakeSurface()

            def read_skel(bone, _skel_meta, clip):
                captured["bone"] = bone
                captured["clip_skel"] = clip
                return ([{"name": "root"}], [-1], _FakePoseArray(), {})

            def read_anim(clip, _header, _bones):
                captured["clip_anim"] = clip
                return ((), ([1],), [0])

            rig.read_surface = read_mesh
            rig.skeleton = read_skel
            rig.animation = read_anim
            rig.pose = lambda *args: _FakePoseArray()
            rig.np.isfinite = lambda val: _FakePoseArray() if isinstance(val, _FakePoseArray) else True
            return rig.load(io.BytesIO(raw_zip), entry_name), captured
        finally:
            rig.read_surface, rig.skeleton, rig.animation, rig.pose, rig.np.isfinite = saved

    def test_valid_stored_and_deflated_bundles_byte_exact(self):
        bone_bytes = bytes(range(256)) * 600
        mesh_bytes = (b"MESH-PAYLOAD-0123456789ABCDEF" * 5000) + b"TAIL"
        anim_bytes = bytes((idx * 37) % 256 for idx in range(140_000))
        payloads = {
            "bone": ("hero.bone", bone_bytes),
            "mesh": ("hero.mesh", mesh_bytes),
            "anim": ("hero.anim", anim_bytes),
        }
        for compression in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raw_zip, entry_name, desc_bytes = _build_bundle(payloads, compression=compression)
            with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as bundle:
                directory, record, checksum = rig.descriptor(bundle, entry_name)
                self.assertEqual(checksum, hashlib.sha256(desc_bytes).hexdigest())
                self.assertEqual(rig.checked_member(bundle, directory, record["source_files"]["bone"]), bone_bytes)
                self.assertEqual(rig.checked_member(bundle, directory, record["source_files"]["mesh"]), mesh_bytes)
                self.assertEqual(rig.checked_member(bundle, directory, record["source_files"]["anim"]), anim_bytes)

            motion, captured = self._load_with_runtime(raw_zip, entry_name)
            self.assertEqual(captured["bone"], bone_bytes)
            self.assertEqual(captured["mesh"], mesh_bytes)
            self.assertEqual(captured["clip_skel"], anim_bytes)
            self.assertEqual(captured["clip_anim"], anim_bytes)
            self.assertEqual(motion.report["descriptorSha256"], hashlib.sha256(desc_bytes).hexdigest())

    def test_total_extracted_budget_enforced_across_members(self):
        twelve_mib = b"\x00" * (12 * 1024 * 1024)
        raw_zip, entry_name, _ = _build_bundle(
            {
                "bone": ("hero.bone", twelve_mib),
                "mesh": ("hero.mesh", twelve_mib),
                "anim": ("hero.anim", twelve_mib),
            },
            compression=zipfile.ZIP_DEFLATED,
        )
        with self.assertRaisesRegex(ValueError, "Bundle member exceeds byte limit"):
            rig.load(io.BytesIO(raw_zip), entry_name)

    def test_unsupported_compression_rejected(self):
        raw_zip, entry_name, _ = _build_bundle(
            {
                "bone": ("hero.bone", b"bone-data"),
                "mesh": ("hero.mesh", b"mesh-data"),
                "anim": ("hero.anim", b"anim-data"),
            },
            compression=zipfile.ZIP_BZIP2,
        )
        with self.assertRaisesRegex(ValueError, "Unsupported bundle compression"):
            rig.load(io.BytesIO(raw_zip), entry_name)

    def test_truncated_stream_size_mismatch_rejected(self):
        raw_zip, entry_name, _ = _build_bundle(
            {
                "bone": ("hero.bone", b"A" * 64),
                "mesh": ("hero.mesh", b"B" * 64),
                "anim": ("hero.anim", b"C" * 64),
            },
            compression=zipfile.ZIP_DEFLATED,
            declared_sizes={"bone": 256},
        )
        tampered = _patch_zip_uncompressed_size(raw_zip, "hero/hero.bone", 256)
        with zipfile.ZipFile(io.BytesIO(tampered), "r") as bundle:
            member = bundle.getinfo("hero/hero.bone")
            with self.assertRaisesRegex(ValueError, "Bundle member size mismatch"):
                rig._read_bounded_member(bundle, member, rig.MAX_FILE_BYTES)


if __name__ == "__main__":
    unittest.main()
