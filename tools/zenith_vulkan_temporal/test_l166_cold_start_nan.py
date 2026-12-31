"""【模块职责】验证时域渲染冷启动清零、缩放切帧复位与单帧 NaN/Inf 跨帧阻断。
【上游入口与下游输出】冷编译 draw.cpp 与冻结 HLSL，在 CPU Vulkan 后端运行实测回归。
【线程模型与不变量】每个用例使用独立临时目录，单进程同步执行，不改动仓内夹具。
【安全修改指南】保持对正常有限输入的 < 3e-6 逐像素一致性断言，不放宽清除率阈值。
"""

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
REPO_ROOT = TOOL_DIR.parents[1]
OPTICS_DIR = REPO_ROOT / "zenith" / "optics"
PLANES = ("currentColor", "oldColor", "velocity", "currentDepth", "oldDepth")

if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import ribbon_history  # noqa: E402
from zenith.optics import temporal_reference  # noqa: E402


def find_cpu_icd():
    configured = os.environ.get("VK_DRIVER_FILES") or os.environ.get("VK_ICD_FILENAMES")
    if configured:
        return configured
    candidates = [
        Path("/usr/share/vulkan/icd.d/lvp_icd.json"),
        Path("/usr/share/vulkan/icd.d/lvp_icd.x86_64.json"),
    ]
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def compile_shaders(work_dir):
    quad_spv = work_dir / "quad.spv"
    temporal_spv = work_dir / "temporal.spv"
    dxc = shutil.which("dxc")
    if dxc:
        base = [dxc, "-spirv", "-fspv-target-env=vulkan1.0", "-I", str(OPTICS_DIR)]
        subprocess.run([*base, "-T", "vs_6_0", "-E", "Fullscreen",
                        str(TOOL_DIR / "fullscreen.hlsl"), "-Fo", str(quad_spv)],
                       check=True, capture_output=True, text=True)
        subprocess.run([*base, "-T", "ps_6_0", "-E", "TemporalMain",
                        str(OPTICS_DIR / "temporal_pixels.hlsl"), "-Fo", str(temporal_spv)],
                       check=True, capture_output=True, text=True)
        return quad_spv, temporal_spv
    glslang = shutil.which("glslangValidator")
    if not glslang:
        raise unittest.SkipTest("Neither dxc nor glslangValidator is available")
    subprocess.run([glslang, "-D", "-V", "--target-env", "vulkan1.0", "-S", "vert",
                    "-e", "Fullscreen", "-o", str(quad_spv),
                    str(TOOL_DIR / "fullscreen.hlsl")],
                   check=True, capture_output=True, text=True)
    subprocess.run([glslang, "-D", "-V", "--target-env", "vulkan1.0", "-S", "frag",
                    "-e", "TemporalMain", f"-I{OPTICS_DIR}", "-o", str(temporal_spv),
                    str(OPTICS_DIR / "temporal_pixels.hlsl")],
                   check=True, capture_output=True, text=True)
    return quad_spv, temporal_spv


def make_scene(width, height, seed=0):
    y, x = np.indices((height, width))
    present = np.stack((
        0.15 + 0.01 * x + 0.02 * np.sin(x * 0.4 + seed),
        0.22 + 0.01 * y + 0.02 * np.cos(y * 0.3 - seed),
        0.31 + 0.005 * (x + y),
    ), axis=2).astype("<f4")
    old = np.roll(present, -1, axis=1).astype("<f4")
    depth = np.full((height, width), 0.55, dtype="<f4")
    old_depth = depth.copy()
    velocity = np.zeros((height, width, 4), dtype="<f4")
    velocity[:, :, 3] = 1.0
    velocity[2:-2, 2:-2, 0] = 1.0
    return old, present, velocity, depth, old_depth, None


def pack_input(scene, cut=0):
    textures = temporal_reference.inputs(scene)
    height, width = scene[1].shape[:2]
    ubo = struct.pack("<5fI8x", float(width), float(height), 8.0, 0.03, 0.9, int(cut))
    return b"".join(textures[key].tobytes() for key in PLANES) + ubo


class TestColdStartAndNanGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="zenith_cold_start_nan_")
        cls.work = Path(cls.tmp.name)
        cls.icd = find_cpu_icd()
        if not cls.icd:
            raise unittest.SkipTest("No CPU Vulkan ICD found")
        cls.draw_bin = cls.work / "draw"
        subprocess.run(["g++", "-std=c++17", "-O2", "-Wall", "-I", "/usr/include",
                        str(TOOL_DIR / "draw.cpp"), "-Wl,-l:libvulkan.so.1",
                        "-o", str(cls.draw_bin)],
                       check=True, capture_output=True, text=True)
        cls.quad_spv, cls.temporal_spv = compile_shaders(cls.work)
        cls.env = dict(os.environ)
        cls.env["VK_DRIVER_FILES"] = cls.icd

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def invoke_draw(self, scene, cut=0, extra_args=(), expect_ok=True):
        height, width = scene[1].shape[:2]
        src = self.work / "in.raw"
        dst = self.work / "out.raw"
        if dst.exists():
            dst.unlink()
        src.write_bytes(pack_input(scene, cut=cut))
        cmd = [str(self.draw_bin), str(width), str(height),
               str(self.quad_spv), str(self.temporal_spv),
               str(src), str(dst), *extra_args]
        proc = subprocess.run(cmd, env=self.env, capture_output=True, text=True, timeout=30)
        if expect_ok:
            self.assertEqual(proc.returncode, 0, f"draw failed: {proc.stderr}")
            return np.frombuffer(dst.read_bytes(), dtype="<f4").reshape(height, width, 4)
        self.assertNotEqual(proc.returncode, 0, "draw unexpectedly succeeded")
        self.assertFalse(dst.exists(), "output.raw must not be written on failure")
        return proc.stderr

    def test_draw_source_uses_explicit_clear_load_op(self):
        source = (TOOL_DIR / "draw.cpp").read_text(encoding="utf-8")
        self.assertIn("VK_ATTACHMENT_LOAD_OP_CLEAR", source)
        self.assertNotIn("VK_ATTACHMENT_LOAD_OP_DONT_CARE", source)
        self.assertIn("clearValueCount = 1", source)
        self.assertIn("pClearValues = &clear", source)

    def test_ribbon_history_cold_start_and_history_validation(self):
        self.assertTrue(ribbon_history.needs_cold_start(0, None, (52, 80)))
        self.assertFalse(ribbon_history.needs_cold_start(1, (52, 80), (52, 80)))
        self.assertTrue(ribbon_history.needs_cold_start(2, (52, 80), (64, 96)))
        good = np.zeros((4, 4, 4), dtype="<f4")
        self.assertEqual(ribbon_history.validated_history(good, "test").shape, (4, 4, 3))
        bad_nan = good.copy()
        bad_nan[1, 1, 0] = np.nan
        with self.assertRaises(ValueError):
            ribbon_history.validated_history(bad_nan, "nan")
        bad_inf = good.copy()
        bad_inf[0, 2, 1] = np.inf
        with self.assertRaises(ValueError):
            ribbon_history.validated_history(bad_inf, "inf")

    def test_first_frame_dirty_history_cleared_by_camera_cut(self):
        old, present, velocity, depth, old_depth, _ = make_scene(24, 16)
        old[:, :] = np.asarray([99.0, -50.0, 42.0], dtype="<f4")
        old[4, 7, 0] = np.nan
        out = self.invoke_draw((old, present, velocity, depth, old_depth, None), cut=1)
        self.assertTrue(np.isfinite(out).all())
        self.assertEqual(float(np.max(np.abs(out[:, :, :3] - present))), 0.0)
        self.assertTrue(np.all(out[:, :, 3] == 0.0))

    def test_resize_cold_start_clears_previous_history(self):
        scene_a = make_scene(16, 12, seed=1)
        out_a = self.invoke_draw(scene_a, cut=int(ribbon_history.needs_cold_start(0, None, (12, 16))))
        self.assertTrue(np.isfinite(out_a).all())
        old_b, present_b, vel_b, depth_b, old_depth_b, _ = make_scene(24, 18, seed=2)
        old_b[:, :] = np.asarray([77.0, 88.0, 99.0], dtype="<f4")
        cold = ribbon_history.needs_cold_start(1, (12, 16), present_b.shape[:2])
        self.assertTrue(cold)
        out_b = self.invoke_draw((old_b, present_b, vel_b, depth_b, old_depth_b, None), cut=int(cold))
        self.assertTrue(np.isfinite(out_b).all())
        self.assertEqual(float(np.max(np.abs(out_b[:, :, :3] - present_b))), 0.0)
        self.assertTrue(np.all(out_b[:, :, 3] == 0.0))

    def test_single_frame_nan_injection_five_frame_clearance_100_percent(self):
        old, present, velocity, depth, old_depth, _ = make_scene(24, 16, seed=3)
        old[8, 12, 1] = np.nan
        history = old
        clean_frames = 0
        for tick in range(5):
            _, frame_present, frame_vel, frame_depth, _, _ = make_scene(24, 16, seed=3 + tick)
            out = self.invoke_draw((history, frame_present, frame_vel, frame_depth, old_depth, None), cut=0)
            if np.isfinite(out).all():
                clean_frames += 1
            if tick == 0:
                self.assertEqual(float(np.max(np.abs(out[:, :, :3] - frame_present))), 0.0)
                self.assertTrue(np.all(out[:, :, 3] == 0.0))
            history = ribbon_history.validated_history(out, f"tick-{tick}")
            old_depth = frame_depth
        clearance_rate = clean_frames / 5.0
        self.assertEqual(clearance_rate, 1.0)

    def test_single_frame_inf_and_old_depth_nan_cleared(self):
        old, present, velocity, depth, old_depth, _ = make_scene(20, 14, seed=5)
        old[3, 5, 2] = np.inf
        old_depth[6, 9] = np.nan
        out = self.invoke_draw((old, present, velocity, depth, old_depth, None), cut=0)
        self.assertTrue(np.isfinite(out).all())
        self.assertEqual(float(np.max(np.abs(out[:, :, :3] - present))), 0.0)
        self.assertTrue(np.all(out[:, :, 3] == 0.0))

    def test_strict_finite_and_current_color_nan_rejected(self):
        old, present, velocity, depth, old_depth, _ = make_scene(16, 12, seed=7)
        dirty_old = old.copy()
        dirty_old[2, 3, 0] = np.nan
        err = self.invoke_draw((dirty_old, present, velocity, depth, old_depth, None),
                               cut=0, extra_args=("TemporalMain", "--strict-finite"), expect_ok=False)
        self.assertIn("Non-finite input texture", err)
        dirty_present = present.copy()
        dirty_present[1, 1, 2] = np.nan
        err2 = self.invoke_draw((old, dirty_present, velocity, depth, old_depth, None),
                                cut=0, expect_ok=False)
        self.assertIn("Non-finite input texture", err2)

    def test_normal_finite_path_matches_cpu_reference(self):
        scene = make_scene(24, 16, seed=9)
        actual = self.invoke_draw(scene, cut=0)
        expected = temporal_reference.cpu(scene, ignore_depth=False, cut=False)
        self.assertTrue(np.isfinite(actual).all())
        self.assertLess(float(np.max(np.abs(actual - expected))), 3e-6)


if __name__ == "__main__":
    unittest.main()
