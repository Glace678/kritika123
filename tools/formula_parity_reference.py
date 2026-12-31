# 【模块职责】集中组织公式测试中的参考数据及纯算术预期。
# 【上下游】供统一 formula-parity 入口调用，只读取本仓的原始公式。
# 【不变量】保留各历史场景的输入、精度、退出码及真实独立对照。
# 【修改指南】不要用被测 Lua 或 Java 的计算结果反填预期值。
from __future__ import annotations

import math
from formula_subset import Program


GRADES = ("LOW", "MIDDLE", "HIGH", "RARE", "RARE1", "RARE2", "RARE3", "LEGENDARY", "MYTH", "HEAVEN")


GRADE_MULT = dict(zip(GRADES, (1, 2, 3, 4, 4, 4, 4, 5, 6, 7)))


GRADE_RATE = dict(zip(GRADES, (1.0, 1.2, 1.5, 2.0, 2.1, 2.3, 2.5, 2.5, 2.5, 2.5)))


CATEGORIES = ("COMMON", "CONSUME", "MATERIAL", "EQUIPMENT", "WEAPON", "ARMOR", "ACCESSORY", "", "OTHER")


CAT_MULT = {"COMMON": 1, "CONSUME": 1, "MATERIAL": 1, "EQUIPMENT": 2, "WEAPON": 2, "ARMOR": 2, "ACCESSORY": 2}


PRD_TARGETS = (1.0, 0.96, 0.92, 0.88, 0.84, 0.80, 0.75, 0.55, 0.46, 0.38, 0.30, 0.22, 0.15, 0.11, 0.08)


PRD_CAPS = (1, 2, 2, 2, 2, 2, 2, 3, 4, 4, 5, 7, 10, 13, 18)


GROWTH_BANDS = (
    (1, 15, 85, 310, 1200, 4500),
    (16, 35, 350, 1280, 5000, 16500),
    (36, 55, 1400, 3950, 18000, 48000),
    (56, 65, 4200, 8200, 52000, 96000),
    (66, 70, 8800, 14500, 105000, 168000),
)


HALLOWEEN_TIERS = {
    "15": (290, 414, 592, 846, 1208), "30": (580, 828, 1182, 1690, 2414),
    "40": (772, 1104, 1576, 2252, 3218), "50": (966, 1380, 1970, 2816, 4022),
    "60": (2318, 3312, 4730, 6756, 9652),
}


SPECIAL_IDS = (
    [f"Event_Halloween_TreasureBox_{b}_{i}" for b in HALLOWEEN_TIERS for i in range(1, 6)]
    + ["Event_Halloween_TreasureBox_unknown", "Treasure_Rg07", "TreasureBox", "StageBox_RgEx_St07",
       "CraftGamble", "GoldGamble", "LottoGamble", "MedalGamble", "regular-equipment"]
)


def read_lua(path):
    raw = path.read_bytes()
    return (raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw).decode("latin1")


def load_price_table(formula_dir, server_repo):
    candidates = [formula_dir / "PriceTable.lua"]
    if server_repo:
        candidates.append(server_repo / "resource-minimal/Common/Script/Formula/PriceTable.lua")
    for path in candidates:
        if path.is_file():
            src = read_lua(path)
            return src, Program([("PriceTable", src)]).globals, str(path)
    lines = ["ItemPriceRateByGrade = {}; EquipmentPrice = {}; CommonItemPrice = {};"]
    lines += [f'ItemPriceRateByGrade["{g}"] = {r};' for g, r in GRADE_RATE.items()]
    lines += [f"EquipmentPrice[{lv}] = {6 * lv}; CommonItemPrice[{lv}] = {5 * lv};" for lv in range(1, 151)]
    src = "\n".join(lines) + "\n"
    return src, Program([("PriceTable", src)]).globals, "builtin_baseline"


def is_finite_num(val):
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def clamp(val, low, high):
    return max(low, min(high, val))


def ref_sell(level, grade, cat):
    lv = clamp(math.floor(level), 1, 150) if is_finite_num(level) else 1
    return CAT_MULT.get((cat or "").upper(), 0) * lv * GRADE_MULT.get((grade or "").upper(), 1)


def ref_enhance_fee(level, enh):
    lv = clamp(math.floor(level), 1, 150) if is_finite_num(level) else 1
    e = clamp(math.floor(enh), 0, 20) if is_finite_num(enh) else 0
    return 10 + 2 * lv + 5 * e * e


def ref_enhance_chance(level, misses):
    lv = clamp(math.floor(level), 0, 20) if is_finite_num(level) else 0
    m = clamp(math.floor(misses), 0, 10) if is_finite_num(misses) else 0
    return clamp(10000 - 420 * lv + 1000 * m, 1800, 10000)


