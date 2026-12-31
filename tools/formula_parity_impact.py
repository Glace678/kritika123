# 【模块职责】计算战斗公式回归中固定的属性向量与独立预期。
# 【上下游】供统一 formula-parity 入口调用，只读取本仓的原始公式。
# 【不变量】保留各历史场景的输入、精度、退出码及真实独立对照。
# 【修改指南】保持原六个乘区与取整次序。
from __future__ import annotations

import math
import random


CATEGORY_SEEDS = {
    "normal": 173001,
    "damage_minus_rate": 173002,
    "sub_one_damage": 173003,
    "zero_attack_dual_pm": 173004,
}


IMPACT_METRICS = (
    "power", "skill", "defense", "criticalScale", "element", "tactical", "chance", "criticalLimit",
)


def _ref_rating(value, scale):
    raw = scale["base"] + (value / scale["required"] - 1.0) * scale["slope"]
    return max(scale["lower"], min(raw, scale["upper"]))


def _ref_element(elements):
    best = None
    pos = 1
    while pos in elements:
        pair = elements[pos]
        net = pair["attack"] - pair["resistance"]
        if best is None or net > best:
            best = net
        pos += 1
    if best is None:
        return 1.0
    return 240.0 / (240.0 - best) if best < 0 else 1.0 + best / (240.0 + 0.45 * best)


def _ref_zenith_impact(source, target, attack, tables, draw):
    base = source["attack"]
    if source["physical"] > 0 and source["magical"] > 0:
        base = max(source["physical"], source["magical"]) + 0.15 * min(source["physical"], source["magical"])
    power = base * (1.0 + source["gain"]) + source["tier"] * source["tierRate"] + source["fixed"]
    half = 450.0 + 38.0 * source["level"] + 1.45 * source["level"] * source["level"]
    rem = tables["armor"] / (tables["armor"] + max(0.0, source["penetration"]))
    defense = half / (half + max(0.0, target["armor"]) * rem)
    raw = max(
        0.0,
        _ref_rating(source["critical"], tables["critical"])
        - _ref_rating(target["evade"], tables["evade"])
        + source["criticalBonus"],
    )
    chance = raw
    if raw > 0.65:
        chance = min(math.nextafter(0.90, 0.0), 0.65 + 0.25 * math.tanh((raw - 0.65) / 0.30))
    total = max(0.0, source["criticalDamage"] - 1.5 + source["monsterCritical"] + 1.5 * (raw - chance))
    limit = min(math.nextafter(2.65, 0.0), 1.5 + 1.15 * (total / (total + 1.4)))
    is_crit = draw < chance
    crit_scale = limit if is_crit else 1.0
    elem = _ref_element(attack["elements"])
    tact = 1.0 + sum(
        bonus for key, bonus in (("back", 0.14), ("counter", 0.18), ("air", 0.10), ("broken", 0.40))
        if attack[key]
    )
    value = power * attack["skill"] * defense * crit_scale * elem * tact
    minus_rate = target.get("damageMinusRate", 0.0)
    if minus_rate > 1e-10:
        value *= max(0.0, 1.0 - minus_rate)
    if attack["reduce"]:
        value *= 0.1
    if attack["guard"]:
        value *= 0.01
    return {
        "power": power, "skill": attack["skill"], "defense": defense, "criticalScale": crit_scale,
        "element": elem, "tactical": tact, "chance": chance, "criticalLimit": limit,
        "critical": is_crit, "amount": max(1, math.floor(value)),
    }


def _make_tables(level, target_lv):
    return {
        "armor": 300.0 + 35.0 * level + 0.9 * level * level,
        "critical": {
            "required": 200.0 + 18.0 * target_lv, "base": 0.12,
            "slope": 0.15, "lower": 0.0, "upper": 1.2,
        },
        "evade": {
            "required": 180.0 + 16.0 * level, "base": 0.05,
            "slope": 0.10, "lower": 0.0, "upper": 0.5,
        },
    }


def _apply_impact_category(category, rng, source, target, attack):
    if category == "damage_minus_rate":
        target["damageMinusRate"] = round(rng.uniform(0.15, 1.0), 4)
        attack["guard"] = False
        attack["reduce"] = False
        return
    if category == "sub_one_damage":
        source.update({"attack": float(rng.randint(5, 40)), "physical": 0.0, "magical": 0.0})
        source.update({"gain": 0.0, "tier": 0.0, "fixed": 0.0})
        target.update({"armor": float(rng.randint(80000, 300000)), "damageMinusRate": 0.0})
        attack.update({"skill": 0.05, "guard": True, "reduce": True})
        return
    if category == "zero_attack_dual_pm":
        source["attack"] = 0.0
        source["physical"] = float(rng.randint(1200, 30000))
        source["magical"] = float(rng.randint(1200, 30000))
        target["damageMinusRate"] = 0.0
        attack["guard"] = False
        attack["reduce"] = False


def _build_impact_vector(category, idx):
    rng = random.Random(CATEGORY_SEEDS[category] * 1000003 + idx)
    level = 1 + (idx % 70)
    target_lv = 1 + ((idx * 7) % 70)
    flags = idx % 64
    source = {
        "level": level, "attack": float(rng.randint(800, 45000)),
        "physical": float(rng.choice((0, rng.randint(500, 40000)))),
        "magical": float(rng.choice((0, rng.randint(500, 40000)))),
        "gain": round(rng.uniform(0.0, 1.2), 4),
        "tier": float(rng.randint(0, 1500)), "tierRate": round(rng.uniform(0.2, 1.0), 4),
        "fixed": float(rng.randint(0, 800)), "penetration": float(rng.randint(0, 5000)),
        "critical": float(rng.randint(0, 3000)), "criticalBonus": round(rng.uniform(0.0, 0.8), 4),
        "criticalDamage": round(rng.uniform(1.5, 2.4), 4),
        "monsterCritical": round(rng.uniform(0.0, 0.5), 4),
    }
    target = {"armor": float(rng.randint(0, 6000)), "evade": float(rng.randint(0, 1200))}
    if idx % 2 == 0:
        target["damageMinusRate"] = 0.0
    elems = {}
    if idx % 3 >= 1:
        elems[1] = {"attack": float(rng.randint(0, 300)), "resistance": float(rng.randint(0, 250))}
    if idx % 3 == 2:
        elems[2] = {"attack": float(rng.randint(0, 300)), "resistance": float(rng.randint(0, 250))}
    attack = {
        "skill": round(rng.uniform(0.5, 12.0), 4),
        "back": bool(flags & 1), "counter": bool(flags & 2), "air": bool(flags & 4),
        "broken": bool(flags & 8), "guard": bool(flags & 16), "reduce": bool(flags & 32),
        "elements": elems,
    }
    draw = round(rng.uniform(0.0, 1.0), 6)
    _apply_impact_category(category, rng, source, target, attack)
    return source, target, attack, _make_tables(level, target_lv), draw


def _impact_matches(got, want):
    if got["amount"] != want["amount"] or bool(got["critical"]) != want["critical"]:
        return False
    return all(abs(float(got[k]) - float(want[k])) <= 1e-9 for k in IMPACT_METRICS)
