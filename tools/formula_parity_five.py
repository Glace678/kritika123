# 【模块职责】在 L173 写锁内执行五份核心 Lua 公式跨端对表门禁，并量化锁定 ZenithImpact 漂移。
# 【上游入口与下游输出】命令行直接运行；读取 Resource/Common/Script/Formula/*.lua 并输出 JSON 报告。
# 【线程模型与不变量】单进程确定性纯计算，不修改任何公式或数据库；默认放行锁外已知漂移，--strict-all 严格拦截。
# 【安全修改指南（供人类与轻量 AI 阅读）】严禁擅自调整原版六乘区系数；修改后运行单测并验证默认与严格双模式。

from __future__ import annotations

from formula_parity_reference import (
    CATEGORIES,
    GRADES,
    GROWTH_BANDS,
    PRD_CAPS,
    PRD_TARGETS,
)
from formula_parity_reference import clamp as _clamp
from formula_parity_impact import _build_impact_vector, _impact_matches, _ref_zenith_impact
import argparse
import itertools
import json
import math
from pathlib import Path
import random
import sys
import time

from l173_lua_runtime import LuaAssertionError, LuaRuntime, LuaRuntimeError

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FORMULA_DIR = REPO_ROOT / "Resource/Common/Script/Formula"
FROZEN_FIX_CONTRACT = (
    {
        "id": "zero_attack_dual_pm",
        "lua_lines": "L10-L22",
        "java_source": "PlayerStatusCalculator.java:L84-L98",
        "change": "Remove early assert(base > 0) at line 12; keep assert(result > 0) at line 20.",
    },
    {
        "id": "damage_minus_rate",
        "lua_lines": "L99-L105",
        "java_source": "ZenithImpact.java:L129-L132",
        "change": (
            "Before line 100, read target.damageMinusRate (or 0); "
            "if > 1e-10 multiply by math.max(0, 1 - minusRate)."
        ),
    },
    {
        "id": "sub_one_damage",
        "lua_lines": "L110",
        "java_source": "ZenithImpact.java:L142",
        "change": "Replace amount = math.floor(value) with amount = math.max(1, math.floor(value)).",
    },
)


class _Tracker:
    def __init__(self, sample_limit=3):
        self.total = 0
        self.matched = 0
        self.drift = 0
        self.crash = 0
        self.samples = []
        self.limit = sample_limit

    def record(self, ok, sample=None, crashed=False):
        self.total += 1
        if crashed:
            self.crash += 1
        elif ok:
            self.matched += 1
            return
        else:
            self.drift += 1
        if sample is not None and len(self.samples) < self.limit:
            self.samples.append(sample)

    def to_formula_report(self, name, write_locked):
        status = "pass" if (self.drift == 0 and self.crash == 0) else "drift_detected"
        return {
            "file": name, "write_locked": write_locked, "total": self.total,
            "matched": self.matched, "drift": self.drift, "crash": self.crash,
            "status": status, "samples": self.samples,
        }


def _ref_sell_price(level, grade, category):
    grade_map = {
        "MIDDLE": 2, "HIGH": 3, "RARE": 4, "RARE1": 4, "RARE2": 4,
        "RARE3": 4, "LEGENDARY": 5, "MYTH": 6, "HEAVEN": 7,
    }
    cat_key = (category or "").upper()
    cat_w = 1 if cat_key in ("COMMON", "CONSUME", "MATERIAL") else 0
    if cat_key in ("EQUIPMENT", "WEAPON", "ARMOR", "ACCESSORY"):
        cat_w = 2
    lv = _clamp(math.floor(level), 1, 150)
    return lv * grade_map.get((grade or "").upper(), 1) * cat_w


def _check_get_price(formula_dir):
    rt = LuaRuntime()
    rt.load_file(formula_dir / "GetPrice.lua")
    fn = rt.globals["GetSellPrice"]
    tr = _Tracker()
    levels = (-20, 0, 1, 15, 35, 55, 65, 70, 100, 150, 151, 200)
    grades = (*GRADES, "rare", None, "UNKNOWN")
    cats = (*CATEGORIES, "equipment", None)
    for lv, grade, cat in itertools.product(levels, grades, cats):
        want = _ref_sell_price(lv, grade, cat)
        try:
            got = rt.call(fn, lv, grade, cat)
            tr.record(got == want, {"args": [lv, grade, cat], "lua": got, "java": want})
        except LuaRuntimeError as exc:
            tr.record(False, {"args": [lv, grade, cat], "error": str(exc)}, crashed=True)
    return tr.to_formula_report("GetPrice.lua", True)


