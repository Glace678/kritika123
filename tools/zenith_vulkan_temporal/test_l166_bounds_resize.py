"""【模块职责】验证 draw.cpp 1x1-4K 尺寸/溢出/UBO 校验及 ribbon_history 负索引边界防护。
【上游入口与下游输出】编译并调用 draw.cpp 与 ribbon_history/check 模块，输出 unittest 断言结果。
【线程模型与不变量】单进程隔离临时目录；不触碰游戏资产，不在测试中分配满尺寸 4K 缓冲。
【安全修改指南】保持对 7 个非 TemporalMain 入口的 UBO 语义回归，覆盖 1x1 至 4K 边界。
"""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZIP_LZMA, ZipFile

import numpy as np

TOOL_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOL_DIR.parents[1]
for entry in (str(TOOL_DIR), str(REPO_ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import audit_ribbon_history as audit
import check as temporal_check
import ribbon_history
import run_ribbon_history
from zenith.optics import temporal_reference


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

    def _write_input(self, name, width, height, ubo_w, ubo_h):
        path = self.work / name
        tex_bytes = b"\x00" * (width * height * 16 * 5)
        ubo = struct.pack("<5fI8x", ubo_w, ubo_h, 8.0, 0.03, 0.9, 0)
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

    def test_check_whip_pan_and_foreground_jump_dynamic_resize(self):
        for w, h in ((1, 1), (64, 48), (160, 90)):
            for factory in (temporal_check.whip_pan, temporal_check.foreground_jump):
                scene = factory(width=w, height=h)
                prior, current, vel, z, oldz, exposed = scene
                self.assertEqual(prior.shape, (h, w, 3))
                self.assertEqual(current.shape, (h, w, 3))
                self.assertEqual(vel.shape, (h, w, 4))
                self.assertEqual(z.shape, (h, w))
                self.assertEqual(oldz.shape, (h, w))
                self.assertEqual(exposed.shape, (h, w))
                self.assertTrue(np.isfinite(prior).all() and np.isfinite(current).all())
                self.assertTrue(np.isfinite(vel).all() and np.isfinite(z).all() and np.isfinite(oldz).all())
                controls = temporal_check.evaluate_negative_controls(temporal_reference.cpu, scene)
                if (w, h) == (1, 1):
                    self.assertFalse(np.any(exposed))
                    self.assertIsNone(controls)
                else:
                    self.assertTrue(np.any(exposed))
                    self.assertIsNotNone(controls)
                    self.assertTrue(all(item["detected"] for item in controls.values()))
        for bad_w, bad_h in ((0, 48), (64, 0), (4097, 48), (64, 4097)):
            with self.assertRaises(ValueError):
                temporal_check.whip_pan(width=bad_w, height=bad_h)
            with self.assertRaises(ValueError):
                temporal_check.foreground_jump(width=bad_w, height=bad_h)

    def test_vulkan_rejects_scene_shape_mismatch_and_invalid_shape(self):
        dummy_dir = Path("/tmp")
        mismatched = (np.zeros((48, 64, 3), dtype="f4"), np.zeros((48, 64, 3), dtype="f4"),
                      np.zeros((48, 64, 4), dtype="f4"), np.zeros((48, 64), dtype="f4"),
                      np.zeros((48, 64), dtype="f4"), None)
        with self.assertRaisesRegex(ValueError, "do not match requested"):
            ribbon_history.vulkan(dummy_dir, dummy_dir, None, mismatched, "current", width=80, height=52)
        empty_scene = (np.zeros((0, 80, 3), dtype="f4"), np.zeros((0, 80, 3), dtype="f4"),
                       np.zeros((0, 80, 4), dtype="f4"), np.zeros((0, 80), dtype="f4"),
                       np.zeros((0, 80), dtype="f4"), None)
        with self.assertRaisesRegex(ValueError, "Dimensions out of range"):
            ribbon_history.vulkan(dummy_dir, dummy_dir, None, empty_scene, "current", width=80, height=52)

    def test_run_ribbon_history_cli_and_size_forwarding(self):
        base_argv = ["--output", "/tmp/out", "--cxx", "/usr/bin/g++",
                     "--dxc", "/tmp/dxc", "--sdk", "/tmp/sdk", "--icd", "/tmp/icd.json"]
        opts_default = run_ribbon_history.parse(base_argv)
        self.assertEqual(run_ribbon_history._resolve_size_args(opts_default), [])
        opts_custom = run_ribbon_history.parse([*base_argv, "--width", "160", "--height", "90"])
        self.assertEqual(run_ribbon_history._resolve_size_args(opts_custom), ["--width", "160", "--height", "90"])
        opts_partial = run_ribbon_history.parse([*base_argv, "--width", "160"])
        with self.assertRaises(ValueError):
            run_ribbon_history._resolve_size_args(opts_partial)
        opts_oob = run_ribbon_history.parse([*base_argv, "--width", "4097", "--height", "90"])
        with self.assertRaises(ValueError):
            run_ribbon_history._resolve_size_args(opts_oob)


def _dynamic_sweep(width, height):
    bg, bg_z = ribbon_history.background(0, width=width, height=height)
    ref = np.concatenate((bg, bg_z[..., None]), axis=2)
    frames = np.zeros((7, height, width, 8), dtype=np.float32)
    outputs = {name: np.zeros((7, height, width, 4), dtype=np.float32)
               for name in ("current", "current-only", "no-depth", "no-ray", "neither", "gles")}
    ribbon_color = np.asarray([8.5, 0.6, 0.2], dtype=np.float32)
    y0, y1 = (20 * height) // 52, (30 * height) // 52
    for tick in range(7):
        mask = np.zeros((height, width), dtype=np.bool_)
        if width == 1 and height == 1:
            mask[0, 0] = (tick % 2 == 0)
        else:
            x0 = ((10 + tick * 6) * width) // 80
            x1 = ((16 + tick * 6) * width) // 80
            mask[y0:max(y0 + 1, y1), x0:max(x0 + 1, x1)] = True
        present = bg.copy()
        present[mask] = ribbon_color
        depth = bg_z.copy()
        depth[mask] = 0.25
        motion = np.zeros((height, width, 3), dtype=np.float32)
        if tick > 0:
            motion[mask, 0] = 9.0
        frames[tick, :, :, :3] = present
        frames[tick, :, :, 3] = depth
        frames[tick, :, :, 4:7] = motion
        frames[tick, :, :, 7] = mask.astype(np.float32)
        for name in outputs:
            outputs[name][tick, :, :, :3] = present
        if tick > 0:
            vac = (frames[tick - 1, :, :, 7] > 0) & ~mask
            outputs["no-depth"][tick, vac, :3] = 0.25 * bg[vac] + 0.75 * ribbon_color
            outputs["neither"][tick, vac, :3] = 0.15 * bg[vac] + 0.85 * ribbon_color
    return frames, outputs, ref


def _build_audit_case(tmp_path, width, height, include_dims=True, bloat_bytes=0):
    frames, outputs, ref = _dynamic_sweep(width, height)
    frozen, build, root = tmp_path / "frozen", tmp_path / "build", tmp_path / "evidence"
    case_dir = root / "fixed-case-0"
    case_dir.mkdir(parents=True)
    build.mkdir()
    source_hashes = {}
    for rel in audit.SOURCES:
        target = frozen / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"stub:{rel}\n", encoding="utf-8")
        source_hashes[rel] = audit.digest(target)
    build_hashes = {}
    for name in audit.BUILDS:
        origin = TOOL_DIR if name == "ribbon_history.py" else build
        target = origin / name
        if name != "ribbon_history.py":
            target.write_bytes(f"bin:{name}".encode("utf-8"))
        build_hashes[name] = audit.digest(target)
    region = np.any(frames[..., 7] != 0, axis=0)
    raw_path = case_dir / "raw.npz"
    with ZipFile(raw_path, "x", compression=ZIP_LZMA) as bundle:
        members = {"region": region, "input": frames[:, region], "ref": ref[region],
                   "control_keys": np.zeros((9, 3), dtype=np.float64),
                   "native_ribbon": np.zeros((33, 2, 3), dtype=np.float64)}
        members.update({name: arr[:, region] for name, arr in outputs.items()})
        for name, array in members.items():
            with bundle.open(name + ".npy", "w") as stream:
                np.lib.format.write_array(stream, array, allow_pickle=False)
                if bloat_bytes and name == "control_keys":
                    stream.write(b"\x00" * bloat_bytes)
    report = {"pid": 12345, "case": 0, "client": str(frozen), "start_ns": 100, "end_ns": 200,
              "vulkan_device": "SwiftShader Device (LLVM 16.0.0)", "source": source_hashes,
              "build": build_hashes, "raw_sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest()}
    if include_dims:
        report.update(width=width, height=height, region_pixels=int(region.sum()))
    report.update(ribbon_history.measure(outputs, frames, ref, 0.1, width=width, height=height))
    (case_dir / "receipt.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    return root, frozen, build, case_dir


class DynamicResizeAuditTests(unittest.TestCase):
    def test_audit_accepts_dynamic_resize_and_legacy_receipts(self):
        for w, h, include_dims in ((1, 1, True), (80, 52, True), (80, 52, False), (160, 90, True)):
            with tempfile.TemporaryDirectory() as tmp:
                root, frozen, build, _ = _build_audit_case(Path(tmp), w, h, include_dims=include_dims)
                result = audit.verify(root, frozen, build, TOOL_DIR, 0)
                self.assertLess(result["values"]["current"], audit.LOCAL_WORST_LIMIT)
                self.assertGreaterEqual(result["exposed_psnr"]["current"], audit.EXPOSED_PSNR_MIN_DB)
                self.assertGreaterEqual(result["exposed_ssim"]["current"], audit.EXPOSED_SSIM_MIN)
                self.assertEqual(result["roi_clamping_violation_rate"]["current"], 0.0)

    def test_audit_dynamic_limits_scale_to_4k_and_reject_oversized_archive(self):
        for w, h, roi in ((1920, 1080, 200_000), (3840, 2160, 400_000)):
            archive_lim, uncomp_lim = audit.raw_archive_limits(w, h, roi)
            self.assertGreater(uncomp_lim, 1024 * 1024)
            self.assertLessEqual(uncomp_lim, audit.MAX_RAW_UNCOMPRESSED_BYTES)
            self.assertLessEqual(archive_lim, audit.MAX_RAW_UNCOMPRESSED_BYTES)
        with self.assertRaises(ValueError):
            audit.raw_archive_limits(80, 52, 80 * 52 + 1)
        with tempfile.TemporaryDirectory() as tmp:
            root, frozen, build, _ = _build_audit_case(Path(tmp), 80, 52, include_dims=True, bloat_bytes=512 * 1024)
            with self.assertRaisesRegex(ValueError, "unbounded raw tensors"):
                audit.verify(root, frozen, build, TOOL_DIR, 0)

    def test_audit_rejects_invalid_and_mismatched_receipt_dimensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, frozen, build, case_dir = _build_audit_case(Path(tmp), 80, 52, include_dims=True)
            receipt_path = case_dir / "receipt.json"
            base = json.loads(receipt_path.read_text())
            for bad_w, bad_h in ((0, 52), (4097, 52), (True, 52), (160, 90)):
                tampered = dict(base, width=bad_w, height=bad_h)
                receipt_path.write_text(json.dumps(tampered, sort_keys=True, indent=2) + "\n")
                with self.assertRaises(ValueError):
                    audit.verify(root, frozen, build, TOOL_DIR, 0)


if __name__ == "__main__":
    unittest.main()
