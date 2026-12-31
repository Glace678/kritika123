#!/usr/bin/env python3
# 【模块职责】核对 Enhance.lua 与 GetPrice.lua 在正常域、高强账本回退、高连败与 NaN/类型边界下的服务端契约。
# 【上游入口与下游输出】命令行直接运行；加载本地公式子集解释器，输出分类计数 JSON，发现偏差或崩溃即非零退出。
# 【线程模型与不变量】纯内存只读校验，不访问网络、数据库或外部运行态；不修改公式或服务端源文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅与 SoloEconomy.java、EnhanceService.java 及 EnhancementPrd.java 对齐，不得放宽断言。
"""Standalone parity harness for Enhance.lua and GetPrice.lua (L173)."""

import json
import math
import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from formula_subset import Program

BASE = TOOLS_DIR.parent
OVERLAY = BASE / "Resource/Common/Script/Formula"
GRADES = ("LOW", "MIDDLE", "HIGH", "RARE", "RARE1", "RARE2", "RARE3", "LEGENDARY", "MYTH", "HEAVEN")
GRADE_MULT = dict(zip(GRADES, (1, 2, 3, 4, 4, 4, 4, 5, 6, 7)))
CATEGORIES = ("COMMON", "CONSUME", "MATERIAL", "EQUIPMENT", "WEAPON", "ARMOR", "ACCESSORY", "", "OTHER")
PRD_TARGETS = (1.0, 0.96, 0.92, 0.88, 0.84, 0.80, 0.75, 0.55, 0.46, 0.38, 0.30, 0.22, 0.15, 0.11, 0.08)
PRD_CAPS = (1, 2, 2, 2, 2, 2, 2, 3, 4, 4, 5, 7, 10, 13, 18)


def clamp(value, low, high):
    return max(low, min(high, value))


def check_eq(got, want, label, args):
    if got != want:
        raise AssertionError(f"{label} drift at {args!r}: got={got!r}, want={want!r}")


def check_close(got, want, label, args, tol=1e-14):
    if got is None or not math.isfinite(got) or abs(got - want) > tol:
        raise AssertionError(f"{label} drift at {args!r}: got={got!r}, want={want!r}")


def ref_sell_price(level, grade, category):
    g = GRADE_MULT.get((grade or "").upper(), 1)
    cat = (category or "").upper()
    if cat in CATEGORIES[:3]:
        k = 1
    elif cat in CATEGORIES[3:7]:
        k = 2
    else:
        k = 0
    return k * clamp(level, 1, 150) * g


def ref_enhance_fee(level, enhance):
    e = clamp(enhance, 0, 20)
    return 10 + 2 * clamp(level, 1, 150) + 5 * e * e


def ref_classic_chance(level, misses):
    return clamp(10000 - 420 * clamp(level, 0, 20) + 1000 * clamp(misses, 0, 10), 1800, 10000)


def prd_expected_attempts(limit, slope):
    mean = 1.0
    for step in range(limit - 1, 0, -1):
        miss = max(0.0, 1.0 - step * slope)
        mean = 1.0 + miss * mean
    return mean


def solve_prd_slopes():
    slopes = []
    for target, limit in zip(PRD_TARGETS, PRD_CAPS):
        lo, hi = 0.0, 1.0
        goal = 1.0 / target
        for _ in range(64):
            mid = (lo + hi) / 2.0
            if prd_expected_attempts(limit, mid) > goal:
                lo = mid
            else:
                hi = mid
        slopes.append((lo + hi) / 2.0)
    return tuple(slopes)


def ref_prd_chance(slopes, level, misses):
    limit = PRD_CAPS[level]
    if misses >= limit - 1:
        return 1.0
    return min(1.0, (misses + 1) * slopes[level])


def ref_prd_charge(level, misses):
    threshold = PRD_CAPS[level] - 1
    if threshold == 0:
        return 1.0
    return min(1.0, misses / threshold)