def _solve_prd_slope(target, cap):
    if target == 1.0:
        return 1.0
    lo, hi = 0.0, 1.0
    goal = 1.0 / target
    for _ in range(64):
        mid = (lo + hi) / 2.0
        mean = 1.0
        for step in range(cap - 1, 0, -1):
            mean = 1.0 + max(0.0, 1.0 - step * mid) * mean
        if mean > goal:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def _check_enhance_fees(rt, tr):
    fee_fn = rt.globals["GetEnhanceFee"]
    light_fn = rt.globals["GetLightEnhanceFee"]
    cat_fn = rt.globals["GetIncreaseLightEnhanceSuccessRate"]
    for lv, enh in itertools.product((-5, 0, 1, 30, 70, 150, 180), (-1, 0, 5, 10, 15, 20, 22)):
        # Lua uses item:GetLevel()/GetEnhanceLevel(); scalar table members are intentionally ignored.
        item = {"GetLevel": lambda _self: lv, "GetEnhanceLevel": lambda _self: enh}
        want = 10 + 2 * _clamp(lv, 1, 150) + 5 * (_clamp(enh, 0, 20) ** 2)
        try:
            got_a = rt.call(fee_fn, item)
            ok = got_a == want and rt.call(light_fn, item) == want and rt.call(cat_fn, item, 0) == 0
            tr.record(ok, {"kind": "fee", "args": [lv, enh], "lua": got_a, "java": want})
        except LuaRuntimeError as exc:
            tr.record(False, {"kind": "fee", "args": [lv, enh], "error": str(exc)}, crashed=True)


def _check_enhance_prd(rt, tr):
    chance_fn = rt.globals["SoloZenithEnhanceChance"]
    charge_fn = rt.globals["SoloZenithEnhanceCharge"]
    bps_fn = rt.globals["SoloEnhanceChanceBasisPoints"]
    slopes = [_solve_prd_slope(PRD_TARGETS[lv], PRD_CAPS[lv]) for lv in range(15)]
    for lv, misses in itertools.product(range(15), range(19)):
        cap = PRD_CAPS[lv]
        want_p = 1.0 if misses >= cap - 1 else min(1.0, (misses + 1) * slopes[lv])
        want_c = 1.0 if cap == 1 else min(1.0, misses / (cap - 1))
        want_bps = math.floor(10000 * want_p + 0.5)
        want_old = _clamp(10000 - 420 * _clamp(lv, 0, 20) + 1000 * _clamp(misses, 0, 10), 1800, 10000)
        try:
            got_p = rt.call(chance_fn, lv, misses)
            got_c = rt.call(charge_fn, lv, misses)
            ok = (
                abs(got_p - want_p) <= 1e-12
                and abs(got_c - want_c) <= 1e-12
                and rt.call(bps_fn, lv, misses, True) == want_bps
                and rt.call(bps_fn, lv, misses) == want_old
            )
            tr.record(ok, {"kind": "prd", "args": [lv, misses], "lua": got_p, "java": want_p})
        except LuaRuntimeError as exc:
            tr.record(False, {"kind": "prd", "args": [lv, misses], "error": str(exc)}, crashed=True)


def _check_enhance(formula_dir):
    rt = LuaRuntime()
    rt.load_file(formula_dir / "Enhance.lua")
    tr = _Tracker()
    _check_enhance_fees(rt, tr)
    _check_enhance_prd(rt, tr)
    return tr.to_formula_report("Enhance.lua", True)


def _halloween_units(item_id):
    hw_units = {
        "15": (290, 414, 592, 846, 1208), "30": (580, 828, 1182, 1690, 2414),
        "40": (772, 1104, 1576, 2252, 3218), "50": (966, 1380, 1970, 2816, 4022),
        "60": (2318, 3312, 4730, 6756, 9652),
    }
    for band, vals in hw_units.items():
        for idx, unit in enumerate(vals, start=1):
            if f"{band}_{idx}" in item_id:
                return unit
    return None


