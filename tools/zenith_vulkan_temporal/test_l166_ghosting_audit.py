"""【模块职责】纯 Python/NumPy 离线验证刀光审计链路的 PSNR、SSIM、邻域钳制与人工遮挡检出。
【上游入口与下游输出】直接导入同目录审计脚本与参考实现，通过 unittest 输出通过/失败判定。
【线程模型与不变量】纯 CPU 单进程确定性测试，使用临时目录构造合成证物，不依赖 Vulkan 硬件。
【安全修改指南】保持对零分母 NaN 显式抛错与人工遮挡 100% 检出率的断言，不放宽阈值。
"""
import hashlib
import json
from pathlib import Path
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
import check
import ribbon_history as rh
from zenith.optics import temporal_reference


def _synthetic_sweep(zero_contrast=False):
    h, w = rh.HEIGHT, rh.WIDTH
    bg, bg_z = rh.background(0)
    ref = np.concatenate((bg, bg_z[..., None]), axis=2)
    frames = np.zeros((7, h, w, 8), dtype=np.float32)
    current_out = np.zeros((7, h, w, 4), dtype=np.float32)
    current_only = np.zeros((7, h, w, 4), dtype=np.float32)
    no_depth = np.zeros((7, h, w, 4), dtype=np.float32)
    no_ray = np.zeros((7, h, w, 4), dtype=np.float32)
    neither = np.zeros((7, h, w, 4), dtype=np.float32)
    ribbon_color = np.asarray([8.5, 0.6, 0.2], dtype=np.float32)
    for tick in range(7):
        x0 = 10 + tick * 6
        x1 = x0 + 6
        mask = np.zeros((h, w), dtype=np.bool_)
        mask[20:30, x0:x1] = True
        present = bg.copy()
        if not zero_contrast:
            present[mask] = ribbon_color
        depth = bg_z.copy()
        depth[mask] = 0.25
        motion = np.zeros((h, w, 3), dtype=np.float32)
        if tick > 0:
            motion[mask, 0] = 9.0
        frames[tick, :, :, :3] = present
        frames[tick, :, :, 3] = depth
        frames[tick, :, :, 4:7] = motion
        frames[tick, :, :, 7] = mask.astype(np.float32)
        current_only[tick, :, :, :3] = present
        current_out[tick, :, :, :3] = present
        no_ray[tick, :, :, :3] = present
        no_depth[tick, :, :, :3] = present
        neither[tick, :, :, :3] = present
        if tick > 0:
            prev_mask = frames[tick - 1, :, :, 7] > 0
            vac = prev_mask & ~mask
            no_depth[tick, vac, :3] = 0.25 * bg[vac] + 0.75 * ribbon_color
            neither[tick, vac, :3] = 0.15 * bg[vac] + 0.85 * ribbon_color
    outputs = {"current": current_out, "current-only": current_only, "no-depth": no_depth,
               "no-ray": no_ray, "neither": neither, "gles": current_out.copy()}
    return frames, outputs, ref


def _write_raw_npz(raw_path, frames, outputs, ref):
    region = np.any(frames[..., 7] != 0, axis=0)
    with ZipFile(raw_path, "x", compression=ZIP_LZMA) as bundle:
        members = {"region": region, "input": frames[:, region], "ref": ref[region],
                   "control_keys": np.zeros((9, 3), dtype=np.float64),
                   "native_ribbon": np.zeros((33, 2, 3), dtype=np.float64)}
        members.update({name: arr[:, region] for name, arr in outputs.items()})
        for name, array in members.items():
            with bundle.open(name + ".npy", "w") as stream:
                np.lib.format.write_array(stream, array, allow_pickle=False)


