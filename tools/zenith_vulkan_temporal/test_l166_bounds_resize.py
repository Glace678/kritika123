"""【模块职责】验证 draw.cpp 1x1-4K 尺寸/溢出/UBO 校验及 ribbon_history 负索引边界防护。
【上游入口与下游输出】编译并调用 draw.cpp 与 ribbon_history/check 模块，输出 unittest 断言结果。
【线程模型与不变量】单进程隔离临时目录；不触碰游戏资产，不在测试中分配满尺寸 4K 缓冲。
【安全修改指南】保持对 7 个非 TemporalMain 入口的 UBO 语义回归，覆盖 1x1 至 4K 边界。
"""
import ast
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

import numpy as np

TOOL_DIR = Path(__file__).resolve().parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import audit_ribbon_history
import check as temporal_check
import ribbon_history


def _synthetic_points(count=33):
    t = np.linspace(0.0, 1.0, count)
    left = np.column_stack((0.6 * t - 0.3, 0.2 * np.sin(t * 4.0) - 0.05, 0.2 + 0.05 * t))
    right = np.column_stack((0.6 * t - 0.3, 0.2 * np.sin(t * 4.0) + 0.05, 0.2 + 0.05 * t))
    return np.stack((left, right), axis=1)


def _find_cpu_icd():
    for candidate in (
        Path("/usr/share/vulkan/icd.d/lvp_icd.json"),
        Path("/usr/share/vulkan/icd.d/lvp_icd.x86_64.json"),
    ):
        if candidate.is_file():
            return candidate
    return None


class DrawBoundsAndUboTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory(prefix="l166_draw_")
        cls.work = Path(cls.tmpdir.name)
        cls.binary = cls.work / "draw"
        cls.empty_spv = cls.work / "empty.spv"
        cls.empty_spv.write_bytes(b"")
        cls.empty_in = cls.work / "empty.raw"
        cls.empty_in.write_bytes(b"")
        cls.out_raw = cls.work / "out.raw"
        cls.env = dict(os.environ)
        icd = _find_cpu_icd()
        if icd is not None and "VK_DRIVER_FILES" not in cls.env:
            cls.env["VK_DRIVER_FILES"] = str(icd)
        cxx = shutil.which("g++")
        if not cxx:
            raise RuntimeError("g++ is required to compile draw.cpp")
        cmd = [cxx, "-std=c++17", "-Wall", "-Wextra", str(TOOL_DIR / "draw.cpp"),
               "-Wl,-l:libvulkan.so.1", "-o", str(cls.binary)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode != 0:
            raise RuntimeError(f"draw.cpp compilation failed:\n{res.stderr}")

    @classmethod
    def tearDownClass(cls):
        cls.tmpdir.cleanup()

    def _run_draw(self, width, height, input_path, entry="TemporalMain"):
        cmd = [str(self.binary), str(width), str(height), str(self.empty_spv),
               str(self.empty_spv), str(input_path), str(self.out_raw), entry]
        return subprocess.run(cmd, env=self.env, capture_output=True, text=True, timeout=30)

    def _write_input(self, name, width, height, ubo_w, ubo_h,
                     fast_at=8.0, depth_limit=0.03, stable_alpha=0.9):
        path = self.work / name
        tex_bytes = b"\x00" * (width * height * 16 * 5)
        ubo = struct.pack("<5fI8x", ubo_w, ubo_h, fast_at, depth_limit, stable_alpha, 0)
        path.write_bytes(tex_bytes + ubo)
        return path

    def test_invalid_dimensions_rejected(self):
        for w, h in (("0", "1"), ("1", "0"), ("4097", "1"), ("1", "4097"),
                     ("-1", "8"), ("8", "-1"), ("16px", "8")):
            res = self._run_draw(w, h, self.empty_in)
            self.assertNotEqual(res.returncode, 0, f"expected failure for {w}x{h}")
            self.assertIn("Wrong dimensions", res.stderr, f"unexpected error for {w}x{h}: {res.stderr}")

    def test_1x1_to_4k_dimensions_pass_bounds_and_device_limit(self):
        for w, h in ((1, 1), (80, 52), (1920, 1080), (3840, 2160), (4096, 4096)):
            res = self._run_draw(w, h, self.empty_in)
            self.assertNotEqual(res.returncode, 0)
            self.assertNotIn("Wrong dimensions", res.stderr)
            self.assertNotIn("Buffer size overflow", res.stderr)
            self.assertIn("Texture/UBO length mismatch", res.stderr,
                          f"{w}x{h} should pass dimension/device/overflow checks: {res.stderr}")

    def test_temporal_main_ubo_mismatch_rejected(self):
        cases = (
            ("ubo_1x1_bad.raw", 1, 1, 2.0, 1.0),
            ("ubo_8x8_bad_w.raw", 8, 8, 16.0, 8.0),
            ("ubo_8x8_bad_h.raw", 8, 8, 8.0, 4.0),
            ("ubo_8x8_nan.raw", 8, 8, math.nan, 8.0),
            ("ubo_8x8_inf.raw", 8, 8, math.inf, 8.0),
        )
        for name, w, h, ubo_w, ubo_h in cases:
            payload = self._write_input(name, w, h, ubo_w, ubo_h)
            res = self._run_draw(w, h, payload, entry="TemporalMain")
            self.assertNotEqual(res.returncode, 0, f"expected UBO mismatch for {name}")
            self.assertIn("UBO dimensions mismatch", res.stderr, f"{name}: {res.stderr}")

    def test_temporal_main_matching_ubo_passes_validation(self):
        payload = self._write_input("ubo_80x52_ok.raw", 80, 52, 80.0, 52.0)
        res = self._run_draw(80, 52, payload, entry="TemporalMain")
        self.assertNotEqual(res.returncode, 0)
        self.assertNotIn("UBO dimensions mismatch", res.stderr)
        self.assertIn("Bad module size", res.stderr)

    def test_temporal_main_non_finite_ubo_params_rejected(self):
        cases = (
            ("ubo_fast_nan.raw", math.nan, 0.03, 0.9),
            ("ubo_depth_inf.raw", 8.0, math.inf, 0.9),
            ("ubo_alpha_nan.raw", 8.0, 0.03, math.nan),
        )
        for name, fast_at, depth_limit, stable_alpha in cases:
            payload = self._write_input(
                name, 8, 8, 8.0, 8.0,
                fast_at=fast_at, depth_limit=depth_limit, stable_alpha=stable_alpha,
            )
            res = self._run_draw(8, 8, payload, entry="TemporalMain")
            self.assertNotEqual(res.returncode, 0, f"expected failure for {name}")
            self.assertIn("Non-finite uniform parameter", res.stderr, f"{name}: {res.stderr}")

    def test_non_temporal_entries_preserve_ubo_semantics(self):
        payload = self._write_input("ubo_other_entry.raw", 8, 8, 999.0, -42.0)
        for entry in ("FroxelInject", "SixWayShade"):
            res = self._run_draw(8, 8, payload, entry=entry)
            self.assertNotEqual(res.returncode, 0)
            self.assertNotIn("UBO dimensions mismatch", res.stderr)
            self.assertIn("Bad module size", res.stderr)


class RibbonHistoryBoundsTests(unittest.TestCase):
    def setUp(self):
        self.points = _synthetic_points(33)

    def test_raster_rejects_negative_history_wraparound(self):
        with self.assertRaises(ValueError):
            ribbon_history.raster(self.points, end=10, old=2, case=0)
        with self.assertRaises(ValueError):
            ribbon_history.raster(self.points, end=6, old=3, case=0)

    def test_raster_rejects_out_of_bounds_and_negative_shift(self):
        with self.assertRaises(ValueError):
            ribbon_history.raster(self.points, end=3, old=3, case=0)
        with self.assertRaises(ValueError):
            ribbon_history.raster(self.points, end=32, old=28, case=0)
        with self.assertRaises(ValueError):
            ribbon_history.raster(self.points, end=10, old=14, case=0)

    def test_raster_accepts_valid_starts_and_dynamic_sizes(self):
        old = ribbon_history.STARTS[0]
        for end in ribbon_history.STARTS:
            img, depth, motion, matte = ribbon_history.raster(self.points, end, old, 0)
            self.assertEqual(img.shape, (52, 80, 3))
            self.assertEqual(depth.shape, (52, 80))
            self.assertEqual(motion.shape, (52, 80, 4))
            self.assertEqual(matte.shape, (52, 80))
            self.assertTrue(np.isfinite(img).all() and np.isfinite(motion).all())
            old = end
        for w, h in ((1, 1), (80, 52), (160, 90), (320, 180)):
            img, depth, motion, matte = ribbon_history.raster(
                self.points, end=10, old=6, case=1, width=w, height=h)
            self.assertEqual(img.shape, (h, w, 3))
            self.assertEqual(depth.shape, (h, w))
            self.assertEqual(motion.shape, (h, w, 4))
            self.assertEqual(matte.shape, (h, w))
            self.assertTrue(np.isfinite(img).all() and np.isfinite(motion).all())

    def test_wrap_ring_index_stays_non_negative(self):
        for idx in (-100, -5, -1, 0, 1, 7, 33, 100):
            wrapped = ribbon_history.wrap_ring_index(idx, 8)
            self.assertGreaterEqual(wrapped, 0)
            self.assertLess(wrapped, 8)
        with self.assertRaises(ValueError):
            ribbon_history.wrap_ring_index(0, 0)
        with self.assertRaises(ValueError):
            ribbon_history.wrap_ring_index(0, -4)

    def test_validate_dimensions_and_cli_parsing(self):
        for module in (ribbon_history, temporal_check):
            for w, h in ((1, 1), (80, 52), (1920, 1080), (3840, 2160), (4096, 4096)):
                self.assertEqual(module.validate_dimensions(w, h), (w, h))
            for w, h in ((0, 1), (1, 0), (-1, 10), (4097, 1), (1, 4097), (True, 8), (8.0, 8)):
                with self.assertRaises(ValueError):
                    module.validate_dimensions(w, h)
        opts = ribbon_history.parse_args(["/tmp/c", "/tmp/b", "/tmp/d", "0", "--width", "3840", "--height", "2160"])
        self.assertEqual((opts.width, opts.height), (3840, 2160))

    def test_check_faint_dynamic_resize(self):
        for w, h in ((1, 1), (32, 24), (80, 52), (128, 72)):
            old, present, motion, depth, _, _ = temporal_check.faint([0.86, 0.859, 0.86], width=w, height=h)
            self.assertEqual(old.shape, (h, w, 3))
            self.assertEqual(present.shape, (h, w, 3))
            self.assertEqual(motion.shape, (h, w, 4))
            self.assertEqual(depth.shape, (h, w))
            self.assertTrue(np.isfinite(present).all() and np.isfinite(motion).all())

    def test_source_hash_manifests_include_finite_guard_and_match(self):
        target = "tools/zenith_vulkan_temporal/finite_guard.hpp"
        self.assertIn(target, audit_ribbon_history.SOURCES)
        tree = ast.parse((TOOL_DIR / "ribbon_history.py").read_text(encoding="utf-8"))
        ribbon_sources = None
        for node in ast.walk(tree):
            if (isinstance(node, ast.Assign)
                    and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Subscript)
                    and isinstance(node.targets[0].value, ast.Name)
                    and node.targets[0].value.id == "report"
                    and isinstance(node.targets[0].slice, ast.Constant)
                    and node.targets[0].slice.value == "source"
                    and isinstance(node.value, ast.DictComp)):
                iter_node = node.value.generators[0].iter
                ribbon_sources = set(ast.literal_eval(iter_node))
                break
        self.assertIsNotNone(ribbon_sources, "report['source'] manifest not found in ribbon_history.py")
        self.assertIn(target, ribbon_sources)
        self.assertEqual(ribbon_sources, audit_ribbon_history.SOURCES)


if __name__ == "__main__":
    unittest.main()
