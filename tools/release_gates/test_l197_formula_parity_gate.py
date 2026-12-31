#!/usr/bin/env python3
# 【模块职责】验证 L197 强化公式发布门禁的实库基线、费用正整数不变量与故障注入阻断能力。
# 【上游入口与下游输出】通过 python3 -m unittest 运行；仅在临时目录构造故障副本，不修改仓库内任何公式文件。
# 【线程模型与不变量】类级复用一次真实 JDK 21 服务端探针快照，保证每个故障注入用例快速、确定且无副作用。
# 【安全修改指南（供人类与轻量 AI 阅读）】严禁放宽 +0..+14 零偏差、费用正整数或 +15..+19 红灯阻断断言。
"""Unit and fault-injection tests for tools/release_gates/formula_parity_gate.py."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

GATE_DIR = Path(__file__).resolve().parent
if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

import formula_parity_gate as gate  # noqa: E402

REQUIRED_DRIFT_FIELDS = (
    "formula_name",
    "input",
    "lua_bps",
    "solo_economy_bps",
    "enhance_service_bps",
    "drift_category",
)


def _write_mutated_enhance_lua(tmp_dir: str, old: str, new: str) -> Path:
    source = gate.DEFAULT_ENHANCE_LUA.read_text(encoding="utf-8")
    if old not in source:
        raise AssertionError(f"Mutation anchor not found in Enhance.lua: {old!r}")
    mutated = source.replace(old, new, 1)
    target = Path(tmp_dir) / "Enhance.lua"
    target.write_text(mutated, encoding="utf-8")
    return target


class TestL197FormulaParityGate(unittest.TestCase):
    snapshot: dict = {}

    @classmethod
    def setUpClass(cls) -> None:
        cls.snapshot = gate.load_server_snapshot(gate.DEFAULT_SERVER_REPO)

    def test_baseline_locks_low_tier_and_blocks_high_tier_tri_way_drift(self) -> None:
        report = gate.run_gate(
            server_repo=gate.DEFAULT_SERVER_REPO,
            enhance_lua=gate.DEFAULT_ENHANCE_LUA,
            server_snapshot=self.snapshot,
        )
        self.assertFalse(report["passed"])
        self.assertEqual(report["status"], "FAIL")

        fees = report["fees"]
        self.assertEqual((fees["status"], fees["matched"], fees["total"], fees["drift_count"]), ("PASS", 130, 130, 0))
        self.assertEqual(fees["edge_invariant_failures"], 0)

        low = report["low_tier"]
        self.assertEqual((low["status"], low["matched"], low["total"], low["drift_count"]), ("PASS", 150, 150, 0))
        self.assertLess(low["max_float_error"], 1e-9)

        high = report["high_tier"]
        self.assertEqual(high["status"], "FAIL")
        self.assertEqual(high["total"], 50)
        pw = high["pairwise_drift_counts"]
        self.assertEqual(pw["lua_vs_solo_economy"], 36)
        self.assertEqual(pw["lua_vs_enhance_service"], 42)
        self.assertEqual(pw["solo_economy_vs_enhance_service"], 42)

        sample_15_0 = next(
            d for d in high["drifts"] if d["input"] == {"level": 15, "misses": 0}
        )
        self.assertEqual(sample_15_0["lua_bps"], 3700)
        self.assertEqual(sample_15_0["solo_economy_bps"], 51)
        self.assertEqual(sample_15_0["enhance_service_bps"], 11)
        self.assertEqual(sample_15_0["drift_category"], "high_tier_tri_way_drift")

        for item in report["drifts"]:
            for field in REQUIRED_DRIFT_FIELDS:
                self.assertIn(field, item)

    def test_fault_injection_one_gold_fee_drift_blocks_and_reports_source(self) -> None:
        with TemporaryDirectory() as tmp:
            mutated = _write_mutated_enhance_lua(
                tmp,
                "return 10 + 2 * lv + 5 * e * e",
                "return 11 + 2 * lv + 5 * e * e",
            )
            report = gate.run_gate(
                server_repo=gate.DEFAULT_SERVER_REPO,
                enhance_lua=mutated,
                server_snapshot=self.snapshot,
            )
            self.assertFalse(report["passed"])
            self.assertEqual(report["fees"]["status"], "FAIL")
            self.assertEqual(report["fees"]["matched"], 0)
            self.assertGreaterEqual(report["fees"]["drift_count"], 130)
            first = report["fees"]["drifts"][0]
            self.assertEqual(first["drift_category"], "enhance_fee_drift")
            self.assertIn("Enhance.lua", first["formula_name"])
            self.assertEqual(first["input"]["item_level"], 1)
            self.assertEqual(first["input"]["enhance_level"], 0)
            rendered = gate.format_report_text(report)
            self.assertIn("Enhance.lua:GetEnhanceFee", rendered)
            self.assertIn("'item_level': 1", rendered)

    def test_fault_injection_zero_negative_and_overflow_fees_fail_invariant(self) -> None:
        cases = (
            ("return 10 + 2 * lv + 5 * e * e", "return 0"),
            ("return 10 + 2 * lv + 5 * e * e", "return -5"),
            ("return 10 + 2 * lv + 5 * e * e", "return 2147483648"),
        )
        for old, new in cases:
            with self.subTest(mutated_expr=new), TemporaryDirectory() as tmp:
                mutated = _write_mutated_enhance_lua(tmp, old, new)
                report = gate.run_gate(
                    server_repo=gate.DEFAULT_SERVER_REPO,
                    enhance_lua=mutated,
                    server_snapshot=self.snapshot,
                )
                self.assertFalse(report["passed"])
                self.assertEqual(report["fees"]["status"], "FAIL")
                categories = {d["drift_category"] for d in report["fees"]["drifts"]}
                self.assertIn("enhance_fee_invariant_violation", categories)

    def test_fault_injection_plus10_rounding_flip_blocks_with_exact_input(self) -> None:
        with TemporaryDirectory() as tmp:
            mutated = _write_mutated_enhance_lua(
                tmp,
                "return math.floor(10000 * chance + 0.5)",
                "return math.floor(10000 * chance)",
            )
            report = gate.run_gate(
                server_repo=gate.DEFAULT_SERVER_REPO,
                enhance_lua=mutated,
                server_snapshot=self.snapshot,
            )
            self.assertFalse(report["passed"])
            self.assertEqual(report["low_tier"]["status"], "FAIL")
            plus10_hits = [
                d for d in report["low_tier"]["drifts"]
                if d["input"] == {"level": 10, "misses": 1}
            ]
            self.assertEqual(len(plus10_hits), 1)
            hit = plus10_hits[0]
            self.assertEqual(hit["drift_category"], "low_tier_prd_bps_drift")
            self.assertIn("Enhance.lua", hit["formula_name"])
            self.assertEqual(hit["lua_bps"], 2158)
            self.assertEqual(hit["enhance_service_bps"], 2159)
            rendered = gate.format_report_text(report)
            self.assertIn("Enhance.lua:SoloEnhanceChanceBasisPoints", rendered)
            self.assertIn("{'level': 10, 'misses': 1}", rendered)

    def test_fault_injection_low_tier_one_bps_drift_blocks(self) -> None:
        with TemporaryDirectory() as tmp:
            mutated = _write_mutated_enhance_lua(
                tmp,
                "return math.floor(10000 * chance + 0.5)",
                "if level == 5 and misses == 0 then return math.floor(10000 * chance + 0.5) - 1 end\n"
                "            return math.floor(10000 * chance + 0.5)",
            )
            report = gate.run_gate(
                server_repo=gate.DEFAULT_SERVER_REPO,
                enhance_lua=mutated,
                server_snapshot=self.snapshot,
            )
            self.assertFalse(report["passed"])
            self.assertEqual(report["low_tier"]["status"], "FAIL")
            self.assertEqual(report["low_tier"]["drift_count"], 1)
            drift = report["low_tier"]["drifts"][0]
            self.assertEqual(drift["input"], {"level": 5, "misses": 0})
            self.assertEqual(drift["enhance_service_bps"] - drift["lua_bps"], 1)

    def test_cli_returns_nonzero_and_writes_json_report(self) -> None:
        with TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "l197_report.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                exit_code = gate.main([
                    "--server-repo", str(gate.DEFAULT_SERVER_REPO),
                    "--output", str(out_path),
                ])
            self.assertEqual(exit_code, 1)
            output_text = buf.getvalue()
            self.assertIn("+0..+14 PRD : PASS", output_text)
            self.assertIn("+15..+19    : FAIL", output_text)
            self.assertIn("Enhance.lua:SoloEnhanceChanceBasisPoints", output_text)
            saved = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["high_tier"]["pairwise_drift_counts"]["lua_vs_solo_economy"], 36)
            self.assertEqual(saved["high_tier"]["pairwise_drift_counts"]["lua_vs_enhance_service"], 42)
            self.assertEqual(saved["high_tier"]["pairwise_drift_counts"]["solo_economy_vs_enhance_service"], 42)


if __name__ == "__main__":
    unittest.main()