def _ref_disassemble_fee(item_id, level, grade, common, equip, rates):
    if "Event_Halloween_TreasureBox_" in item_id:
        units = _halloween_units(item_id)
        if units is not None:
            return math.floor(common[1]) * units
    if "Treasure_Rg07" in item_id:
        return 6000
    if "TreasureBox" in item_id or "StageBox_RgEx_St07" in item_id:
        return 10 * math.floor(common[level])
    if "CraftGamble" in item_id:
        return math.floor(common[level])
    if any(tag in item_id for tag in ("GoldGamble", "LottoGamble", "MedalGamble")):
        return 10
    base = 1
    if level >= 65 and grade != "RARE":
        base = math.floor(equip[level] * rates["LEGENDARY"] * 1.2)
    return max(1, math.floor(base / 1.2 * rates[grade] / rates["LEGENDARY"] * 0.3))


def _disassemble_cases():
    cases = [
        (f"Event_Halloween_TreasureBox_{band}_{tier}", 60, "RARE")
        for band, tier in itertools.product(("15", "30", "40", "50", "60"), range(1, 6))
    ]
    cases.extend((
        ("Treasure_Rg07_A", 70, "LEGENDARY"),
        ("Super_TreasureBox_01", 65, "RARE"),
        ("StageBox_RgEx_St07_X", 70, "LEGENDARY"),
        ("CraftGamble_Box", 50, "HIGH"),
        ("GoldGamble_01", 40, "MIDDLE"),
        ("LottoGamble_02", 40, "MIDDLE"),
        ("MedalGamble_03", 40, "MIDDLE"),
    ))
    eq_grades = ("MIDDLE", "HIGH", "RARE", "LEGENDARY", "MYTH", "HEAVEN")
    for lv, grade in itertools.product((1, 30, 64, 65, 68, 70), eq_grades):
        cases.append((f"Equip_Blade_{lv}_{grade}", lv, grade))
    return cases


def _check_disassemble(formula_dir):
    common = {lv: 100.0 + lv * 15.0 for lv in range(1, 75)}
    equip = {lv: 500.0 + lv * 120.0 for lv in range(1, 75)}
    rates = {"MIDDLE": 1.0, "HIGH": 1.4, "RARE": 2.0, "LEGENDARY": 3.5, "MYTH": 5.0, "HEAVEN": 6.5}
    rt = LuaRuntime({"CommonItemPrice": common, "EquipmentPrice": equip, "ItemPriceRateByGrade": rates})
    rt.load_file(formula_dir / "GetDisassembleFee.lua")
    fn = rt.globals["GetDisassembleFee"]
    tr = _Tracker()
    for item_id, lv, grade in _disassemble_cases():
        want = _ref_disassemble_fee(item_id, lv, grade, common, equip, rates)
        try:
            got = rt.call(fn, item_id, lv, grade)
            tr.record(got == want, {"args": [item_id, lv, grade], "lua": got, "java": want})
        except LuaRuntimeError as exc:
            tr.record(False, {"args": [item_id, lv, grade], "error": str(exc)}, crashed=True)
    return tr.to_formula_report("GetDisassembleFee.lua", True)


def _ref_zenith_growth(level):
    bounded = min(level, 70)
    for lo_lv, hi_lv, lo_atk, hi_atk, lo_hp, hi_hp in GROWTH_BANDS:
        if bounded <= hi_lv:
            prog = (bounded - lo_lv) / (hi_lv - lo_lv)
            atk_w = (prog + prog ** 1.68) / 2.0
            hp_w = (prog + prog ** 1.75) / 2.0
            return math.floor(lo_atk + (hi_atk - lo_atk) * atk_w + 0.5), math.floor(
                lo_hp + (hi_hp - lo_hp) * hp_w + 0.5
            )
    raise ValueError("missing growth band")


