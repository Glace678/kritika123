# 【模块职责】用独立夹具验证 FE126 动态插件的修复和导出契约。
# 【上游入口与下游输出】unittest 调用同目录 kritika_skin_addon，检查顶点流、蒙皮和 GLB。
# 【线程模型与不变量】用合成字节同步运行；检查修复后无关字节不变，不作为商用格式认证。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更解析后直接运行 python3 model_viewer_upgrade/test_kritika_skin_addon.py。
"""Standalone compatibility smoke test: requires only this directory and Python."""

import json
import struct
import unittest
import kritika_skin_addon as A


class Addon(unittest.TestCase):
    def test_no_normal_repairs_do_not_scan_triangles(self):
        from kritika_skin_mesh import normal_replacements

        class ObservedIndices(list):
            reads = 0

            def __getitem__(self, item):
                self.reads += 1
                return super().__getitem__(item)

        indices = ObservedIndices([0, 1, 2] * 40)
        mesh = {"positions": [(0., 0., 0.), (1., 0., 0.), (0., 1., 0.)], "indices": indices}
        self.assertEqual(normal_replacements(mesh, set()), {})
        self.assertEqual(indices.reads, 0, "valid normals need no triangle reads")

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
