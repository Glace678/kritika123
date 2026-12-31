# 【模块职责】验证 L191 客户端宏检测基准台与 FairPlay 匿名风险 JSON 适配器的全量契约与边界行为。
# 【上游入口与下游输出】直接导入 input_macro_detector_bench 并覆盖 CLI --json、分级边界、异常降级与隐私守卫。
# 【线程模型与不变量】纯离线单元测试，零外部依赖与零文件写入；严格校验 allow_nan=False 与 hard=False 红线。
# 【安全修改指南】新增字段或调整阈值时同步补充正反契约用例，禁止弱化 PII 拦截与分级边界断言。

"""L191 客户端宏检测基准台与 FairPlay 匿名风险 JSON 契约单元测试。"""

from __future__ import annotations

import io
import json
import math
from pathlib import Path
import sys
import unittest
from contextlib import redirect_stdout

LAB_DIR = Path(__file__).resolve().parent
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))

import input_macro_detector_bench as bench  # noqa: E402


class FairPlayRiskJsonAdapterTests(unittest.TestCase):
    """验证 to_fairplay_risk_payload 与服务端 FairPlay 契约 100% 对齐。"""

    def test_policy_standard_grade_boundaries(self) -> None:
        cases = [
            (-5.0, "PASS"),
            (0.0, "PASS"),
            (29.99, "PASS"),
            (30.0, "OBSERVE"),
            (59.99, "OBSERVE"),
            (60.0, "CORRECT"),
            (84.99, "CORRECT"),
            (85.0, "QUARANTINE"),
            (99.99, "QUARANTINE"),
            (100.0, "AUTO_SUSPEND"),
            (150.0, "AUTO_SUSPEND"),
        ]
        for score, expected_grade in cases:
            with self.subTest(score=score):
                self.assertEqual(bench.recommend_fairplay_grade(score), expected_grade)

    def test_payload_schema_and_signal_invariants_for_macro_stream(self) -> None:
        timestamps_ns = [1_000_000_000 + idx * 80_000_000 for idx in range(32)]
        dwell_us = [30_000.0 + (idx % 2) * 100.0 for idx in range(32)]
        features = bench.extract_macro_features(
            timestamps_ns, dwell_us, dir_entropy_bits=0.2, step_entropy_bits=0.2
        )
        payload = bench.to_fairplay_risk_payload(features)

        self.assertEqual(bench.validate_fairplay_risk_payload(payload), [])
        serialized = json.dumps(payload, allow_nan=False)
        self.assertTrue(len(serialized) > 0)

        self.assertEqual(payload["schema_version"], "l191.fairplay.macro_risk.v1")
        self.assertIs(payload["privacy_guard"]["anonymous_only"], True)
        self.assertIs(payload["privacy_guard"]["contains_raw_keys_or_device_id"], False)

        tel = payload["telemetry_alignment"]
        self.assertAlmostEqual(tel["mean_interval_sec"], 0.08, places=6)
        self.assertAlmostEqual(tel["min_interval_sec"], 0.08, places=6)
        self.assertAlmostEqual(tel["max_interval_sec"], 0.08, places=6)
        self.assertEqual(tel["valid_samples"], 31)
        self.assertEqual(tel["monotonic_anomaly_count"], 0)
        self.assertIs(tel["insufficient_samples"], False)

        sig = payload["signal_projection"]
        self.assertEqual(sig["kind"], "SEQUENCE")
        self.assertIsInstance(sig["weight"], int)
        self.assertGreaterEqual(sig["weight"], 0)
        self.assertLessEqual(sig["weight"], 100)
        self.assertIs(sig["hard"], False)

        reg = payload["registry_projection"]
        self.assertIs(reg["review_only"], True)
        self.assertEqual(reg["recommended_grade"], bench.recommend_fairplay_grade(reg["score"]))
        self.assertGreaterEqual(reg["score"], 85.0)

    def test_high_rate_macro_projects_rate_signal_kind(self) -> None:
        timestamps_ns = [1_000_000_000 + idx * 20_000_000 for idx in range(32)]
        features = bench.extract_macro_features(
            timestamps_ns, [15_000.0] * 32, dir_entropy_bits=0.3, step_entropy_bits=0.3
        )
        payload = bench.to_fairplay_risk_payload(features)
        self.assertEqual(bench.validate_fairplay_risk_payload(payload), [])
        self.assertEqual(payload["signal_projection"]["kind"], "RATE")
        self.assertEqual(payload["suggested_signal_kind"], "RATE")
        self.assertIs(payload["signal_projection"]["hard"], False)

    def test_clock_rollback_and_negative_timestamps_safe_degradation(self) -> None:
        timestamps_ns = [
            1_000_000_000,
            -100_000_000,
            0,
            1_050_000_000,
            1_040_000_000,
            1_040_000_000,
            1_120_000_000,
            float("nan"),
            float("inf"),
        ]
        features = bench.extract_macro_features(timestamps_ns, [math.nan, -10.0, 40_000.0])
        payload = bench.to_fairplay_risk_payload(features)

        self.assertEqual(bench.validate_fairplay_risk_payload(payload), [])
        json.dumps(payload, allow_nan=False)
        self.assertGreater(payload["telemetry_alignment"]["monotonic_anomaly_count"], 0)
        self.assertIs(payload["telemetry_alignment"]["insufficient_samples"], True)
        self.assertEqual(payload["signal_projection"]["kind"], "CLOCK")
        self.assertEqual(payload["signal_projection"]["weight"], 0)
        self.assertEqual(payload["registry_projection"]["score"], 0.0)
        self.assertEqual(payload["registry_projection"]["recommended_grade"], "PASS")
        self.assertIs(payload["signal_projection"]["hard"], False)

    def test_insufficient_samples_without_clock_anomaly_degrades_to_ok(self) -> None:
        timestamps_ns = [1_000_000_000 + idx * 100_000_000 for idx in range(5)]
        features = bench.extract_macro_features(timestamps_ns)
        payload = bench.to_fairplay_risk_payload(features)

        self.assertEqual(bench.validate_fairplay_risk_payload(payload), [])
        self.assertIs(payload["telemetry_alignment"]["insufficient_samples"], True)
        self.assertEqual(payload["telemetry_alignment"]["monotonic_anomaly_count"], 0)
        self.assertEqual(payload["signal_projection"]["kind"], "OK")
        self.assertEqual(payload["signal_projection"]["weight"], 0)
        self.assertEqual(payload["registry_projection"]["recommended_grade"], "PASS")

    def test_nan_and_negative_inputs_are_sanitized_in_adapter(self) -> None:
        dirty = {
            "mean_interval_sec": math.nan,
            "min_interval_sec": -2.0,
            "max_interval_sec": math.inf,
            "valid_samples": 20,
            "monotonic_anomaly_count": -3,
            "min_ipi_std_us": math.nan,
            "min_dwell_std_us": -100.0,
            "periodic_stability_ratio": math.inf,
            "max_zero_jitter_run": -1,
            "dir_entropy_bits": math.nan,
            "step_entropy_bits": -math.inf,
            "risk_flags": -5,
        }
        payload = bench.to_fairplay_risk_payload(dirty, risk_score=math.nan, allowed_threshold=math.inf)
        self.assertEqual(bench.validate_fairplay_risk_payload(payload), [])
        json.dumps(payload, allow_nan=False)
        self.assertEqual(payload["registry_projection"]["score"], 0.0)
        self.assertIs(payload["signal_projection"]["hard"], False)

    def test_validator_rejects_pii_nan_negative_weight_and_hard_flag(self) -> None:
        base = bench.to_fairplay_risk_payload({"valid_samples": 20}, risk_score=45.0)
        self.assertEqual(bench.validate_fairplay_risk_payload(base), [])

        with_pii = dict(base)
        with_pii["account_key"] = "player_001"
        self.assertTrue(any("forbidden PII/device" in e for e in bench.validate_fairplay_risk_payload(with_pii)))

        with_hard = json.loads(json.dumps(base))
        with_hard["signal_projection"]["hard"] = True
        self.assertTrue(any("hard must be False" in e for e in bench.validate_fairplay_risk_payload(with_hard)))

        with_neg_weight = json.loads(json.dumps(base))
        with_neg_weight["signal_projection"]["weight"] = -1
        self.assertTrue(any("weight" in e for e in bench.validate_fairplay_risk_payload(with_neg_weight)))

        with_nan = json.loads(json.dumps(base))
        with_nan["signal_projection"]["observed"] = float("nan")
        self.assertTrue(any("json serialization failed" in e for e in bench.validate_fairplay_risk_payload(with_nan)))

    def test_cli_json_output_and_reproducibility(self) -> None:
        buf1 = io.StringIO()
        with redirect_stdout(buf1):
            rc1 = bench.main(["--seed", "20260191", "--samples-per-class", "200", "--json"])
        self.assertEqual(rc1, 0)
        parsed1 = json.loads(buf1.getvalue())

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = bench.main(["--seed", "20260191", "--samples-per-class", "200", "--json"])
        self.assertEqual(rc2, 0)
        self.assertEqual(buf1.getvalue(), buf2.getvalue())

        self.assertEqual(parsed1["seed"], 20260191)
        self.assertEqual(parsed1["samples_per_class"], 200)
        self.assertIn("fairplay_risk_payload", parsed1)
        self.assertIn("field_descriptions", parsed1)
        self.assertEqual(bench.validate_fairplay_risk_payload(parsed1["fairplay_risk_payload"]), [])

        by_class = parsed1["fairplay_risk_payload_by_class"]
        self.assertEqual(set(by_class.keys()), set(bench.BENCHMARK_CLASSES))
        for class_name, sample_payload in by_class.items():
            with self.subTest(class_name=class_name):
                self.assertEqual(bench.validate_fairplay_risk_payload(sample_payload), [])
                json.dumps(sample_payload, allow_nan=False)

        self.assertLess(
            parsed1["classes"]["human_normal"]["mean_risk_score"],
            parsed1["classes"]["fixed_timer_macro"]["mean_risk_score"],
        )
        self.assertEqual(
            by_class["clock_anomaly_stream"]["signal_projection"]["kind"],
            "CLOCK",
        )


if __name__ == "__main__":
    unittest.main()