def solve_prd_slope(target, cap):
    if target >= 1.0:
        return 1.0
    lo, hi, goal = 0.0, 1.0, 1.0 / target
    for _ in range(64):
        mid, mean = (lo + hi) / 2.0, 1.0
        for n in range(cap - 1, 0, -1):
            mean = 1.0 + max(0.0, 1.0 - n * mid) * mean
        if mean > goal:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


PRD_SLOPES = tuple(solve_prd_slope(t, c) for t, c in zip(PRD_TARGETS, PRD_CAPS))


def ref_prd(level, misses):
    if not (is_finite_num(level) and is_finite_num(misses)):
        return None
    if math.floor(level) != level or math.floor(misses) != misses:
        return None
    lv, m = int(level), int(misses)
    if lv < 0 or lv > 14 or m < 0:
        return None
    cap = PRD_CAPS[lv]
    chance = 1.0 if m >= cap - 1 else min(1.0, (m + 1) * PRD_SLOPES[lv])
    charge = 1.0 if cap == 1 else min(1.0, m / (cap - 1))
    return chance, charge, math.floor(10000.0 * chance + 0.5)


def _halloween_units(item_id):
    for band, vals in HALLOWEEN_TIERS.items():
        for idx, units in enumerate(vals, 1):
            if f"{band}_{idx}" in item_id:
                return units
    return None


def ref_disassemble(item_id, level, grade, tables):
    if not isinstance(item_id, str) or not is_finite_num(level):
        return None
    valid_level = level == math.floor(level)
    common, equip, rates = tables["CommonItemPrice"], tables["EquipmentPrice"], tables["ItemPriceRateByGrade"]
    if "Event_Halloween_TreasureBox_" in item_id:
        units = _halloween_units(item_id)
        if units is not None:
            return math.floor(common[1]) * units
    elif "Treasure_Rg07" in item_id:
        return 6000
    elif "TreasureBox" in item_id or "StageBox_RgEx_St07" in item_id:
        if not valid_level:
            return 1
        return 10 * math.floor(common[level]) if level in common else None
    elif "CraftGamble" in item_id:
        if not valid_level:
            return 1
        return math.floor(common[level]) if level in common else None
    elif any(k in item_id for k in ("GoldGamble", "LottoGamble", "MedalGamble")):
        return 10
    if not valid_level:
        return 1
    if grade not in rates:
        return None
    base = 1
    if level >= 65 and grade != "RARE":
        if level not in equip:
            return None
        base = math.floor(equip[level] * rates["LEGENDARY"] * 1.2)
    return max(1, math.floor(base / 1.2 * rates[grade] / rates["LEGENDARY"] * 0.3))


def ref_growth(level):
    if not is_finite_num(level) or level < 1 or math.floor(level) != level:
        return None
    bounded = min(int(level), 70)
    for lo, hi, a0, a1, h0, h1 in GROWTH_BANDS:
        if bounded <= hi:
            p = (bounded - lo) / (hi - lo)
            wa, wh = (p + p ** 1.68) / 2.0, (p + p ** 1.75) / 2.0
            return math.floor(a0 + (a1 - a0) * wa + 0.5), math.floor(h0 + (h1 - h0) * wh + 0.5)
    return None


def ref_impact_java(case):
    base = case["attack"]
    if case["physical"] > 0 and case["magical"] > 0:
        base = max(case["physical"], case["magical"]) + 0.15 * min(case["physical"], case["magical"])
    power = base * (1.0 + case["gain"]) + case["tier"] * case["tierRate"] + case["fixed"]
    half = 450.0 + 38.0 * case["level"] + 1.45 * case["level"] * case["level"]
    rem = case["armorBasis"] / (case["armorBasis"] + max(0.0, case["penetration"]))
    defense = half / (half + max(0.0, case["armor"]) * rem)
    raw = max(0.0, case["critRating"] - case["evadeRating"] + case["critBonus"])
    chance = raw if raw <= 0.65 else min(math.nextafter(0.90, 0.0), 0.65 + 0.25 * math.tanh((raw - 0.65) / 0.30))
    total = max(0.0, case["critDamage"] - 1.5 + case["monsterCrit"] + 1.5 * (raw - chance))
    limit = min(math.nextafter(2.65, 0.0), 1.50 + 1.15 * (total / (total + 1.40)))
    crit = case["draw"] < chance
    factor = limit if crit else 1.0
    net = case["elemNet"]
    elem = 1.0
    if net is not None:
        elem = 240.0 / (240.0 - net) if net < 0 else 1.0 + net / (240.0 + 0.45 * net)
    tac = 1.0 + sum(b for k, b in (("back", 0.14), ("counter", 0.18), ("air", 0.10), ("broken", 0.40)) if case[k])
    val = power * case["skill"] * defense * factor * elem * tac
    if case["damageMinusRate"] > 1e-10:
        val *= max(0.0, 1.0 - case["damageMinusRate"])
    if case["reduce"]:
        val *= 0.1
    if case["guard"]:
        val *= 0.01
    return (power, case["skill"], defense, factor, elem, tac, chance, limit, crit, max(1, math.floor(val)))
