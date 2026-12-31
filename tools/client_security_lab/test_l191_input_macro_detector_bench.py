# 【模块职责】验证五类红蓝对抗宏检测基准台的确定性复现、量化门限、ROC-AUC 数学性质与异常遥测稳健性。
# 【上游入口与下游输出】通过 python3 -m unittest 运行；仅调用同目录基准模块与内存测试夹具，不修改任何仓库文件。
# 【线程模型与不变量】纯内存无外部状态依赖；确保所有异常边界与超长序列（>=5000 事件）均输出有限浮点值。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增用例应保持确定性种子，严禁放宽职业高玩误报上限或 ROC-AUC 验收门限。

from __future__ import annotations

import contextlib
import io
import json
import math
from pathlib import Path
import sys
import time
import unittest

LAB_DIR = Path(__file__).resolve().parent
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))

import input_macro_detector_bench as bench


class TestInputMacroDetectorBench(unittest.TestCase):
    def test_deterministic_json_reproducibility_and_strict_gate(self):
        buf_a = io.StringIO()
        buf_b = io.StringIO()
        argv = ["--seed", "20260191", "--samples-per-class", "200", "--json", "--strict-gate"]
        with contextlib.redirect_stdout(buf_a):
            code_a = bench.main(argv)
        with contextlib.redirect_stdout(buf_b):
            code_b = bench.main(argv)
        self.assertEqual(code_a, 0)
        self.assertEqual(code_b, 0)
        self.assertEqual(buf_a.getvalue(), buf_b.getvalue())

        report = json.loads(buf_a.getvalue())
        self.assertEqual(report["total_samples"], 1000)
        self.assertGreaterEqual(report["overall_roc_auc"], 0.99)
        per_class = report["per_class"]
        self.assertLessEqual(per_class["pro_human_cancel"]["rate_pct"], 0.5)
        self.assertEqual(per_class["fixed_ahk_macro"]["rate_pct"], 100.0)
        self.assertEqual(per_class["recorded_replay_macro"]["rate_pct"], 100.0)
        self.assertGreaterEqual(per_class["uniform_jitter_hw_macro_10pct"]["rate_pct"], 98.0)
        self.assertTrue(report["strict_gate"]["passed"])

    def test_confusion_matrix_consistency_and_text_cli(self):
        report = bench.run_benchmark(seed=20260191, samples_per_class=60, max_pro_fpr=0.005)
        cm = report["confusion_matrix"]
        self.assertEqual(cm["tp"] + cm["fp"] + cm["tn"] + cm["fn"], report["total_samples"])
        self.assertEqual(cm["tn"] + cm["fp"], 120)
        self.assertEqual(cm["tp"] + cm["fn"], 180)

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = bench.main(["--seed", "20260191", "--samples-per-class", "40", "--strict-gate"])
        self.assertEqual(code, 0)
        self.assertIn("Overall ROC-AUC:", buf.getvalue())
        self.assertIn("Strict Gate Passed: True", buf.getvalue())

    def test_roc_auc_mathematical_properties(self):
        _, auc_perfect = bench.compute_roc_and_auc([0, 0, 0, 1, 1, 1], [1.0, 2.0, 3.0, 10.0, 20.0, 30.0])
        self.assertAlmostEqual(auc_perfect, 1.0, places=9)

        _, auc_tied = bench.compute_roc_and_auc([0, 1, 0, 1, 0, 1], [5.0, 5.0, 5.0, 5.0, 5.0, 5.0])
        self.assertAlmostEqual(auc_tied, 0.5, places=9)

        _, auc_inverted = bench.compute_roc_and_auc([1, 1, 0, 0], [1.0, 2.0, 9.0, 10.0])
        self.assertAlmostEqual(auc_inverted, 0.0, places=9)

        _, auc_single_class = bench.compute_roc_and_auc([0, 0, 0], [1.0, 2.0, 3.0])
        self.assertAlmostEqual(auc_single_class, 0.5, places=9)

    def test_threshold_calibration_respects_max_pro_fpr(self):
        pro_scores = [float(i) for i in range(200)]
        human_scores = pro_scores + [float(i) * 0.5 for i in range(200)]
        macro_scores = [195.0 + float(i) * 0.2 for i in range(300)]
        thr = bench.calibrate_threshold(pro_scores, human_scores, macro_scores, max_pro_fpr=0.005)
        pro_fpr = sum(1 for s in pro_scores if s >= thr) / len(pro_scores)
        self.assertLessEqual(pro_fpr, 0.005 + 1e-12)

    def test_strict_gate_detects_degraded_report(self):
        report = bench.run_benchmark(seed=20260191, samples_per_class=40, max_pro_fpr=0.005)
        report["per_class"]["pro_human_cancel"]["rate_pct"] = 2.5
        gate = bench.evaluate_strict_gate(report, max_pro_fpr=0.005)
        self.assertFalse(gate["passed"])
        self.assertFalse(gate["checks"]["pro_human_cancel_fpr_le_limit"])

    def test_empty_and_single_event_traces(self):
        self.assertEqual(bench.score_sequence([]), 0.0)
        single = [bench.InputEvent(100.0, "Q", 40.0, 500.0, 300.0)]
        self.assertEqual(bench.score_sequence(single), 0.0)
        feats = bench.extract_features(single)
        self.assertTrue(all(math.isfinite(v) for v in feats.values()))

    def test_negative_timestamps_and_clock_rollback(self):
        negative_trace = [
            bench.InputEvent(-5000.0 + i * 95.0, "Q", 45.0, 400.0 + i * 3.0, 300.0 + i * 2.0)
            for i in range(30)
        ]
        neg_score = bench.score_sequence(negative_trace)
        self.assertTrue(math.isfinite(neg_score))

        rollback_trace = [
            bench.InputEvent(1000.0 - i * 40.0 if i % 3 == 0 else 1000.0 + i * 50.0, "E", 40.0, 500.0, 300.0)
            for i in range(30)
        ]
        rb_feats = bench.extract_features(rollback_trace)
        rb_score = bench.score_sequence(rollback_trace)
        self.assertGreater(rb_feats["rollback_count"], 0.0)
        self.assertTrue(math.isfinite(rb_score))
        self.assertTrue(all(math.isfinite(v) for v in rb_feats.values()))

    def test_duplicate_zero_interval_and_nan_fields(self):
        dup_trace = [bench.InputEvent(1234.0, "R", 0.0, 600.0, 400.0) for _ in range(35)]
        dup_score = bench.score_sequence(dup_trace)
        self.assertTrue(math.isfinite(dup_score))

        corrupt_trace = [
            {"t_ms": float("nan"), "key": "Q", "hold_ms": float("inf"), "x": float("-inf"), "y": 100.0}
            for _ in range(10)
        ]
        corrupt_score = bench.score_sequence(corrupt_trace)
        self.assertTrue(math.isfinite(corrupt_score))

    def test_ultra_long_sequence_stability_and_latency(self):
        long_trace = [
            bench.InputEvent(
                float(i * 80 + (i % 7) * 5),
                bench.COMBO_KEYS[i % len(bench.COMBO_KEYS)],
                42.0 + (i % 5) * 3.0,
                500.0 + math.sin(i * 0.2) * 30.0,
                300.0 + math.cos(i * 0.2) * 30.0,
            )
            for i in range(6000)
        ]
        t0 = time.monotonic()
        score = bench.score_sequence(long_trace)
        elapsed = time.monotonic() - t0
        self.assertTrue(math.isfinite(score))
        self.assertLess(elapsed, 1.0)


if __name__ == "__main__":
    unittest.main()
