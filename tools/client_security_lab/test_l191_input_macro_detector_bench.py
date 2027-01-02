# 【模块职责】验证收口后的多维统计学宏检测基准台、标定门禁、超长边界稳健性与 FairPlay 匿名契约。
# 【上游入口与下游输出】通过 unittest 调用 input_macro_detector_bench 模块与 CLI，输出离线断言结果。
# 【线程模型与不变量】固定随机种子可复现、零文件写入副作用；严格校验有限浮点、零 PII 与 450/50/3 代码红线。
# 【安全修改指南】保持纯标准库离线测试且不触碰存量文件，运行 python3 -m unittest -v tools/client_security_lab/test_l191_input_macro_detector_bench.py。

from __future__ import annotations

import ast
import contextlib
import dataclasses
import importlib.util
import io
import json
import math
import pathlib
import random
import statistics
import subprocess
import sys
import time
import unittest

LAB_DIR = pathlib.Path(__file__).resolve().parent
BENCH_PATH = LAB_DIR / "input_macro_detector_bench.py"
TEST_PATH = pathlib.Path(__file__).resolve()


def _load_bench_module():
    spec = importlib.util.spec_from_file_location("input_macro_detector_bench", BENCH_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bench = _load_bench_module()


def _iter_floats(mapping: dict) -> list[tuple[str, float]]:
    items: list[tuple[str, float]] = []
    for name, value in mapping.items():
        if isinstance(value, dict):
            items.extend((f"{name}.{k}", v) for k, v in value.items() if isinstance(v, float))
        elif isinstance(value, float):
            items.append((name, value))
    return items


def _assert_all_finite(test: unittest.TestCase, result) -> None:
    test.assertTrue(math.isfinite(result.score))
    test.assertGreaterEqual(result.score, 0.0)
    test.assertLessEqual(result.score, 1.0)
    for name, value in _iter_floats(dataclasses.asdict(result.features)):
        test.assertTrue(math.isfinite(value), f"non-finite feature: {name}={value}")


def _max_control_nesting(node: ast.AST, depth: int = 0) -> int:
    control_types = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try)
    next_depth = depth + 1 if isinstance(node, control_types) else depth
    return max((_max_control_nesting(child, next_depth) for child in ast.iter_child_nodes(node)), default=next_depth)


