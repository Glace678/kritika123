# 【模块职责】验证 90 骨 3000 面交错蒙皮网格的骨骼局部性分桶与 DrawCall 硬预算闸门。
# 【上游入口与下游输出】unittest 调用 kritika_skin_addon 并联动 Node 压测 life.js，校验分片上限与权重零失真。
# 【线程模型与不变量】单线程同步运行，纯 Python 标准库与本机 Node，不触碰受限游戏目录或原版资产。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改分片或预算逻辑后运行 python3 model_viewer_upgrade/test_l183_crowd_budget.py。
"""Stress and regression tests for bone-locality partitioning and WebGL2 instancing budget."""

import json
from pathlib import Path
import struct
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kritika_skin_addon as A  # noqa: E402


def _build_interleaved_mesh(num_bones: int, num_triangles: int, mode: str = "two_region"):
    """Build a synthetic FE126-compatible skinned mesh with heavily interleaved bone references."""
    positions = []
    normals = []
    joints = []
    weights = []
    indices = []
    for t in range(num_triangles):
        if mode == "two_region":
            region = t % 2
            base = (t // 2) % 43 if region == 0 else 45 + ((t // 2) % (num_bones - 47))
            tri_bones = (base, base + 1, base + 2)
        else:
            base = (t * 37) % (num_bones - 2)
            tri_bones = (base, base + 1, base + 2)
        v0 = len(positions)
        for k, b in enumerate(tri_bones):
            positions.append((float(t % 50), float(k), float(b) * 0.01))
            normals.append((0.0, 0.0, 1.0))
            b2 = min(num_bones - 1, b + 1)
            if b2 == b:
                joints.append((b,))
                weights.append((1.0,))
            else:
                joints.append((b, b2))
                weights.append((0.75, 0.25))
        indices.extend((v0, v0 + 1, v0 + 2))
    return {
        "name": f"Interleaved_{num_bones}b_{num_triangles}t_{mode}",
        "positions": positions,
        "normals": normals,
        "uvs": [],
        "indices": indices,
        "has_skin": True,
        "joints": joints,
        "weights": weights,
        "_p6_native_layout": True,
    }


def _extract_triangle_multiset(indices):
    return sorted(tuple(indices[i : i + 3]) for i in range(0, len(indices), 3))


class CrowdBudgetTests(unittest.TestCase):
    def test_bone_limit_remains_70(self):
        self.assertEqual(A.LIMIT, 70)
        self.assertEqual(A.BONE_LIMIT, 70)

    def test_fast_path_under_or_equal_70_bones(self):
        mesh = _build_interleaved_mesh(num_bones=70, num_triangles=300, mode="chain")
        parts = list(A.partition(mesh))
        self.assertEqual(len(parts), 1)
        part_ix, palette = parts[0]
        self.assertEqual(part_ix, mesh["indices"])
        self.assertEqual(len(palette), 70)
        self.assertLessEqual(len(palette), A.BONE_LIMIT)

    def test_90_bone_3000_tri_two_region_interleaved(self):
        mesh = _build_interleaved_mesh(num_bones=90, num_triangles=3000, mode="two_region")
        orig_joints = [tuple(row) for row in mesh["joints"]]
        orig_weights = [tuple(row) for row in mesh["weights"]]
        parts = list(A.partition(mesh))
        self.assertLessEqual(len(parts), 2, f"expected <= 2 batches, got {len(parts)}")
        self._assert_partition_fidelity(mesh, parts, orig_joints, orig_weights)

    def test_90_bone_3000_tri_scrambled_chain_interleaved(self):
        mesh = _build_interleaved_mesh(num_bones=90, num_triangles=3000, mode="chain")
        orig_joints = [tuple(row) for row in mesh["joints"]]
        orig_weights = [tuple(row) for row in mesh["weights"]]
        parts = list(A.partition(mesh))
        self.assertLessEqual(len(parts), 2, f"expected <= 2 batches, got {len(parts)}")
        self._assert_partition_fidelity(mesh, parts, orig_joints, orig_weights)

    def _assert_partition_fidelity(self, mesh, parts, orig_joints, orig_weights):
        emitted_tris = []
        for part_ix, palette in parts:
            self.assertLessEqual(len(palette), A.BONE_LIMIT)
            self.assertEqual(len(part_ix) % 3, 0)
            palette_set = set(palette)
            for v in set(part_ix):
                active = {j for j, w in zip(mesh["joints"][v], mesh["weights"][v]) if w > 0}
                self.assertTrue(active <= palette_set)
            emitted_tris.extend(part_ix)
        self.assertEqual(len(emitted_tris), len(mesh["indices"]))
        self.assertEqual(
            _extract_triangle_multiset(emitted_tris),
            _extract_triangle_multiset(mesh["indices"]),
        )
        self.assertEqual([tuple(r) for r in mesh["joints"]], orig_joints)
        self.assertEqual([tuple(r) for r in mesh["weights"]], orig_weights)

    def test_partition_with_budget_and_glb_gate(self):
        mesh = _build_interleaved_mesh(num_bones=160, num_triangles=600, mode="chain")
        report_ok = A.partition_with_budget(mesh, max_drawcalls=8)
        self.assertEqual(report_ok["drawcalls"], report_ok["total_batches"])
        self.assertEqual(report_ok["truncated_batches"], 0)
        self.assertFalse(report_ok["budget_exceeded"])
        self.assertLessEqual(report_ok["max_bones_per_batch"], A.BONE_LIMIT)
        self.assertLessEqual(report_ok["total_batches"], 3)

        report_capped = A.partition_with_budget(mesh, max_drawcalls=1)
        self.assertEqual(report_capped["drawcalls"], 1)
        self.assertTrue(report_capped["budget_exceeded"])
        self.assertEqual(report_capped["truncated_batches"], report_capped["total_batches"] - 1)
        self.assertTrue(report_capped["warnings"])

        with self.assertRaises(A.NativeLayoutError):
            A.partition_with_budget(mesh, max_drawcalls=1, strict=True)

        glb = A.export_glb(mesh, drawcall_budget=1)
        self.assertEqual(glb[0:4], b"glTF")
        doc = json.loads(glb[20 : 20 + struct.unpack_from("<I", glb, 12)[0]])
        self.assertEqual(len(doc["meshes"][0]["primitives"]), 1)
        stats = doc["extras"]["drawcall_stats"]
        self.assertEqual(stats["drawcalls"], 1)
        self.assertTrue(stats["budget_exceeded"])
        self.assertGreaterEqual(stats["truncated_batches"], 1)

    def test_life_js_webgl2_instancing_and_budget_node(self):
        script = Path(__file__).resolve().parent / "test_l183_life_instancing.mjs"
        proc = subprocess.run(
            ["node", str(script)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"node test failed:\n{proc.stderr}\n{proc.stdout}")
        payload = json.loads(proc.stdout.strip())
        self.assertTrue(payload["ok"])
        for scale in ("100", "500", "1000", "2000"):
            self.assertEqual(payload["crowdDrawCalls"][scale], 1)
        self.assertEqual(payload["budgetSummary"]["drawCalls"], 8)
        self.assertEqual(payload["budgetSummary"]["truncatedBatches"], 17)


if __name__ == "__main__":
    unittest.main()
