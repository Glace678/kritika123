#!/usr/bin/env python3
# 【模块职责】单元测试：验证 ZenithImpact 四象限发布门禁的实测阻断、舍入翻转故障注入与对齐放行契约。
# 【上游入口与下游输出】通过 python3 -m unittest tools/release_gates/test_l197_formula_parity_gate.py 运行。
# 【线程模型与不变量】所有故障注入与对齐回归均在临时目录副本上执行，严禁修改仓库内任何 Lua 或 Java 公式文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】保持四象限 320 组与成长 151 组计数断言及舍入翻转阻断断言不被弱化。
"""Unit tests for tools/release_gates/formula_parity_gate.py."""

from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest

GATE_DIR = Path(__file__).resolve().parent
if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

import formula_parity_gate as gate  # noqa: E402

SERVER_REPO = gate.resolve_server_repo(None)


def _copy_formulas(tmp_dir: Path) -> Path:
    dst = tmp_dir / "Formula"
    dst.mkdir(parents=True)
    for name in ("ZenithGrowth.lua", "ZenithImpact.lua"):
        shutil.copy2(gate.DEFAULT_FORMULA_DIR / name, dst / name)
    return dst


def _apply_bankers_rounding_fault(impact_lua: Path) -> None:
    source = impact_lua.read_text(encoding="utf-8")
    target = "        amount = math.floor(value)\n"
    replacement = (
        "        amount = (function(v)\n"
        "            local f = math.floor(v)\n"
        "            local r = v - f\n"
        "            if r > 0.5 or (r == 0.5 and f % 2 == 1) then return f + 1 end\n"
        "            return f\n"
        "        end)(value)\n"
    )
    assert target in source
    impact_lua.write_text(source.replace(target, replacement, 1), encoding="utf-8")


def _apply_full_server_alignment(impact_lua: Path) -> None:
    source = impact_lua.read_text(encoding="utf-8")
    old_power = (
        "    local result = finite(base * (1 + finite(player.gain)) + tier + finite(player.fixed))\n"
        "    assert(result > 0)\n"
    )
    new_power = (
        "    local result = finite(base * (1 + finite(player.gain)) + tier + finite(player.fixed))\n"
        "    if result <= 0 then\n"
        "        local clamped = math.max(-0.99, finite(player.gain))\n"
        "        result = finite(base * (1 + clamped) + tier + finite(player.fixed))\n"
        "    end\n"
        "    assert(result > 0)\n"
    )
    old_val = "    local value = finite(power * skill * defense * factor * element * tactical)\n"
    new_val = (
        old_val
        + "    local minusRate = finite(target.damageMinusRate or 0)\n"
        + "    if minusRate > 1e-10 then value = finite(value * math.max(0, 1 - minusRate)) end\n"
    )
    old_amt = "        amount = math.floor(value)\n"
    new_amt = "        amount = math.max(1, math.floor(value))\n"
    assert old_power in source and old_val in source and old_amt in source
    updated = source.replace(old_power, new_power, 1).replace(old_val, new_val, 1).replace(old_amt, new_amt, 1)
    impact_lua.write_text(updated, encoding="utf-8")


