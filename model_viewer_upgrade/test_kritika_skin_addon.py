"""Standalone compatibility smoke test: requires only this directory and Python."""

import json
import struct
import unittest
import kritika_skin_addon as A


class Addon(unittest.TestCase):
    def test_byte_exact_normal_and_weights(self):
        def pack(fmt, *a):
            return struct.pack("<" + fmt, *a)

        label = "VerifiedLayoutFixture".encode("utf-16-le")
        h = (
            pack("I", A.MAGIC)
            + b"\0" * 52
            + pack("I", len(label))
            + label
            + pack("9I", 3, 3, 0, 1, 1, 0, 0, 0, 1)
        )
        raw = h + A.SECTION + pack("3H", 0, 1, 2) + A.SECTION + pack("9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
        raw += A.SECTION + pack("9f", 0, 0, 0, 0, 0, 1, 0, 0, 1) + A.SECTION
        for i in range(3):
            raw += (
                pack("4I", A.SKIN, 1, 0, 1)
                + A.SECTION
                + pack("I", 0)
                + A.SECTION
                + pack("f", 2 if i == 0 else 1)
            )
        raw += A.SECTION + b"unchanged-fixture-bind-tail"
        m = A.parse_mesh_bytes(raw)
        fixed, edits = A.repair_bytes(raw, m)
        self.assertEqual(len(fixed), len(raw))
        self.assertEqual({e["field"] for e in edits}, {"weights", "normal"})
        self.assertTrue(fixed.endswith(b"unchanged-fixture-bind-tail"))
        self.assertEqual(A.repair_bytes(fixed, A.parse_mesh_bytes(fixed))[1], [])
        glb = A.export_glb(m)
        self.assertEqual(glb[0:4], b"glTF")
        d = json.loads(glb[20 : 20 + struct.unpack_from("<I", glb, 12)[0]])
        self.assertTrue(d["skins"])
        self.assertTrue(
            {"JOINTS_0", "WEIGHTS_0"} <= d["meshes"][0]["primitives"][0]["attributes"].keys()
        )


if __name__ == "__main__":
    unittest.main()
