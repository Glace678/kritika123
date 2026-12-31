# 【模块职责】回归验证 L183 骨骼 4x4 仿射矩阵全量校验与 glTF 65536 图元重启索引阈值。
# 【上游入口与下游输出】unittest 调用同目录 kritika_skin_addon/kritika_skin_mesh，验证脏矩阵拒绝与索引位宽。
# 【线程模型与不变量】纯内存合成夹具同步运行；保持原版蒙皮权重与 70 骨调色板分区不变。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改矩阵校验或图元索引逻辑后运行 python3 model_viewer_upgrade/test_l183_skin_matrix_and_u16.py。
"""Regression tests for L183 bone matrix validation and glTF 2.0 u16 primitive-restart threshold."""

import json
import struct
import unittest

import kritika_skin_addon as A
import kritika_skin_mesh as M


IDENTITY = (
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
)


def _pack(fmt, *args):
    return struct.pack("<" + fmt, *args)


def _bone_blob(matrix):
    name = "Bip01 Root\0".encode("utf-16-le")
    return (
        _pack("5I", A.MAGIC, 0, 1, 0, 0)
        + A.SECTION
        + _pack("I", len(name))
        + name
        + A.SECTION
        + _pack("16f", *matrix)
        + A.SECTION
        + _pack("i", -1)
    )


