#!/usr/bin/env python3
# 【模块职责】公式发布门禁专属单元测试，验证跨边界参数网格、离线黄金快照、三类经济不变量与三类故障注入拦截。
# 【上游入口与下游输出】通过 python3 -m unittest 直接执行；不依赖 __init__.py，不修改任何存量业务文件。
# 【线程模型与不变量】单进程只读加载 formula_parity_gate.py 与五份 Lua 公式，临时目录用例在退出时自动清理。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅针对发布门禁契约做断言，严禁放宽 0 金币误差或 <1e-9 浮点阈值。
"""Unit tests for tools/release_gates/formula_parity_gate.py."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GATE_PATH = Path(__file__).resolve().parent / "formula_parity_gate.py"


def _load_gate_module():
    spec = importlib.util.spec_from_file_location("l197_formula_parity_gate", GATE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load module spec from {GATE_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gate = _load_gate_module()


class TestFormulaParityGate(unittest.TestCase):
    def test_grid_coverage_and_five_lua_families(self) -> None:
        req = gate.load_required_values(None)
        grids = gate.build_grids(req)
        total = (
            len(grids["price"])
            + len(grids["enhance_fee"])
            + len(grids["enhance_chance"])
            + len(grids["enhance_prd"])
            + 1
            + len(grids["disassemble"])
            + len(grids["growth"])
            + len(grids["impact"])
        )
        self.assertGreaterEqual(total, 1000)
        self.assertGreaterEqual(total, 2258)
        price_levels = {item[0] for item in grids["price"]}
        self.assertTrue({0, 1, 65, 70, 150, gate.INT32_MAX, 0.5}.issubset(price_levels))
        impact_kinds = {item["kind"] for item in grids["impact"]}
        self.assertEqual(
            impact_kinds,
            {"normal", "damage_minus_rate", "low_damage_floor", "zero_base_dual_attack"},
        )

    def test_offline_oracle_golden_snapshot_and_cli_json(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(GATE_PATH), "--offline", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["mode"], "offline_oracle")
        self.assertTrue(report["passed"])
        self.assertTrue(report["golden_snapshot_matched"])
        self.assertEqual(report["drift_count"], 0)
        self.assertGreaterEqual(report["total_vectors"], 1000)
        expected_scripts = {
            "GetPrice.lua",
            "Enhance.lua",
            "GetDisassembleFee.lua",
            "ZenithGrowth.lua",
            "ZenithImpact.lua",
        }
        self.assertEqual(set(report["formula_counts"].keys()), expected_scripts)

    def test_offline_golden_snapshot_mismatch_blocks(self) -> None:
        original_sha = gate.GOLDEN_SNAPSHOT_SHA256
        try:
            gate.GOLDEN_SNAPSHOT_SHA256 = "0" * 64
            report = gate.execute_gate(offline=True)
        finally:
            gate.GOLDEN_SNAPSHOT_SHA256 = original_sha
        self.assertFalse(report["passed"])
        self.assertFalse(report["golden_snapshot_matched"])
        categories = {d["category"] for d in report["drifts"]}
        self.assertIn("golden_snapshot_mismatch", categories)

    def test_economic_invariants_block_all_three_violation_classes(self) -> None:
        bad_offers = [
            {"item_id": "Eq_Arbitrage", "level": 70, "grade": "LEGENDARY", "category": "WEAPON", "buy_price": 700},
            {"item_id": "Lt_Arbitrage", "level": 70, "grade": "LEGENDARY", "category": "WEAPON", "buy_price": 500},
        ]
        bad_disassemble = [
            ("regular-equipment", 64, "LEGENDARY", 99),
            ("regular-equipment", 70, "RARE", 50),
            ("regular-equipment", 70, "LEGENDARY", 0),
        ]
        bad_enhance = [
            (70, 10, 0),
            (70, 10, -5),
            (70, 20, gate.INT32_MAX + 1),
        ]
        violations = gate.check_economic_invariants(bad_offers, bad_disassemble, bad_enhance)
        categories = [v["category"] for v in violations]
        self.assertEqual(categories.count("arbitrage_buy_le_sell"), 2)
        self.assertEqual(categories.count("lv65_rare_step_violation"), 2)
        self.assertEqual(categories.count("fee_below_one"), 1)
        self.assertEqual(categories.count("enhance_fee_out_of_bounds"), 3)

    def test_fault_injection_self_test_blocks_all_three_classes(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(GATE_PATH), "--self-test-fault-injection", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["mode"], "fault_injection_self_test")
        self.assertTrue(report["all_blocked"])
        by_name = {c["name"]: c for c in report["cases"]}
        self.assertEqual(
            set(by_name.keys()),
            {"one_gold_fee_drift", "rounding_direction_flip", "arbitrage_buy_le_sell"},
        )
        for name, case in by_name.items():
            self.assertTrue(case["blocked"], msg=f"{name} was not blocked")
            detail = case["detail"]
            self.assertTrue(detail["formula"])
            self.assertTrue(detail["inputs"])
            self.assertNotEqual(detail["expected"], detail["actual"])

    def test_cli_returns_nonzero_when_formula_missing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l197-missing-formula-") as tmp:
            formula_dir = Path(tmp)
            for name in ("GetPrice.lua", "Enhance.lua", "ZenithGrowth.lua", "ZenithImpact.lua"):
                shutil.copy2(gate.DEFAULT_FORMULA_DIR / name, formula_dir / name)
            proc = subprocess.run(
                [sys.executable, str(GATE_PATH), "--offline", "--formula-dir", str(formula_dir)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("GetDisassembleFee.lua", proc.stdout)

    def test_live_lua54_normal_domain_matches_oracle_when_present(self) -> None:
        lib = gate.detect_liblua54()
        if lib is None:
            self.skipTest("liblua5.4 not installed in this environment")
        price_src, price_tables = gate.default_price_tables()
        lua = gate.Lua54Runtime(lib)
        try:
            lua.exec_chunk(price_src, "PriceTable.lua")
            for name in ("GetPrice.lua", "Enhance.lua", "GetDisassembleFee.lua"):
                lua.exec_chunk(gate._read_lua_text(gate.DEFAULT_FORMULA_DIR / name), name)
            lua.exec_chunk(gate._read_lua_text(gate.DEFAULT_FORMULA_DIR / "ZenithGrowth.lua"), "ZenithGrowth.lua", "__g")

            self.assertEqual(int(lua.call("GetSellPrice", [70, "LEGENDARY", "WEAPON"])), gate.oracle_sell_price(70, "LEGENDARY", "WEAPON"))
            self.assertEqual(int(lua.call("__l197_enhance_fee", ["GetEnhanceFee", 70, 12])), gate.oracle_enhance_fee(70, 12))
            self.assertEqual(int(lua.call("GetDisassembleFee", ["regular-equipment", 70, "LEGENDARY"])), gate.oracle_disassemble_fee("regular-equipment", 70, "LEGENDARY", price_tables))
            self.assertEqual(int(lua.call("GetDisassembleFee", ["regular-equipment", 64, "LEGENDARY"])), 1)
            self.assertEqual(int(lua.call("GetDisassembleFee", ["regular-equipment", 70, "RARE"])), 1)
            atk, hp = lua.call("__g", [70], nres=2)
            self.assertEqual((int(atk), int(hp)), gate.oracle_growth(70))
        finally:
            lua.close()


if __name__ == "__main__":
    unittest.main()