def check_sell_price(prog):
    count = 0
    levels = (-20, 0, *range(1, 151, 3), 150, 151, 200)
    for level in levels:
        for grade in (*GRADES, "rare", None):
            for cat in (*CATEGORIES, "equipment"):
                got = prog.runtime().call("GetSellPrice", [level, grade, cat])
                check_eq(got, ref_sell_price(level, grade, cat), "GetSellPrice", (level, grade, cat))
                count += 1
    edge_levels = (
        (float("nan"), 1),
        (float("inf"), 150),
        (float("-inf"), 1),
        (None, 1),
        (False, 1),
        (True, 1),
        ("", 1),
        ("abc", 1),
        ("nan", 1),
        ("42", 42),
        (0.9, 1),
        (1.9, 1),
        (150.9, 150),
    )
    for raw, clamped in edge_levels:
        got = prog.runtime().call("GetSellPrice", [raw, "HEAVEN", "WEAPON"])
        check_eq(got, ref_sell_price(clamped, "HEAVEN", "WEAPON"), "GetSellPrice edge", (raw,))
        count += 1
    return count


def check_enhance_fees(prog):
    count = 0
    levels = (-10, 0, *range(1, 151, 6), 150, 151, 200)
    for level in levels:
        for enh in range(-1, 22):
            item = {"GetLevel": level, "GetEnhanceLevel": enh}
            want = ref_enhance_fee(level, enh)
            for fn in ("GetEnhanceFee", "GetLightEnhanceFee"):
                check_eq(prog.runtime().call(fn, [item]), want, fn, (level, enh))
                count += 1
    bad_items = (
        (None, 12),
        (False, 12),
        (True, 12),
        (0, 12),
        (42, 12),
        (float("nan"), 12),
        (float("inf"), 12),
        (float("-inf"), 12),
        ("", 12),
        ("bad", 12),
        ({}, 12),
        ({"GetLevel": 50}, ref_enhance_fee(50, 0)),
        ({"GetEnhanceLevel": 10}, ref_enhance_fee(1, 10)),
        ({"GetLevel": float("nan"), "GetEnhanceLevel": float("nan")}, 12),
        ({"GetLevel": float("inf"), "GetEnhanceLevel": float("inf")}, ref_enhance_fee(150, 20)),
        ({"GetLevel": float("-inf"), "GetEnhanceLevel": float("-inf")}, 12),
        ({"GetLevel": "abc", "GetEnhanceLevel": "xyz"}, 12),
        ({"GetLevel": "50", "GetEnhanceLevel": "10"}, ref_enhance_fee(50, 10)),
    )
    for item, want in bad_items:
        for fn in ("GetEnhanceFee", "GetLightEnhanceFee"):
            check_eq(prog.runtime().call(fn, [item]), want, fn + " edge", (item,))
            count += 1
    return count


def check_classic_chance(prog):
    count = 0
    for level in range(-2, 24):
        for misses in range(-2, 14):
            want = ref_classic_chance(level, misses)
            for journal in (None, False):
                got = prog.runtime().call("SoloEnhanceChanceBasisPoints", [level, misses, journal])
                check_eq(got, want, "classic chance", (level, misses, journal))
                count += 1
    edge_pairs = (
        (float("nan"), 0, ref_classic_chance(0, 0)),
        (0, float("nan"), ref_classic_chance(0, 0)),
        (float("nan"), float("nan"), ref_classic_chance(0, 0)),
        (float("inf"), 0, ref_classic_chance(20, 0)),
        (float("-inf"), float("inf"), ref_classic_chance(0, 10)),
        (None, None, ref_classic_chance(0, 0)),
        ("abc", "xyz", ref_classic_chance(0, 0)),
        ("10", "5", ref_classic_chance(10, 5)),
    )
    for level, misses, want in edge_pairs:
        got = prog.runtime().call("SoloEnhanceChanceBasisPoints", [level, misses])
        check_eq(got, want, "classic edge", (level, misses))
        count += 1
    return count


