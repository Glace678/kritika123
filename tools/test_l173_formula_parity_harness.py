# 【模块职责】验证 L173 五份公式对表门禁的默认写锁模式、严格模式及三点最小补丁验收契约。
# 【上游入口与下游输出】通过 python3 -m unittest 运行；只读写临时目录，不修改仓库内任何公式文件。
# 【线程模型与不变量】无外部进程或数据库依赖；确保常规 1,800 组与三类 700 组边界的统计完全确定。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅在临时目录构造补丁回归用例，严禁在测试中改写仓库原始 Lua。

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import formula_parity_five as harness
import formula_parity_vectors as vectors


def _restore_historical_impact_faults(path):
    """Recreate the three former failures in a private copy, never in the checkout."""
    text = path.read_text(encoding="utf-8")
    base = "    local base = finite(player.attack)\n"
    reduction = (
        "    local minusRate = finite(target.damageMinusRate or 0)\n"
        "    if minusRate > 1e-10 then\n"
        "        value = finite(value * math.max(0, 1 - minusRate))\n"
        "    end\n"
    )
    minimum = "        amount = math.max(1, math.floor(value))"
    for current, old in ((base, base + "    assert(base > 0)\n"), (reduction, ""),
                         (minimum, "        amount = math.floor(value)")):
        assert text.count(current) == 1
        text = text.replace(current, old)
    path.write_text(text, encoding="utf-8")


class TestL173FormulaParityHarness(unittest.TestCase):
    def test_default_write_lock_checks_all_original_categories(self):
        report = harness.run_harness(strict_all=False)
        self.assertEqual(report["mode"], "l173_write_lock")
        self.assertTrue(report["passed"])
        self.assertLess(report["elapsed_ms"], 10000.0)

        by_file = {item["file"]: item for item in report["formulas"]}
        for name in ("GetPrice.lua", "Enhance.lua", "GetDisassembleFee.lua", "ZenithGrowth.lua"):
            self.assertEqual(by_file[name]["drift"], 0, name)
            self.assertEqual(by_file[name]["crash"], 0, name)

        zi = report["zenith_impact"]
        self.assertEqual(zi["total"], 2500)
        self.assertEqual(zi["matched"], 2500)
        self.assertEqual(zi["drift"], 0)
        self.assertEqual(zi["crash"], 0)

        cats = zi["categories"]
        self.assertEqual((cats["normal"]["total"], cats["normal"]["matched"]), (1800, 1800))
        self.assertEqual((cats["damage_minus_rate"]["total"], cats["damage_minus_rate"]["matched"]), (300, 300))
        self.assertEqual((cats["sub_one_damage"]["total"], cats["sub_one_damage"]["matched"]), (250, 250))
        self.assertEqual((cats["zero_attack_dual_pm"]["total"], cats["zero_attack_dual_pm"]["matched"]), (150, 150))
        self.assertEqual(len(zi["frozen_fix_contract"]), 3)

    def test_strict_all_passes_on_the_checked_in_mirror(self):
        with TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "strict.json"
            exit_code = harness.main(["--strict-all", "--output", str(out_path)])
            self.assertEqual(exit_code, 0)
            saved = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["mode"], "strict_all")
            self.assertTrue(saved["passed"])

    def test_strict_all_rejects_all_three_historical_faults(self):
        with TemporaryDirectory() as tmp:
            copy_dir = Path(tmp) / "Formula"
            shutil.copytree(harness.DEFAULT_FORMULA_DIR, copy_dir)
            _restore_historical_impact_faults(copy_dir / "ZenithImpact.lua")
            report = harness.run_harness(copy_dir, strict_all=True)
            self.assertFalse(report["passed"])
            zi = report["zenith_impact"]
            self.assertEqual((zi["total"], zi["matched"], zi["drift"], zi["crash"]), (2500, 1800, 550, 150))

    def test_write_locked_formula_regression_fails_default_mode(self):
        with TemporaryDirectory() as tmp:
            copy_dir = Path(tmp) / "Formula"
            shutil.copytree(harness.DEFAULT_FORMULA_DIR, copy_dir)
            price_file = copy_dir / "GetPrice.lua"
            broken = price_file.read_text(encoding="utf-8").replace("return level*", "return 1+level*", 1)
            price_file.write_text(broken, encoding="utf-8")
            report = harness.run_harness(copy_dir, strict_all=False)
            self.assertFalse(report["passed"])
            by_file = {item["file"]: item for item in report["formulas"]}
            self.assertGreater(by_file["GetPrice.lua"]["drift"], 0)


    @unittest.skipUnless(vectors.detect_lua_runtime()[1], "requires a real Lua 5.1 CLI")
    def test_native_stream_preserves_each_formula_input(self):
        _, runtime = vectors.detect_lua_runtime()
        for check, expected in ((vectors.audit_growth, 160), (vectors.audit_impact, 466)):
            result = check(harness.DEFAULT_FORMULA_DIR, runtime)
            self.assertEqual((result["vectors"], result["passed"], result["errors"]),
                             (expected, expected, 0))

    def test_fractional_salvage_level_respects_item_specific_fees(self):
        _, tables, _ = vectors.load_price_table(harness.DEFAULT_FORMULA_DIR, None)
        fee = lambda item, level: vectors.ref_disassemble(item, level, "HEAVEN", tables)
        self.assertGreater(fee("regular-equipment", 65), 1)
        self.assertEqual(fee("regular-equipment", 65.5), 1)
        self.assertEqual(fee("TreasureBox", 65.5), 1)
        self.assertEqual(fee("CraftGamble", 65.5), 1)
        self.assertEqual(fee("Treasure_Rg07", 65.5), 6000)
        self.assertEqual(fee("GoldGamble", 65.5), 10)

    def test_offline_vectors_execute_changed_formula_bodies(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            growth = root / "ZenithGrowth.lua"
            # This still returns numbers for every input, including levels the contract rejects.
            growth.write_text("local function baseline(level) return 17, 42 end\nreturn baseline\n",
                              encoding="utf-8")
            checked = vectors.audit_growth(root, None)
            self.assertEqual((checked["vectors"], checked["mismatches"]), (160, 160))

            impact = root / "ZenithImpact.lua"
            original = (harness.DEFAULT_FORMULA_DIR / impact.name).read_text(encoding="utf-8")
            self.assertEqual(original.count("value + 0.14"), 1)
            impact.write_text(original.replace("value + 0.14", "value + 0.13"), encoding="utf-8")
            checked = vectors.audit_impact(root, None)
            self.assertEqual(checked["vectors"], 466)
            self.assertGreater(checked["mismatches"], 100)
            self.assertEqual(checked["errors"], 0)


if __name__ == "__main__":
    unittest.main()