def _write_mock_evidence(tmp_path, frames, outputs, ref):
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
    raw_path = case_dir / "raw.npz"
    _write_raw_npz(raw_path, frames, outputs, ref)
    report = {"pid": 12345, "case": 0, "client": str(frozen), "start_ns": 100, "end_ns": 200,
              "vulkan_device": "SwiftShader Device (LLVM 16.0.0)", "source": source_hashes,
              "build": build_hashes, "raw_sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest()}
    report.update(rh.measure(outputs, frames, ref, 0.1))
    (case_dir / "receipt.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    return root, frozen, build, case_dir


class TestL166GhostingAudit(unittest.TestCase):
    def test_psnr_numerical_correctness(self):
        base = np.full((16, 16, 3), 0.5, dtype=np.float64)
        self.assertEqual(rh.compute_psnr(base, base, 1.0), rh.PSNR_CEILING_DB)
        self.assertAlmostEqual(rh.compute_psnr(base + 0.1, base, 1.0), 20.0, places=6)
        self.assertAlmostEqual(rh.compute_psnr(base + 0.01, base, 1.0), 40.0, places=6)
        self.assertAlmostEqual(audit.compute_psnr(base + 0.1, base, 1.0), 20.0, places=6)
        bad = base.copy()
        bad[0, 0, 0] = np.nan
        with self.assertRaises(ValueError):
            rh.compute_psnr(bad, base, 1.0)
        with self.assertRaises(ValueError):
            rh.compute_psnr(base, base, 0.0)

    def test_ssim_numerical_correctness(self):
        y, x = np.indices((24, 24))
        sharp = np.stack((0.5 + 0.4 * np.sin(x * 0.9), 0.5 + 0.4 * np.cos(y * 0.8),
                          0.5 + 0.3 * np.sin((x + y) * 0.7)), axis=2)
        self.assertAlmostEqual(rh.compute_ssim(sharp, sharp, 1.0), 1.0, places=10)
        self.assertAlmostEqual(audit.compute_ssim(sharp.reshape(-1, 3), sharp.reshape(-1, 3), 1.0),
                               1.0, places=10)
        blurred = rh.inject_artificial_ghosting(sharp, sharp, np.zeros((24, 24), dtype=bool),
                                                "low_pass_blur")
        self.assertLess(rh.compute_ssim(blurred, sharp, 1.0), 0.85)
        corrupted = sharp.copy()
        corrupted[1, 1, 0] = np.inf
        with self.assertRaises(ValueError):
            rh.compute_ssim(corrupted, sharp, 1.0)

    def test_ycocg_clamping_violation_rate(self):
        for scene in (temporal_reference.moving_plate(), check.whip_pan(), check.foreground_jump()):
            _, present, motion, _, _, _ = scene
            resolved = temporal_reference.cpu(scene)[:, :, :3]
            self.assertEqual(rh.compute_clamping_violation_rate(resolved, present, motion[:, :, :2]), 0.0)
            self.assertEqual(check.clamping_violation_rate(resolved, present, motion[:, :, :2]), 0.0)
        bg = np.full((16, 16, 3), 0.15, dtype=np.float64)
        leaked = bg.copy()
        leaked[4:8, 4:8] = [4.0, 0.5, 0.2]
        rate = rh.compute_clamping_violation_rate(leaked, bg)
        self.assertAlmostEqual(rate, 16.0 / 256.0, places=8)

    def test_zero_denominator_and_nan_raise_value_error_in_measure(self):
        frames, outputs, ref = _synthetic_sweep(zero_contrast=False)
        frames[0, 24, 12, :3] = ref[24, 12, :3]
        with self.assertRaisesRegex(ValueError, "non-positive contrast denominator"):
            rh.measure(outputs, frames, ref, 0.1)
        frames_ok, outputs_nan, ref_ok = _synthetic_sweep(zero_contrast=False)
        outputs_nan["current"][2, 24, 12, 0] = np.nan
        with self.assertRaisesRegex(ValueError, "non-finite"):
            rh.measure(outputs_nan, frames_ok, ref_ok, 0.1)

    def test_artificial_occlusion_detection_rate_is_100_percent(self):
        summary = rh.audit_synthetic_controls()
        self.assertEqual(summary["detection_rate"], 1.0)
        self.assertEqual(summary["detected"], summary["total"])
        self.assertGreaterEqual(summary["total"], 8)
        for scene in (temporal_reference.moving_plate(), check.whip_pan(), check.foreground_jump()):
            controls = check.evaluate_negative_controls(temporal_reference.cpu, scene)
            self.assertIsNotNone(controls)
            self.assertTrue(all(item["detected"] for item in controls.values()))

    def test_audit_ribbon_history_independent_roundtrip_and_tamper_guard(self):
        frames, outputs, ref = _synthetic_sweep(zero_contrast=False)
        with tempfile.TemporaryDirectory() as tmp:
            root, frozen, build, case_dir = _write_mock_evidence(Path(tmp), frames, outputs, ref)
            result = audit.verify(root, frozen, build, TOOL_DIR, 0)
            self.assertLess(result["values"]["current"], 0.005)
            self.assertGreaterEqual(result["exposed_psnr"]["current"], 45.0)
            self.assertGreaterEqual(result["exposed_ssim"]["current"], 0.99)
            self.assertEqual(result["roi_clamping_violation_rate"]["current"], 0.0)
            receipt_path = case_dir / "receipt.json"
            tampered = json.loads(receipt_path.read_text())
            tampered["exposed_psnr"]["current"] = 10.0
            receipt_path.write_text(json.dumps(tampered, sort_keys=True, indent=2) + "\n")
            with self.assertRaises(ValueError):
                audit.verify(root, frozen, build, TOOL_DIR, 0)

    def test_audit_ribbon_history_rejects_zero_contrast_denominator(self):
        frames, outputs, ref = _synthetic_sweep(zero_contrast=False)
        with tempfile.TemporaryDirectory() as tmp:
            root, frozen, build, case_dir = _write_mock_evidence(Path(tmp), frames, outputs, ref)
            frames[0, 24, 12, :3] = ref[24, 12, :3]
            outputs["current-only"][0, 24, 12, :3] = ref[24, 12, :3]
            raw_path = case_dir / "raw.npz"
            raw_path.unlink()
            _write_raw_npz(raw_path, frames, outputs, ref)
            receipt_path = case_dir / "receipt.json"
            receipt = json.loads(receipt_path.read_text())
            receipt["raw_sha256"] = hashlib.sha256(raw_path.read_bytes()).hexdigest()
            receipt_path.write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
            with self.assertRaisesRegex(ValueError, "non-positive contrast denominator"):
                audit.verify(root, frozen, build, TOOL_DIR, 0)


if __name__ == "__main__":
    unittest.main()
