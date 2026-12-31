"""【模块职责】验证 zenith.mesh.native 的 FE126 头部顶点数预检、蒙皮矩阵预算门禁与原地归一化内存峰值。
【上游入口与下游输出】unittest/pytest 直接运行本文件；校验对抗载荷拦截、float64 逐位一致性与内存降幅。
【线程模型与不变量】纯内存合成夹具同步执行；不读取私有资产，不修改磁盘文件，保持原版蒙皮精度。
【安全修改指南（供人类与轻量 AI 阅读）】变更 native.py 后运行 python3 zenith/mesh/test_l163_native_memory.py。
"""

import gc
from pathlib import Path
import struct
import sys
import tracemalloc
import unittest

ROOT = Path(__file__).resolve().parents[2]
VIEWER_DIR = ROOT / "model_viewer_upgrade"
for entry in (str(ROOT), str(VIEWER_DIR)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import kritika_skin_addon as addon
import numpy as np

from zenith.mesh import native

MIB = 1024 * 1024


def _make_skin_source(vertex_count, bone_count):
    joints = []
    weights = []
    for index in range(vertex_count):
        first = index % bone_count
        second = (index + 1) % bone_count
        if first == second:
            joints.append((first,))
            weights.append((1.0,))
        else:
            joints.append((first, second))
            weights.append((0.625, 0.37525))
    return {"has_skin": True, "joints": joints, "weights": weights}


def _baseline_skin_arrays(source, count):
    used = sorted({joint for joints, values in zip(source["joints"], source["weights"])
                   for joint, weight in zip(joints, values) if weight > 0})
    table = {joint: index for index, joint in enumerate(used)}
    weights = np.zeros((count, len(used)), dtype=np.float64)
    for row, (joints, values) in enumerate(zip(source["joints"], source["weights"])):
        for joint, weight in zip(joints, values):
            if weight > 0:
                weights[row, table[joint]] += weight
    total = weights.sum(axis=1, keepdims=True)
    return np.asarray(used, dtype=np.int64), weights / total


def _build_fe126_mesh(vertex_count, bone_count, has_skin=True):
    label = "L163MemoryFixture".encode("utf-16-le")
    header = (
        struct.pack("<I", addon.MAGIC)
        + b"\0" * 52
        + struct.pack("<I", len(label))
        + label
        + struct.pack("<9I", vertex_count, 3, 0, 1, 1, 0, 1, 0, 1 if has_skin else 0)
    )
    parts = [
        header,
        addon.SECTION,
        struct.pack("<3H", 0, 1, 2),
        addon.SECTION,
        struct.pack("<3f", 0.0, 0.0, 0.0) * vertex_count,
        addon.SECTION,
        struct.pack("<3f", 0.0, 0.0, 1.0) * vertex_count,
        addon.SECTION,
        struct.pack("<2f", 0.5, 0.5) * vertex_count,
    ]
    if has_skin:
        parts.append(addon.SECTION)
        record_prefix = struct.pack("<4I", addon.SKIN, 1, 0, 1) + addon.SECTION
        weight_suffix = addon.SECTION + struct.pack("<f", 1.0)
        skin_records = [
            record_prefix + struct.pack("<I", idx % bone_count) + weight_suffix
            for idx in range(vertex_count)
        ]
        parts.extend(skin_records)
        parts.append(addon.SECTION)
        parts.append(b"bind-tail")
    return b"".join(parts)


def _measure_peak_bytes(fn):
    gc.collect()
    tracemalloc.start()
    try:
        result = fn()
        _, peak = tracemalloc.get_traced_memory()
        return result, peak
    finally:
        tracemalloc.stop()


class L163NativeMemoryTests(unittest.TestCase):
    def test_adversarial_skin_arrays_rejects_before_allocation(self):
        source = _make_skin_source(50_000, 512)
        gc.collect()
        tracemalloc.start()
        try:
            with self.assertRaisesRegex(ValueError, "Skin weight matrix exceeds memory budget"):
                native.skin_arrays(source, 50_000)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 16 * MIB)

    def test_fe126_header_precheck_skips_parse_for_excess_vertices(self):
        label = "HeaderPrecheckFixture".encode("utf-16-le")
        over_65k = (
            struct.pack("<I", addon.MAGIC)
            + b"\0" * 52
            + struct.pack("<I", len(label))
            + label
            + struct.pack("<9I", 70_000, 3, 0, 1, 1, 0, 1, 0, 1)
        )
        over_12k = (
            struct.pack("<I", addon.MAGIC)
            + b"\0" * 52
            + struct.pack("<I", len(label))
            + label
            + struct.pack("<9I", 50_000, 3, 0, 1, 1, 0, 1, 0, 1)
        )
        calls = []
        original_parse = native.parse_mesh_bytes

        def guarded_parse(data):
            calls.append(len(data))
            return original_parse(data)

        native.parse_mesh_bytes = guarded_parse
        try:
            with self.assertRaises(ValueError):
                native.read_surface(over_65k)
            with self.assertRaises(ValueError):
                native.read_surface(over_12k, max_vertices=12_000)
        finally:
            native.parse_mesh_bytes = original_parse
        self.assertEqual(calls, [])

    def test_adversarial_fe126_read_surface_bounded_memory(self):
        blob = _build_fe126_mesh(50_000, 512, has_skin=True)
        gc.collect()
        tracemalloc.start()
        try:
            with self.assertRaises(ValueError):
                native.read_surface(blob, max_vertices=12_000)
            _, precheck_peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(precheck_peak, 16 * MIB)

        with self.assertRaisesRegex(ValueError, "Skin weight matrix exceeds memory budget"):
            native.read_surface(blob)

    def test_valid_12k_64_bones_matches_baseline_and_halves_peak(self):
        source = _make_skin_source(12_000, 64)
        (base_slots, base_weights), base_peak = _measure_peak_bytes(
            lambda: _baseline_skin_arrays(source, 12_000)
        )
        (new_slots, new_weights), new_peak = _measure_peak_bytes(
            lambda: native.skin_arrays(source, 12_000)
        )
        self.assertTrue(np.array_equal(base_slots, new_slots))
        self.assertTrue(np.array_equal(base_weights, new_weights))
        self.assertEqual(new_weights.dtype, np.float64)
        self.assertLess(new_peak, base_peak * 0.65)

    def test_read_surface_valid_fe126_and_max_vertices_bounds(self):
        blob = _build_fe126_mesh(64, 8, has_skin=True)
        surface = native.read_surface(blob, max_vertices=12_000)
        self.assertEqual(surface.positions.shape, (64, 3))
        self.assertEqual(surface.weights.shape, (64, 8))
        self.assertEqual(surface.weights.dtype, np.float64)
        self.assertTrue(surface.has_skin)

        static_blob = _build_fe126_mesh(16, 1, has_skin=False)
        static_surface = native.read_surface(static_blob)
        self.assertEqual(static_surface.bones.size, 0)
        self.assertEqual(static_surface.weights.shape, (16, 1))

        for bad_limit in (0, 2, -1, True):
            with self.assertRaises(ValueError):
                native.read_surface(blob, max_vertices=bad_limit)

        self.assertEqual(native.MAX_SKIN_MATRIX_ENTRIES, 8_000_000)


if __name__ == "__main__":
    unittest.main()