class TestInputMacroDetectorBench(unittest.TestCase):
    def test_five_class_feature_separation(self) -> None:
        rng = random.Random(191)
        pro_ks_diff: list[float] = []
        unif_ks_diff: list[float] = []
        unif_kurts: list[float] = []
        for _ in range(25):
            pro_res = bench.detect_macro(
                bench._gen_sample("pro_human_cancel", rng, 96),
                bench._gen_mouse_human(rng, 10_000_000_000, 48),
            )
            _assert_all_finite(self, pro_res)
            pro_ks_diff.append(pro_res.features.iki.ks_uniform - pro_res.features.iki.ks_lognormal)

            unif_res = bench.detect_macro(
                bench._gen_sample("uniform_jitter_hw_macro_10pct", rng, 96),
                bench._gen_mouse_human(rng, 10_000_000_000, 48),
            )
            _assert_all_finite(self, unif_res)
            self.assertTrue(unif_res.is_macro)
            self.assertIn("uniform_jitter_distribution", unif_res.reasons)
            unif_ks_diff.append(unif_res.features.iki.ks_uniform - unif_res.features.iki.ks_lognormal)
            unif_kurts.append(unif_res.features.iki.excess_kurtosis)

        self.assertGreater(statistics.fmean(pro_ks_diff), 0.02)
        self.assertLess(statistics.fmean(unif_ks_diff), 0.0)
        self.assertLess(statistics.fmean(unif_kurts), -0.8)

        ahk_res = bench.detect_macro(bench._gen_sample("fixed_ahk_macro", rng, 96))
        self.assertTrue(ahk_res.is_macro)
        self.assertLess(ahk_res.features.hold.cv, 0.05)

        rep_res = bench.detect_macro(bench._gen_sample("recorded_replay_macro", rng, 96))
        self.assertTrue(rep_res.is_macro)
        self.assertGreater(rep_res.features.iki.autocorr_peak, 0.85)
        self.assertGreater(rep_res.features.ngram4_repetition_ratio, 0.50)

    def test_sub_2ms_burst_and_linear_mouse_detection(self) -> None:
        actions: list[bench.ActionEvent] = []
        ts = 1_000_000_000
        for idx in range(30):
            actions.append(bench.ActionEvent(at_ns=ts, action_slot=idx % 4, is_press=True))
            actions.append(bench.ActionEvent(at_ns=ts + 800_000, action_slot=idx % 4, is_press=False))
            ts += 1_200_000
        mouse = [bench.MouseDeltaEvent(at_ns=1_000_000_000 + idx * 1_000_000, dx=5, dy=0) for idx in range(48)]
        result = bench.detect_macro(actions, mouse)
        _assert_all_finite(self, result)
        self.assertTrue(result.is_macro)
        self.assertGreater(result.features.sub_2ms_burst_ratio, 0.90)
        self.assertEqual(result.features.mouse_dir_entropy, 0.0)
        self.assertIn("low_variance_or_sub2ms_burst", result.reasons)
        self.assertIn("low_entropy_linear_mouse", result.reasons)
        payload = bench.to_fairplay_risk_payload(result)
        self.assertEqual(bench.validate_fairplay_risk_payload(payload), [])
        self.assertEqual(payload["signal_projection"]["kind"], "RATE")

    def test_cli_strict_gate_acceptance_and_determinism(self) -> None:
        cmd = [
            sys.executable, str(BENCH_PATH),
            "--seed", "191", "--samples-per-class", "200", "--max-pro-fpr", "0.005", "--strict-gate",
        ]
        proc1 = subprocess.run(cmd, check=True, capture_output=True, text=True)
        proc2 = subprocess.run(cmd, check=True, capture_output=True, text=True)
        self.assertEqual(proc1.stdout, proc2.stdout)

        report = json.loads(proc1.stdout)
        self.assertEqual(report["total_samples"], 1000)
        self.assertGreaterEqual(report["overall_roc_auc"], 0.99)
        cm = report["confusion_matrix"]
        self.assertEqual(cm["tp"] + cm["fp"] + cm["tn"] + cm["fn"], 1000)
        classes = report["classes"]
        self.assertLessEqual(classes["pro_human_cancel"]["detection_rate"], 0.005)
        self.assertEqual(classes["fixed_ahk_macro"]["detection_rate"], 1.0)
        self.assertEqual(classes["recorded_replay_macro"]["detection_rate"], 1.0)
        self.assertGreaterEqual(classes["uniform_jitter_hw_macro_10pct"]["detection_rate"], 0.98)
        self.assertTrue(report["strict_gate"]["passed"])
        self.assertEqual(bench.validate_fairplay_risk_payload(report["fairplay_risk_payload"]), [])

    def test_roc_auc_calibration_and_strict_gate_failure(self) -> None:
        self.assertAlmostEqual(bench.compute_roc_and_auc([0, 0, 1, 1], [0.1, 0.2, 0.8, 0.9])[1], 1.0, places=9)
        self.assertAlmostEqual(bench.compute_roc_and_auc([0, 1, 0, 1], [0.5, 0.5, 0.5, 0.5])[1], 0.5, places=9)
        self.assertAlmostEqual(bench.compute_roc_and_auc([1, 1, 0, 0], [0.1, 0.2, 0.8, 0.9])[1], 0.0, places=9)
        self.assertAlmostEqual(bench.compute_roc_and_auc([0, 0, 0], [0.1, 0.2, 0.3])[1], 0.5, places=9)

        pro_scores = [i / 200.0 for i in range(200)]
        macro_scores = [0.98 + i * 0.0001 for i in range(300)]
        thr = bench.calibrate_threshold(pro_scores, pro_scores, macro_scores, max_pro_fpr=0.005)
        self.assertLessEqual(sum(1 for s in pro_scores if s >= thr) / len(pro_scores), 0.005 + 1e-12)

        report = bench.run_benchmark(seed=191, samples_per_class=40, max_pro_fpr=0.005)
        report["classes"]["pro_human_cancel"]["detection_rate"] = 0.05
        gate = bench.evaluate_strict_gate(report, max_pro_fpr=0.005)
        self.assertFalse(gate["passed"])
        self.assertFalse(gate["checks"]["pro_human_cancel_fpr_le_limit"])

    def test_empty_single_negative_and_clock_rollback(self) -> None:
        empty_res = bench.detect_macro([], [])
        _assert_all_finite(self, empty_res)
        self.assertFalse(empty_res.is_macro)
        empty_payload = bench.to_fairplay_risk_payload(empty_res)
        self.assertEqual(bench.validate_fairplay_risk_payload(empty_payload), [])
        self.assertEqual(empty_payload["signal_projection"]["kind"], "OK")

        single_res = bench.detect_macro([bench.ActionEvent(at_ns=10_000_000, action_slot=0, is_press=True)])
        _assert_all_finite(self, single_res)
        self.assertFalse(single_res.is_macro)

        rollback_actions = [
            bench.ActionEvent(at_ns=-500_000, action_slot=0, is_press=True),
            bench.ActionEvent(at_ns=10_000_000, action_slot=0, is_press=True),
            bench.ActionEvent(at_ns=5_000_000, action_slot=0, is_press=False),
            bench.ActionEvent(at_ns=40_000_000, action_slot=0, is_press=False),
            bench.ActionEvent(at_ns=100_000_000, action_slot=1, is_press=True),
            bench.ActionEvent(at_ns=90_000_000, action_slot=1, is_press=False),
            bench.ActionEvent(at_ns=135_000_000, action_slot=1, is_press=False),
        ]
        rb_res = bench.detect_macro(rollback_actions, [bench.MouseDeltaEvent(at_ns=-10, dx=2, dy=1)])
        _assert_all_finite(self, rb_res)
        self.assertEqual(rb_res.features.monotonic_anomaly_count, 4)
        rb_payload = bench.to_fairplay_risk_payload(rb_res)
        self.assertEqual(bench.validate_fairplay_risk_payload(rb_payload), [])
        self.assertEqual(rb_payload["signal_projection"]["kind"], "CLOCK")
        self.assertEqual(rb_payload["signal_projection"]["weight"], 0)
        self.assertIs(rb_payload["signal_projection"]["hard"], False)

    def test_ultra_long_sequence_over_10000_events_no_silent_truncation(self) -> None:
        rng = random.Random(777)
        actions = bench._gen_sample("normal_human", rng, 5100)
        mouse = bench._gen_mouse_human(rng, 10_000_000_000, 10_200)
        self.assertGreaterEqual(len(actions), 10_200)
        t0 = time.monotonic()
        res = bench.detect_macro(actions, mouse)
        elapsed = time.monotonic() - t0
        _assert_all_finite(self, res)
        self.assertEqual(res.features.action_count, len(actions))
        self.assertEqual(res.features.mouse_count, len(mouse))
        self.assertFalse(res.is_macro)
        self.assertLess(elapsed, 2.0)

        tail_ts = actions[-1].at_ns + 100_000_000
        tail_macro: list[bench.ActionEvent] = list(actions)
        pattern_ns = (55_000_000, 115_000_000, 42_000_000, 98_000_000, 70_000_000, 130_000_000)
        for idx in range(180):
            tail_macro.append(bench.ActionEvent(at_ns=tail_ts, action_slot=idx % 6, is_press=True))
            tail_macro.append(bench.ActionEvent(at_ns=tail_ts + 20_000_000, action_slot=idx % 6, is_press=False))
            tail_ts += pattern_ns[idx % len(pattern_ns)]
        tail_res = bench.detect_macro(tail_macro, mouse)
        _assert_all_finite(self, tail_res)
        self.assertEqual(tail_res.features.action_count, len(tail_macro))
        self.assertGreater(tail_res.features.iki.autocorr_peak, 0.85)

    def test_fairplay_grades_sanitization_and_validator_guards(self) -> None:
        for score, expected in [
            (-5.0, "PASS"), (29.99, "PASS"), (30.0, "OBSERVE"), (59.99, "OBSERVE"),
            (60.0, "CORRECT"), (84.99, "CORRECT"), (85.0, "QUARANTINE"), (99.99, "QUARANTINE"),
            (100.0, "AUTO_SUSPEND"), (150.0, "AUTO_SUSPEND"),
        ]:
            self.assertEqual(bench.recommend_fairplay_grade(score), expected)

        dirty = {
            "iki_count": 20, "mean_interval_sec": math.nan, "min_interval_sec": -1.0,
            "max_interval_sec": math.inf, "min_ipi_std_us": math.nan, "monotonic_anomaly_count": -2,
        }
        clean_payload = bench.to_fairplay_risk_payload(dirty, risk_score=math.nan, allowed_threshold=math.inf)
        self.assertEqual(bench.validate_fairplay_risk_payload(clean_payload), [])
        self.assertEqual(clean_payload["registry_projection"]["score"], 0.0)

        base = bench.to_fairplay_risk_payload({"iki_count": 24, "mean_interval_sec": 0.08}, risk_score=72.0)
        self.assertEqual(bench.validate_fairplay_risk_payload(base), [])
        self.assertEqual(base["signal_projection"]["kind"], "SEQUENCE")
        self.assertIs(base["registry_projection"]["review_only"], True)

        for mutator, needle in [
            (lambda p: p.__setitem__("account_key", "u1"), "forbidden PII"),
            (lambda p: p["signal_projection"].__setitem__("hard", True), "hard must be False"),
            (lambda p: p["signal_projection"].__setitem__("weight", -1), "weight"),
            (lambda p: p["registry_projection"].__setitem__("review_only", False), "review_only"),
            (lambda p: p["signal_projection"].__setitem__("observed", float("nan")), "json serialization"),
        ]:
            bad = json.loads(json.dumps(base))
            mutator(bad)
            self.assertTrue(any(needle in err for err in bench.validate_fairplay_risk_payload(bad)))

    def test_privacy_pure_stdlib_and_agents_guardrails(self) -> None:
        self.assertEqual({f.name for f in dataclasses.fields(bench.ActionEvent)}, {"at_ns", "action_slot", "is_press"})
        self.assertEqual({f.name for f in dataclasses.fields(bench.MouseDeltaEvent)}, {"at_ns", "dx", "dy"})

        allowed = {"__future__", "argparse", "collections", "dataclasses", "json", "math", "random", "statistics", "typing"}
        for path in (BENCH_PATH, TEST_PATH):
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(len(lines), 450, f"{path.name} exceeds 450 lines: {len(lines)}")
            for idx in range(4):
                self.assertTrue(lines[idx].startswith("# 【"), f"{path.name} missing 4-line Chinese header")
            tree = ast.parse("\n".join(lines))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    fn_len = (node.end_lineno or node.lineno) - node.lineno + 1
                    self.assertLessEqual(fn_len, 50, f"{path.name}:{node.name} exceeds 50 lines: {fn_len}")
                    self.assertLessEqual(_max_control_nesting(node), 3, f"{path.name}:{node.name} nesting > 3")
        bench_tree = ast.parse(BENCH_PATH.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(bench_tree):
            if isinstance(node, ast.Import):
                imported.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertTrue(imported.issubset(allowed), f"unexpected imports: {imported - allowed}")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(bench.main(["--seed", "191", "--samples-per-class", "20", "--json"]), 0)
        self.assertIn("fairplay_risk_payload", json.loads(buf.getvalue()))


if __name__ == "__main__":
    unittest.main()