def check_prd_and_high_miss(prog, slopes):
    prd_count = 0
    high_miss_count = 0
    for level in range(15):
        for misses in (*range(0, 106), 1000, 100000):
            want_chance = ref_prd_chance(slopes, level, misses)
            want_charge = ref_prd_charge(level, misses)
            want_bps = math.floor(10000.0 * want_chance + 0.5)
            got_chance = prog.runtime().call("SoloZenithEnhanceChance", [level, misses])
            got_charge = prog.runtime().call("SoloZenithEnhanceCharge", [level, misses])
            got_bps = prog.runtime().call("SoloEnhanceChanceBasisPoints", [level, misses, True])
            check_close(got_chance, want_chance, "PRD chance", (level, misses))
            check_close(got_charge, want_charge, "PRD charge", (level, misses))
            check_eq(got_bps, want_bps, "PRD bps", (level, misses))
            if misses <= 100:
                prd_count += 1
            else:
                high_miss_count += 1
    return prd_count, high_miss_count


def check_journal_fallback_and_invalid(prog):
    fallback_count = 0
    for level in range(15, 21):
        for misses in range(0, 11):
            want = ref_classic_chance(level, misses)
            got = prog.runtime().call("SoloEnhanceChanceBasisPoints", [level, misses, True])
            check_eq(got, want, "journal fallback", (level, misses))
            check_eq(prog.runtime().call("SoloZenithEnhanceChance", [level, misses]), None, "PRD >14", (level, misses))
            check_eq(prog.runtime().call("SoloZenithEnhanceCharge", [level, misses]), None, "charge >14", (level, misses))
            fallback_count += 1
        for misses, eff in ((-1, 0), (105, 10), (float("nan"), 0), (float("inf"), 10), (None, 0), ("abc", 0)):
            got = prog.runtime().call("SoloEnhanceChanceBasisPoints", [level, misses, True])
            check_eq(got, ref_classic_chance(level, eff), "journal fallback edge", (level, misses))
            fallback_count += 1
    invalid_count = 0
    bad_levels = (-1, 21, 100, 1.5, float("nan"), float("inf"), float("-inf"), None, False, True, "0", "15", "abc", {})
    for level in bad_levels:
        for fn in ("SoloZenithEnhanceChance", "SoloZenithEnhanceCharge"):
            check_eq(prog.runtime().call(fn, [level, 0]), None, fn + " invalid level", (level,))
        check_eq(prog.runtime().call("SoloEnhanceChanceBasisPoints", [level, 0, True]), None, "journal invalid level", (level,))
        invalid_count += 1
    bad_misses = (-1, 0.5, float("nan"), float("inf"), float("-inf"), None, False, True, "0", "abc", {})
    for misses in bad_misses:
        for fn in ("SoloZenithEnhanceChance", "SoloZenithEnhanceCharge"):
            check_eq(prog.runtime().call(fn, [0, misses]), None, fn + " invalid misses", (misses,))
        check_eq(prog.runtime().call("SoloEnhanceChanceBasisPoints", [0, misses, True]), None, "journal invalid misses", (misses,))
        invalid_count += 1
    return fallback_count, invalid_count


def run_harness():
    scripts = [(n, (OVERLAY / f"{n}.lua").read_text(encoding="utf-8")) for n in ("GetPrice", "Enhance")]
    prog = Program(scripts)
    slopes = solve_prd_slopes()
    sell_count = check_sell_price(prog)
    fee_count = check_enhance_fees(prog)
    classic_count = check_classic_chance(prog)
    prd_count, high_miss_count = check_prd_and_high_miss(prog, slopes)
    fallback_count, invalid_count = check_journal_fallback_and_invalid(prog)
    total = sell_count + fee_count + classic_count + prd_count + high_miss_count + fallback_count + invalid_count
    if total < 9342:
        raise AssertionError(f"Expected >= 9342 test cases, ran {total}")
    return {
        "sell_price": sell_count,
        "enhance_fee": fee_count,
        "classic_chance": classic_count,
        "prd_0_14_0_100": prd_count,
        "prd_high_miss": high_miss_count,
        "journal_15_20_fallback": fallback_count,
        "invalid_guards": invalid_count,
        "total_cases": total,
        "drift": 0,
        "crashes": 0,
    }


def main():
    summary = run_harness()
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