def _check_zenith_growth(formula_dir):
    rt = LuaRuntime()
    baseline = rt.load_file(formula_dir / "ZenithGrowth.lua")
    tr = _Tracker()
    for lv in range(1, 151):
        want = _ref_zenith_growth(lv)
        try:
            res = rt.call(baseline, lv)
            got = tuple(res.values) if hasattr(res, "values") else res
            tr.record(got == want, {"level": lv, "lua": got, "java": want})
        except LuaRuntimeError as exc:
            tr.record(False, {"level": lv, "error": str(exc)}, crashed=True)
    return tr.to_formula_report("ZenithGrowth.lua", False)


def _run_impact_category(rt, evaluate, category, count):
    tr = _Tracker(sample_limit=2)
    for idx in range(count):
        source, target, attack, tables, draw = _build_impact_vector(category, idx)
        want = _ref_zenith_impact(source, target, attack, tables, draw)
        try:
            got = rt.call(evaluate, source, target, attack, tables, draw)
            ok = _impact_matches(got, want)
            tr.record(ok, {"index": idx, "lua_amount": got["amount"], "java_amount": want["amount"]})
        except (LuaAssertionError, LuaRuntimeError) as exc:
            tr.record(False, {"index": idx, "error": str(exc), "java_amount": want["amount"]}, crashed=True)
    return {
        "total": tr.total, "matched": tr.matched, "drift": tr.drift,
        "crash": tr.crash, "samples": tr.samples,
    }


def _check_zenith_impact(formula_dir):
    rt = LuaRuntime()
    evaluate = rt.load_file(formula_dir / "ZenithImpact.lua")
    plan = (
        ("normal", 1800),
        ("damage_minus_rate", 300),
        ("sub_one_damage", 250),
        ("zero_attack_dual_pm", 150),
    )
    categories = {name: _run_impact_category(rt, evaluate, name, cnt) for name, cnt in plan}
    total = sum(item["total"] for item in categories.values())
    matched = sum(item["matched"] for item in categories.values())
    drift = sum(item["drift"] for item in categories.values())
    crash = sum(item["crash"] for item in categories.values())
    status = "pass" if (drift == 0 and crash == 0) else "drift_detected"
    return {
        "file": "ZenithImpact.lua", "write_locked": False, "total": total,
        "matched": matched, "drift": drift, "crash": crash, "status": status,
        "samples": [], "categories": categories,
        "frozen_fix_contract": list(FROZEN_FIX_CONTRACT),
    }


def run_harness(formula_dir=DEFAULT_FORMULA_DIR, strict_all=False):
    started = time.perf_counter()
    results = [
        _check_get_price(formula_dir),
        _check_enhance(formula_dir),
        _check_disassemble(formula_dir),
        _check_zenith_growth(formula_dir),
        _check_zenith_impact(formula_dir),
    ]
    by_name = {item["file"]: item for item in results}
    locked_ok = all(
        by_name[name]["drift"] == 0 and by_name[name]["crash"] == 0
        for name in ("GetPrice.lua", "Enhance.lua", "GetDisassembleFee.lua", "ZenithGrowth.lua")
    )
    impact = by_name["ZenithImpact.lua"]
    normal = impact["categories"]["normal"]
    normal_ok = normal["drift"] == 0 and normal["crash"] == 0
    all_ok = locked_ok and impact["drift"] == 0 and impact["crash"] == 0
    passed = all_ok if strict_all else (locked_ok and normal_ok)
    return {
        "mode": "strict_all" if strict_all else "l173_write_lock",
        "passed": passed,
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
        "formula_dir": str(formula_dir),
        "formulas": results,
        "zenith_impact": {
            "total": impact["total"], "matched": impact["matched"],
            "drift": impact["drift"], "crash": impact["crash"],
            "categories": impact["categories"],
            "frozen_fix_contract": impact["frozen_fix_contract"],
        },
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="L173 5-formula Lua/Java parity harness")
    parser.add_argument(
        "--strict-all", action="store_true", help="Fail on any drift or crash across all 5 formulas",
    )
    parser.add_argument("--formula-dir", type=Path, default=DEFAULT_FORMULA_DIR, help="Formula directory path")
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON report output path")
    args = parser.parse_args(argv)
    report = run_harness(args.formula_dir.resolve(), strict_all=args.strict_all)
    encoded = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