class TestL197FormulaParityGate(unittest.TestCase):
    def test_live_four_quadrant_parity_and_drift_blocking(self):
        report = gate.run_gate(server_repo=SERVER_REPO)
        self.assertEqual(report["lua_runtime"], "liblua5.4")
        if SERVER_REPO is not None and shutil.which("javac"):
            self.assertEqual(report["reference_backend"], "java_real")
        self.assertFalse(report["passed"])
        self.assertEqual(report["status"], "BLOCKED")

        growth = report["zenith_growth"]
        self.assertEqual((growth["total"], growth["passed"], growth["failed"]), (151, 151, 0))
        self.assertEqual(growth["status"], "PASS")

        impact = report["zenith_impact"]
        self.assertEqual((impact["total"], impact["passed"], impact["failed"]), (320, 200, 120))
        self.assertEqual(impact["lua_runtime_errors"], 20)
        quads = impact["quadrants"]
        self.assertEqual((quads["normal"]["total"], quads["normal"]["passed"], quads["normal"]["failed"]), (200, 200, 0))
        self.assertLess(quads["normal"]["max_float_error"], 1e-9)
        self.assertEqual((quads["damage_minus_rate"]["total"], quads["damage_minus_rate"]["failed"]), (50, 50))
        self.assertEqual((quads["sub_one_floor"]["total"], quads["sub_one_floor"]["failed"]), (50, 50))
        self.assertEqual((quads["neg_gain_debuff"]["total"], quads["neg_gain_debuff"]["failed"]), (20, 20))
        self.assertEqual(quads["neg_gain_debuff"]["lua_runtime_errors"], 20)

        neg_sample = quads["neg_gain_debuff"]["representative_failures"][0]
        self.assertEqual(neg_sample["file"], "ZenithImpact.lua")
        self.assertEqual(neg_sample["failure_type"], "lua_runtime_error")
        self.assertIsNone(neg_sample["lua_amount"])
        self.assertIn("ZenithImpact.lua:20", neg_sample["lua_error"])
        self.assertGreaterEqual(neg_sample["java_amount"], 1)

        sub_sample = quads["sub_one_floor"]["representative_failures"][0]
        self.assertEqual((sub_sample["lua_amount"], sub_sample["java_amount"]), (0, 1))

    def test_offline_reference_matches_four_quadrant_counts(self):
        report = gate.run_gate(server_repo=SERVER_REPO, offline_reference=True)
        self.assertEqual(report["reference_backend"], "python_reference")
        self.assertFalse(report["passed"])
        self.assertEqual(report["zenith_growth"]["failed"], 0)
        quads = report["zenith_impact"]["quadrants"]
        self.assertEqual(quads["normal"]["failed"], 0)
        self.assertEqual(quads["damage_minus_rate"]["failed"], 50)
        self.assertEqual(quads["sub_one_floor"]["failed"], 50)
        self.assertEqual(quads["neg_gain_debuff"]["lua_runtime_errors"], 20)

    def test_fault_injection_rounding_direction_flip_blocked(self):
        with TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            copy_dir = _copy_formulas(tmp_path)
            _apply_bankers_rounding_fault(copy_dir / "ZenithImpact.lua")
            out_file = tmp_path / "rounding_flip.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                exit_code = gate.main(["--formula-dir", str(copy_dir), "--offline-reference", "--output", str(out_file)])
            self.assertEqual(exit_code, 1)
            report = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertFalse(report["passed"])
            normal = report["zenith_impact"]["quadrants"]["normal"]
            self.assertGreater(normal["failed"], 0)
            sample = normal["representative_failures"][0]
            self.assertEqual(sample["file"], "ZenithImpact.lua")
            self.assertEqual(sample["failure_type"], "damage_mismatch")
            self.assertIn("attack", sample["input"])
            self.assertIn("skill", sample["input"])
            self.assertNotEqual(sample["lua_amount"], sample["java_amount"])

    def test_fault_injection_one_point_damage_drift_blocked(self):
        with TemporaryDirectory() as tmp:
            copy_dir = _copy_formulas(Path(tmp))
            impact_lua = copy_dir / "ZenithImpact.lua"
            source = impact_lua.read_text(encoding="utf-8")
            impact_lua.write_text(source.replace("amount = math.floor(value)", "amount = math.floor(value) + 1", 1), encoding="utf-8")
            report = gate.run_gate(server_repo=SERVER_REPO, formula_dir=copy_dir, offline_reference=True)
            self.assertFalse(report["passed"])
            normal = report["zenith_impact"]["quadrants"]["normal"]
            self.assertEqual(normal["failed"], 200)
            sample = normal["representative_failures"][0]
            self.assertEqual(sample["file"], "ZenithImpact.lua")
            self.assertEqual(sample["diff"], 1)
            self.assertIn("level", sample["input"])

    def test_aligned_temp_copy_passes_all_vectors(self):
        with TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            copy_dir = _copy_formulas(tmp_path)
            _apply_full_server_alignment(copy_dir / "ZenithImpact.lua")
            out_file = tmp_path / "aligned.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                argv = ["--formula-dir", str(copy_dir), "--output", str(out_file)]
                if SERVER_REPO is not None:
                    argv.extend(["--server-repo", str(SERVER_REPO)])
                exit_code = gate.main(argv)
            self.assertEqual(exit_code, 0)
            report = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertTrue(report["passed"])
            self.assertEqual(report["zenith_growth"]["failed"], 0)
            self.assertEqual(report["zenith_impact"]["failed"], 0)
            self.assertEqual(report["zenith_impact"]["lua_runtime_errors"], 0)
            self.assertLess(report["zenith_impact"]["max_float_error"], 1e-9)

    def test_growth_fault_injection_blocked(self):
        with TemporaryDirectory() as tmp:
            copy_dir = _copy_formulas(Path(tmp))
            growth_lua = copy_dir / "ZenithGrowth.lua"
            source = growth_lua.read_text(encoding="utf-8")
            growth_lua.write_text(source.replace("return attack, hp", "return attack + 1, hp", 1), encoding="utf-8")
            report = gate.run_gate(server_repo=SERVER_REPO, formula_dir=copy_dir, offline_reference=True)
            self.assertFalse(report["passed"])
            self.assertEqual(report["zenith_growth"]["failed"], 151)
            self.assertEqual(report["zenith_growth"]["representative_failures"][0]["file"], "ZenithGrowth.lua")


if __name__ == "__main__":
    unittest.main()
