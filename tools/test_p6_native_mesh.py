#!/usr/bin/env python3
"""Byte-exact FE126 layout fixture; this is not a copy of the local BurstBreaker mesh."""

import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from model_viewer_upgrade import kritika_skin_addon as native


def pack(fmt, *data):
    return struct.pack("<" + fmt, *data)


def wide(s):
    b = (s + "\0").encode("utf-16-le")
    return pack("I", len(b)) + b


def fixture(count=381, joints=4, coloured=False):
    name = "独立 FE126 测试网格"
    start = (
        pack("I", native.MAGIC)
        + b"\0" * 52
        + wide(name)
        + pack("9I", count, count, int(coloured), 1, 1, 0, 1, 0, 1)
    )
    x = start + native.SECTION + pack("H" * count, *range(count))
    if coloured:
        x += native.SECTION + b"\x01\x02\x03\x04" * count
    x += native.SECTION
    for i in range(count):
        v = i % 3
        x += pack("3f", (i // 3) * 2 + (v == 1), (v == 2), 0.0)
    x += native.SECTION + pack("3f", 0.0, 0.0, 0.0) + pack("3f", 0.0, 0.0, 1.0) * (count - 1)
    x += native.SECTION + pack("2f", 0.0, 0.0) * count
    x += native.SECTION
    for i in range(count):
        n = (1, 2, 3, 4)[i % 4] if joints == 4 else 1
        ids = tuple((i + j) % joints for j in range(n))
        values = (2.0,) if i == 0 else (1 / n,) * n
        x += (
            pack("4I", native.SKIN, 1, 0, n)
            + native.SECTION
            + pack(f"{n}I", *ids)
            + native.SECTION
            + pack(f"{n}f", *values)
        )
    return (
        x
        + native.SECTION
        + b"".join(pack("16f", *(float(i in (0, 5, 10, 15)) for i in range(16))) for _ in range(joints))
    )


def skeleton():
    b = pack("5I", native.MAGIC, 0, 1, 0, 0)
    for i, name in enumerate(("Bip01 Root", "Bip01 Head", "Skirt_L01", "武器")):
        b += (
            native.SECTION
            + wide(name)
            + native.SECTION
            + pack("16f", *(float(i in (0, 5, 10, 15)) for i in range(16)))
        )
        b += native.SECTION + pack("i", i - 1)
    return b + b"OWNED_UNKNOWN_TAIL"


def png():
    def chunk(tag, b):
        return struct.pack(">I", len(b)) + tag + b + struct.pack(">I", zlib.crc32(tag + b))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\0\xef\x91\x32"))
        + chunk(b"IEND", b"")
    )


def glb(data):
    sig, v, size = struct.unpack_from("<4sII", data)
    assert (sig, v, size) == (b"glTF", 2, len(data))
    n, k = struct.unpack_from("<II", data, 12)
    assert k == 0x4E4F534A
    m, k = struct.unpack_from("<II", data, n + 20)
    assert k == 0x004E4942
    blob = data[n + 28 :]
    assert len(blob) == m
    return json.loads(data[20 : 20 + n]), blob


class NativeMesh(unittest.TestCase):
    def invoke(self, *args, ok=True):
        r = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).with_name("p6_skeleton_anim_engine.py")),
                "--native-mesh",
                *map(str, args),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr.decode(errors="replace"))
        else:
            self.assertNotEqual(r.returncode, 0)
        return json.loads(r.stdout) if ok else r

    def verify_changed_native_bytes(self, report, data, final):
        changes = report["repair"]["edits"]
        self.assertEqual({e["field"] for e in changes}, {"normal", "weights"})
        touch = set()
        for e in changes:
            a = e["offset"]
            old, new = bytes.fromhex(e["old_hex"]), bytes.fromhex(e["new_hex"])
            self.assertEqual(data[a : a + len(old)], old)
            self.assertEqual(final[a : a + len(new)], new)
            touch.update(range(a, a + len(old)))
        self.assertTrue(all(x == y or zi in touch for zi, (x, y) in enumerate(zip(data, final))))
        self.assertEqual(
            final[report["binding_block"]["offset"] :], data[report["binding_block"]["offset"] :]
        )
        return changes

    def verify_native_glb_and_attachment(self, gl, r, src, bone):
        doc, blob = glb(gl.read_bytes())
        self.assertEqual(doc["skins"][0]["joints"], [1, 2, 3, 4])
        attrs = doc["meshes"][0]["primitives"][0]["attributes"]
        self.assertTrue({"TEXCOORD_0", "NORMAL", "JOINTS_0", "WEIGHTS_0"} <= attrs.keys())
        self.assertEqual(doc["accessors"][attrs["JOINTS_0"]]["componentType"], 5123)
        view = doc["bufferViews"][doc["images"][0]["bufferView"]]
        self.assertEqual(blob[view["byteOffset"] :][: view["byteLength"]], png())
        self.assertIn("identity preview", doc["extras"]["inverse_bind_source"])
        layout = self.invoke(r)
        self.assertEqual(set(layout["parsed"]), {src.name, bone.name})
        self.assertFalse(layout["unsupported"])
        self.assertEqual(self.invoke(bone, "--attachment", "Skirt_L01")["missing_attachment_names"], [])

    def write_native_fixture_receipt(self, report, changes, data, before, final):
        if os.environ.get("P6_NATIVE_TEST_RECEIPT"):
            Path(os.environ["P6_NATIVE_TEST_RECEIPT"]).write_text(
                json.dumps(
                    {
                        "exercise": "documented FE126 fixture, no owner mesh bytes",
                        "vertices": 381,
                        "triangles": 127,
                        "weight_offsets": len(report["weight_offsets"]),
                        "changed_fields": changes,
                        "file_bytes": len(data),
                        "full_roundtrip": True,
                        "unchanged_on_second_repair": True,
                        "original_bone_nodes": 4,
                        "embedded_png": True,
                        "source_sha256": before,
                        "fixed_sha256": hashlib.sha256(final).hexdigest(),
                        "original_binding_verified": False,
                    }
                )
                + "\n"
            )

    def test_native_cli_byte_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            w = Path(td)
            r = w / "assets"
            r.mkdir()
            data = fixture(coloured=True)
            src = r / "layout-381.Mesh"
            src.write_bytes(data)
            before = hashlib.sha256(data).hexdigest()
            bone = r / "layout.bone"
            bone.write_bytes(skeleton())
            image = r / "sample.png"
            image.write_bytes(png())
            out = w / "corrected"
            gl = w / "view.glb"
            report = self.invoke(
                src,
                "--bone",
                bone,
                "--png",
                image,
                "--attachment",
                "Bip01 Head",
                "--attachment",
                "missing",
                "--expected-sha256",
                before,
                "--vertex-spans",
                "--native-output",
                out,
                "--glb",
                gl,
            )
            self.assertEqual(report["vertex_count"], 381)
            self.assertEqual(report["triangle_count"], 127)
            self.assertEqual(report["colour_element_bytes"], 4)
            self.assertEqual(report["missing_attachment_names"], ["missing"])
            self.assertEqual(report["influences_histogram"], {"1": 96, "2": 95, "3": 95, "4": 95})
            self.assertEqual(report["zero_normal_vertices"], [0])
            self.assertEqual(report["non_unit_weight_vertices"], [0])
            self.assertEqual(len(report["weight_offsets"]), 381)
            final = (out / src.name).read_bytes()
            self.assertEqual((len(final), src.read_bytes()), (len(data), data))
            changes = self.verify_changed_native_bytes(report, data, final)
            again = self.invoke(out / src.name, "--native-output", w / "repeat")
            self.assertEqual(again["repair"]["edits"], [])
            self.assertFalse(again["non_unit_weight_vertices"])
            self.assertFalse(again["zero_normal_vertices"])
            self.assertEqual((w / "repeat" / src.name).read_bytes(), final)
            self.invoke(src, "--expected-sha256", "0" * 64, "--native-output", w / "refused", ok=False)
            self.assertFalse((w / "refused").exists())
            self.verify_native_glb_and_attachment(gl, r, src, bone)
            self.write_native_fixture_receipt(report, changes, data, before, final)

    def test_bad_layout_does_not_repair(self):
        data = fixture(6)
        mesh = native.parse_mesh_bytes(data)
        offset = mesh["weight_offsets"][0]
        for off, new in (
            (offset, pack("f", -1)),
            (offset, pack("f", float("nan"))),
            (offset, pack("f", 0.0)),
            (offset - 28, pack("I", 9)),
            (offset - 40, pack("I", 0xFE)),
            (0, pack("I", 0xFE125)),
        ):
            altered = data[:off] + new + data[off + len(new) :]
            with self.assertRaises(native.NativeLayoutError):
                native.parse_mesh_bytes(altered)
        with self.assertRaises(native.NativeLayoutError):
            native.parse_mesh_bytes(data[: offset + 2])
        mesh["normal_offsets"][0] = 17
        with self.assertRaises(native.NativeLayoutError):
            native.repair_bytes(data, mesh)

    def test_multiple_draw_groups_and_legacy_adapter(self):
        mesh = native.parse_mesh_bytes(fixture(90, 90))
        result, blob = glb(native.export_glb(mesh))
        self.assertEqual(len(result["meshes"][0]["primitives"]), 2)
        self.assertTrue(
            all(len(p["extras"]["native_joint_palette"]) <= 70 for p in result["meshes"][0]["primitives"])
        )
        self.assertEqual(len(result["skins"][0]["joints"]), 90)
        module = SimpleNamespace(
            parse_mesh_bytes=lambda data: {"legacy": True}, export_glb=lambda mesh, png_bytes: b"legacy"
        )
        native.install(module)
        self.assertEqual(module.export_glb(module.parse_mesh_bytes(b"old")), b"legacy")
        self.assertEqual(module.export_glb(module.parse_mesh_bytes(fixture(6)))[:4], b"glTF")

    def test_four_byte_extra_header_field_round_trip(self):
        base = fixture(6)
        nlen = struct.unpack_from("<I", base, 0x38)[0]
        split = 0x3C + nlen + 36
        with_gap = base[:split] + pack("I", 30) + base[split:]
        mesh = native.parse_mesh_bytes(with_gap)
        self.assertEqual(mesh["extra_header_u32"], 30)
        self.assertEqual(mesh["vertex_count"], 6)
        fixed, edits = native.repair_bytes(with_gap, mesh)
        self.assertEqual(len(fixed), len(with_gap))
        self.assertTrue(edits)
        again, edits2 = native.repair_bytes(fixed, native.parse_mesh_bytes(fixed))
        self.assertEqual(edits2, [])
        self.assertEqual(again, fixed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
