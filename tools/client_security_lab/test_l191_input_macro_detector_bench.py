# 【模块职责】验证纯标准库多维统计学宏检测引擎的五类区分度、基准验收指标与异常边界处理。
# 【上游入口与下游输出】通过 unittest 调用 input_macro_detector_bench 模块与 CLI，输出断言结果。
# 【线程模型与不变量】固定随机种子可复现、无文件写入副作用；显式校验所有输出浮点有限性与隐私契约。
# 【安全修改指南】保持测试独立且不修改存量文件，运行 python3 -m unittest tools/client_security_lab/test_l191_input_macro_detector_bench.py -v。

from __future__ import annotations

import ast
import dataclasses
import importlib.util
import json
import math
import pathlib
import random
import statistics
import subprocess
import sys
import unittest

LAB_DIR = pathlib.Path(__file__).resolve().parent
BENCH_PATH = LAB_DIR / "input_macro_detector_bench.py"


def _load_bench_module():
    spec = importlib.util.spec_from_file_location("input_macro_detector_bench", BENCH_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bench = _load_bench_module()


def _assert_all_finite(test: unittest.TestCase, result) -> None:
    test.assertTrue(math.isfinite(result.score))
    test.assertGreaterEqual(result.score, 0.0)
    test.assertLessEqual(result.score, 1.0)
    for name, value in dataclasses.asdict(result.features).items():
        if isinstance(value, float):
            test.assertTrue(math.isfinite(value), f"non-finite feature: {name}={value}")


class TestInputMacroDetectorBench(unittest.TestCase):
    def test_five_class_feature_separation(self) -> None:
        rng = random.Random(20260191)
        pro_ks_diff: list[float] = []
        unif_ks_diff: list[float] = []
        unif_kurts: list[float] = []
        for _ in range(25):
            pro_act = bench._gen_human_sample("pro_human_cancel", rng, 96)
            pro_res = bench.detect_macro(pro_act, bench._gen_mouse_human(rng, 10_000_000_000, 48))
            _assert_all_finite(self, pro_res)
            pro_ks_diff.append(pro_res.features.iki_ks_uniform - pro_res.features.iki_ks_lognormal)

            unif_act = bench._gen_macro_sample("uniform_jitter_hw_macro_10pct", rng, 96)
            unif_res = bench.detect_macro(unif_act, bench._gen_mouse_human(rng, 10_000_000_000, 48))
            _assert_all_finite(self, unif_res)
            self.assertTrue(unif_res.is_macro)
            self.assertIn("uniform_jitter_distribution", unif_res.reasons)
            unif_ks_diff.append(unif_res.features.iki_ks_uniform - unif_res.features.iki_ks_lognormal)
            unif_kurts.append(unif_res.features.iki_excess_kurtosis)

        self.assertGreater(statistics.fmean(pro_ks_diff), 0.02)
        self.assertLess(statistics.fmean(unif_ks_diff), 0.0)
        self.assertLess(statistics.fmean(unif_kurts), -0.8)

        ahk_res = bench.detect_macro(bench._gen_macro_sample("fixed_ahk_macro", rng, 96))
        self.assertTrue(ahk_res.is_macro)
        self.assertLess(ahk_res.features.hold_cv, 0.05)
        self.assertLess(ahk_res.features.iki_shannon_entropy, 1.2)

        rep_res = bench.detect_macro(bench._gen_macro_sample("recorded_replay_macro", rng, 96))
        self.assertTrue(rep_res.is_macro)
        self.assertGreater(rep_res.features.iki_autocorr_peak, 0.85)
        self.assertGreater(rep_res.features.ngram4_repetition_ratio, 0.50)

    def test_sub_2ms_burst_and_linear_mouse_detection(self) -> None:
        actions: list[bench.ActionEvent] = []
        ts = 1_000_000_000
        for idx in range(30):
            actions.append(bench.ActionEvent(at_ns=ts, action_slot=idx % 4, is_press=True))
            actions.append(bench.ActionEvent(at_ns=ts + 800_000, action_slot=idx % 4, is_press=False))
            ts += 1_200_000
        mouse = [
            bench.MouseDeltaEvent(at_ns=1_000_000_000 + idx * 1_000_000, dx=5, dy=0)
            for idx in range(48)
        ]
        result = bench.detect_macro(actions, mouse)
        _assert_all_finite(self, result)
        self.assertTrue(result.is_macro)
        self.assertGreater(result.features.sub_2ms_burst_ratio, 0.90)
        self.assertEqual(result.features.mouse_dir_entropy, 0.0)
        self.assertEqual(result.features.mouse_step_entropy, 0.0)
        self.assertIn("low_variance_or_sub2ms_burst", result.reasons)
        self.assertIn("low_entropy_linear_mouse", result.reasons)

    def test_benchmark_cli_acceptance_metrics(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(BENCH_PATH),
                "--seed",
                "20260191",
                "--samples-per-class",
                "200",
                "--json",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        report = json.loads(proc.stdout)
        self.assertGreaterEqual(report["overall_roc_auc"], 0.99)
        classes = report["classes"]
        self.assertLessEqual(classes["normal_human"]["detection_rate"], 0.005)
        self.assertLessEqual(classes["pro_human_cancel"]["detection_rate"], 0.005)
        self.assertEqual(classes["fixed_ahk_macro"]["detection_rate"], 1.0)
        self.assertEqual(classes["recorded_replay_macro"]["detection_rate"], 1.0)
        self.assertGreaterEqual(classes["uniform_jitter_hw_macro_10pct"]["detection_rate"], 0.98)

    def test_empty_trajectory_returns_finite_values(self) -> None:
        result = bench.detect_macro([], [])
        _assert_all_finite(self, result)
        self.assertFalse(result.is_macro)
        self.assertEqual(result.features.action_count, 0)
        self.assertEqual(result.features.monotonic_anomaly_count, 0)

    def test_negative_timestamps_and_clock_rollback(self) -> None:
        actions = [
            bench.ActionEvent(at_ns=-500_000, action_slot=0, is_press=True),
            bench.ActionEvent(at_ns=10_000_000, action_slot=0, is_press=True),
            bench.ActionEvent(at_ns=5_000_000, action_slot=0, is_press=False),
            bench.ActionEvent(at_ns=40_000_000, action_slot=0, is_press=False),
            bench.ActionEvent(at_ns=100_000_000, action_slot=1, is_press=True),
            bench.ActionEvent(at_ns=90_000_000, action_slot=1, is_press=False),
            bench.ActionEvent(at_ns=135_000_000, action_slot=1, is_press=False),
        ]
        mouse = [
            bench.MouseDeltaEvent(at_ns=-100, dx=3, dy=2),
            bench.MouseDeltaEvent(at_ns=20_000_000, dx=4, dy=-1),
            bench.MouseDeltaEvent(at_ns=10_000_000, dx=2, dy=2),
        ]
        result = bench.detect_macro(actions, mouse)
        _assert_all_finite(self, result)
        self.assertEqual(result.features.monotonic_anomaly_count, 5)
        self.assertEqual(result.features.action_count, 4)
        self.assertEqual(result.features.hold_count, 2)
        self.assertEqual(result.features.mouse_count, 1)

    def test_long_sequence_over_5000_events(self) -> None:
        rng = random.Random(777)
        actions = bench._gen_human_sample("normal_human", rng, 2600)
        mouse = bench._gen_mouse_human(rng, 10_000_000_000, 5200)
        self.assertGreaterEqual(len(actions), 5200)
        result = bench.detect_macro(actions, mouse)
        _assert_all_finite(self, result)
        self.assertEqual(result.features.action_count, 5200)
        self.assertEqual(result.features.mouse_count, 5200)
        self.assertFalse(result.is_macro)

    def test_privacy_contract_and_pure_stdlib_imports(self) -> None:
        action_fields = {f.name for f in dataclasses.fields(bench.ActionEvent)}
        mouse_fields = {f.name for f in dataclasses.fields(bench.MouseDeltaEvent)}
        self.assertEqual(action_fields, {"at_ns", "action_slot", "is_press"})
        self.assertEqual(mouse_fields, {"at_ns", "dx", "dy"})

        allowed = {
            "__future__",
            "argparse",
            "collections",
            "dataclasses",
            "json",
            "math",
            "random",
            "statistics",
        }
        tree = ast.parse(BENCH_PATH.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertTrue(imported.issubset(allowed), f"unexpected imports: {imported - allowed}")


if __name__ == "__main__":
    unittest.main()