def _minimal_skinned_mesh():
    label = "L183Fixture".encode("utf-16-le")
    raw = (
        _pack("I", A.MAGIC)
        + b"\0" * 52
        + _pack("I", len(label))
        + label
        + _pack("9I", 3, 3, 0, 1, 1, 0, 0, 0, 1)
        + A.SECTION
        + _pack("3H", 0, 1, 2)
        + A.SECTION
        + _pack("9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
        + A.SECTION
        + _pack("9f", 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0)
        + A.SECTION
    )
    for _ in range(3):
        raw += _pack("4I", A.SKIN, 1, 0, 1) + A.SECTION + _pack("I", 0) + A.SECTION + _pack("f", 1.0)
    raw += A.SECTION + b"bind-tail"
    return A.parse_mesh_bytes(raw)


def _dirty_matrices():
    return {
        "all_zero_singular": [0.0] * 16,
        "zero_scale": [
            1.0, 0.0, 0.0, 0.0,
            0.0, 0.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ],
        "non_affine_bottom_w": [
            1.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 0.0, 2.0,
        ],
        "non_affine_bottom_proj": [
            1.0, 0.0, 0.0, 0.5,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ],
        "float32_overflow_1e40": [
            1.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            1e40, 0.0, 0.0, 1.0,
        ],
        "huge_translation_1e35": [
            1.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            1e35, 0.0, 0.0, 1.0,
        ],
        "bool_value": [
            True, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ],
        "nan_value": [
            float("nan"), 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ],
        "inf_value": [
            float("inf"), 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ],
    }


def _build_mesh_for_vertex_count(vertex_count):
    # Ensure every vertex 0..vertex_count-1 is referenced by at least one triangle.
    indices = []
    for i in range(0, vertex_count - 2, 3):
        indices.extend((i, i + 1, i + 2))
    rem = vertex_count % 3
    if rem == 1:
        indices.extend((vertex_count - 3, vertex_count - 2, vertex_count - 1))
    elif rem == 2:
        indices.extend((vertex_count - 3, vertex_count - 2, vertex_count - 1))
    return {
        "positions": [(float(i), 0.0, 0.0) for i in range(vertex_count)],
        "normals": [],
        "uvs": [],
        "has_skin": False,
        "indices": indices,
    }


class TestSkinMatrixValidation(unittest.TestCase):
    def test_validate_matrix4x4_rejects_all_dirty_matrices(self):
        for case, mat in _dirty_matrices().items():
            with self.subTest(case=case):
                with self.assertRaises(ValueError):
                    M.validate_matrix4x4(mat)
        with self.assertRaises(ValueError):
            M.validate_matrix4x4([1.0] * 15)
        with self.assertRaises(ValueError):
            M.validate_matrix4x4("0123456789abcdef")

    def test_parse_bone_bytes_rejects_dirty_float32_matrices(self):
        binary_cases = (
            "all_zero_singular",
            "zero_scale",
            "non_affine_bottom_w",
            "non_affine_bottom_proj",
            "huge_translation_1e35",
            "nan_value",
            "inf_value",
        )
        dirty = _dirty_matrices()
        for case in binary_cases:
            with self.subTest(case=case):
                with self.assertRaises(ValueError):
                    A.parse_bone_bytes(_bone_blob(dirty[case]))

    def test_export_glb_rejects_dirty_inverse_and_local_bind_matrices(self):
        for case, mat in _dirty_matrices().items():
            with self.subTest(role="inverse", case=case):
                mesh = _minimal_skinned_mesh()
                mesh["verified_inverse_bind_matrices"] = {0: mat}
                mesh["verified_local_bind_matrices"] = {0: IDENTITY}
                with self.assertRaises(ValueError):
                    A.export_glb(mesh)
            with self.subTest(role="local", case=case):
                mesh = _minimal_skinned_mesh()
                mesh["verified_inverse_bind_matrices"] = {0: IDENTITY}
                mesh["verified_local_bind_matrices"] = {0: mat}
                with self.assertRaises(ValueError):
                    A.export_glb(mesh)

    def test_valid_affine_and_mirrored_matrices_accepted(self):
        mirrored = (
            -1.0, 0.0, 0.0, 0.0,
            0.0, 2.0, 0.0, 0.0,
            0.0, 0.0, 0.5, 0.0,
            12.5, -3.25, 100.0, 1.0,
        )
        tol_perturbed = (
            1.0, 0.0, 0.0, 1e-6,
            0.0, 1.0, 0.0, -1e-6,
            0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 0.0, 1.0 - 1e-6,
        )
        for mat in (IDENTITY, mirrored, tol_perturbed):
            self.assertEqual(len(M.validate_matrix4x4(mat)), 16)
            parsed = A.parse_bone_bytes(_bone_blob(mat))
            self.assertEqual(len(parsed["bones"]), 1)
        mesh = _minimal_skinned_mesh()
        mesh["verified_inverse_bind_matrices"] = {0: mirrored}
        mesh["verified_local_bind_matrices"] = {0: tol_perturbed}
        glb = A.export_glb(mesh)
        doc = json.loads(glb[20 : 20 + struct.unpack_from("<I", glb, 12)[0]])
        self.assertEqual(doc["extras"]["inverse_bind_source"], "verified_matrices")
        self.assertIn("inverseBindMatrices", doc["skins"][0])
        self.assertEqual(len(doc["nodes"][1]["matrix"]), 16)


class TestGltfPrimitiveU16Threshold(unittest.TestCase):
    def test_65535_vertices_uses_unsigned_short(self):
        mesh = _build_mesh_for_vertex_count(65535)
        buf = A.GltfBuffers()
        prim = A.gltf_primitive(mesh, mesh["indices"], [], {}, buf, {})
        acc = buf.accessors[prim["indices"]]
        view = buf.views[acc["bufferView"]]
        self.assertEqual(acc["componentType"], 5123)
        self.assertEqual(view["byteLength"], len(mesh["indices"]) * 2)
        raw = buf.bin[view["byteOffset"] : view["byteOffset"] + view["byteLength"]]
        unpacked = struct.unpack(f"<{len(mesh['indices'])}H", raw)
        self.assertEqual(max(unpacked), 65534)

    def test_65536_vertices_upgrades_to_unsigned_int(self):
        mesh = _build_mesh_for_vertex_count(65536)
        buf = A.GltfBuffers()
        prim = A.gltf_primitive(mesh, mesh["indices"], [], {}, buf, {})
        acc = buf.accessors[prim["indices"]]
        view = buf.views[acc["bufferView"]]
        self.assertEqual(acc["componentType"], 5125)
        self.assertEqual(view["byteLength"], len(mesh["indices"]) * 4)
        raw = buf.bin[view["byteOffset"] : view["byteOffset"] + view["byteLength"]]
        unpacked = struct.unpack(f"<{len(mesh['indices'])}I", raw)
        self.assertEqual(max(unpacked), 65535)
        self.assertEqual(A.LIMIT, 70)


if __name__ == "__main__":
    unittest.main(verbosity=2)
