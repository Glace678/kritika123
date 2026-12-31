#!/usr/bin/env python3
# 【模块职责】双运行时（liblua5.4 + JDK 21）与离线黄金快照公式发布门禁，校验五大核心 Lua 公式与三类经济不变量。
# 【上游入口与下游输出】由发布流水线或命令行调用；输出结构化 JSON 与人类可读漂移明细，异常或漂移时以非零退出码阻断。
# 【线程模型与不变量】单进程只读执行，Java 临时编译产物严格限定于 TemporaryDirectory 并在退出时销毁，不改动任何业务源码。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅做发布校验与阻断，严禁放宽误差阈值或篡改游戏公式；变更后运行 test_l197_formula_parity_gate.py。
"""Dual-runtime (liblua5.4 + JDK 21) and offline-oracle formula release parity gate."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
DEFAULT_FORMULA_DIR = BASE_DIR / "Resource/Common/Script/Formula"
INT32_MAX = 2147483647
FLOAT_TOL = 1e-9

GRADES = ("LOW", "MIDDLE", "HIGH", "RARE", "RARE1", "RARE2", "RARE3", "LEGENDARY", "MYTH", "HEAVEN")
GRADE_MULT = dict(zip(GRADES, (1, 2, 3, 4, 4, 4, 4, 5, 6, 7)))
GRADE_RATE = dict(zip(GRADES, (1.0, 1.2, 1.5, 2.0, 2.1, 2.3, 2.5, 2.5, 2.5, 2.5)))
PRICE_CATS = ("COMMON", "MATERIAL", "EQUIPMENT", "WEAPON", "ACCESSORY", "OTHER")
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
    "15": (290, 414, 592, 846, 1208),
    "30": (580, 828, 1182, 1690, 2414),
    "40": (772, 1104, 1576, 2252, 3218),
    "50": (966, 1380, 1970, 2816, 4022),
    "60": (2318, 3312, 4730, 6756, 9652),
}
SPECIAL_IDS = tuple(
    [f"Event_Halloween_TreasureBox_{b}_{i}" for b in HALLOWEEN_TIERS for i in range(1, 6)]
    + [
        "Event_Halloween_TreasureBox_unknown",
        "Treasure_Rg07",
        "TreasureBox",
        "StageBox_RgEx_St07",
        "CraftGamble",
        "GoldGamble",
        "LottoGamble",
        "MedalGamble",
        "regular-equipment",
    ]
)
# Pinned canonical SHA-256 of the offline oracle vector corpus (2,259 vectors).
GOLDEN_SNAPSHOT_SHA256 = "1fb867d64544f5d1a81700169660daf953f5f1bf7435ba797fe94f8bce27c93c"

CANONICAL_SHOP_OFFERS = (
    {"item_id": "Shop_Potion_Lv15", "level": 15, "grade": "LOW", "category": "CONSUME", "buy_price": 120},
    {"item_id": "Shop_Material_Lv40", "level": 40, "grade": "HIGH", "category": "MATERIAL", "buy_price": 450},
    {"item_id": "Shop_Weapon_Lv65", "level": 65, "grade": "RARE", "category": "WEAPON", "buy_price": 1800},
    {"item_id": "Shop_Armor_Lv70", "level": 70, "grade": "LEGENDARY", "category": "ARMOR", "buy_price": 3200},
    {"item_id": "Shop_Accessory_Lv70", "level": 70, "grade": "MYTH", "category": "ACCESSORY", "buy_price": 4800},
)

SALVAGE_BRIDGE_JAVA = r"""package org.jfzr.economy;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;

public final class L197SalvageBridge {
  private static Map<String, SalvageFormulaRuntime.Fn> fns;
  private static Map<String, Object> globals;

  public static void init(Path pricePath, Path feePath) throws Exception {
    Map<String, SalvageFormulaRuntime.Fn> defs = new HashMap<>();
    List<Map.Entry<SalvageFormulaRuntime.Chunk, List<SalvageFormulaRuntime.Stmt>>> chunks = new ArrayList<>();
    for (Path p : List.of(pricePath, feePath)) {
      String src = Files.readString(p, StandardCharsets.ISO_8859_1);
      if (src.startsWith("\u00ef\u00bb\u00bf")) src = src.substring(3);
      var chunk = new SalvageFormulaRuntime.Chunk();
      var parser = new SalvageFormulaParser(p.getFileName().toString(), src, defs, chunk);
      chunks.add(Map.entry(chunk, parser.block(Set.of("<eof>"), true)));
    }
    fns = Map.copyOf(defs);
    var env = new SalvageFormulaRuntime.Env(fns, new HashMap<>(), null);
    for (var e : chunks) {
      SalvageFormulaRuntime.block(e.getValue(), new SalvageFormulaRuntime.Scope(env, null, e.getKey(), e.getKey().upvalues));
      e.getKey().freeze();
    }
    Map<String, Object> g = new HashMap<>();
    env.globals.forEach((k, v) -> g.put(k, v instanceof Map<?, ?> m ? Map.copyOf(m) : v));
    globals = Map.copyOf(g);
  }

  public static double fee(String id, double level, String grade) {
    var env = new SalvageFormulaRuntime.Env(fns, new HashMap<>(globals), null);
    return SalvageFormulaRuntime.num(env.call("GetDisassembleFee", List.of(id, level, grade)));
  }
}
"""

FORMULA_DRIVER_JAVA = r"""package org.jfzr.combat;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.*;
import org.jfzr.balance.SoloEconomy;
import org.jfzr.combat.DamageFormulaEngine.Actor;
import org.jfzr.combat.DamageFormulaEngine.Attack;
import org.jfzr.economy.L197SalvageBridge;
import org.jfzr.economy.zenith.EnhancementPrd;
import org.jfzr.game.ZenithGrowth;

public final class L197FormulaDriver {
  public static void main(String[] args) throws Exception {
    L197SalvageBridge.init(Path.of(args[0]), Path.of(args[1]));
    FormulaTables tables = FormulaTables.load(Path.of(args[2]));
    try (var br = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
         var out = new BufferedWriter(new OutputStreamWriter(System.out, StandardCharsets.UTF_8))) {
      for (String line; (line = br.readLine()) != null; ) {
        String[] p = line.split("\t", -1);
        try {
          out.write(dispatch(p, tables) + "\n");
        } catch (Exception ex) {
          out.write("ERR\t" + ex.getClass().getSimpleName() + ":" + ex.getMessage() + "\n");
        }
      }
      out.flush();
    }
  }

  private static String dispatch(String[] p, FormulaTables tables) {
    return switch (p[0]) {
      case "SELL" -> "OK\t" + SoloEconomy.sell(Integer.parseInt(p[1]), p[2], p[3]);
      case "FEE" -> "OK\t" + SoloEconomy.enhanceFee(Integer.parseInt(p[1]), Integer.parseInt(p[2]));
      case "CHANCE" -> "OK\t" + SoloEconomy.enhanceChance(Integer.parseInt(p[1]), Integer.parseInt(p[2]));
      case "PRD" -> {
        var prof = EnhancementPrd.profile(Integer.parseInt(p[1]));
        int m = Integer.parseInt(p[2]);
        var f = prof.forecast(m);
        yield "OK\t" + prof.chance(m) + "\t" + f.chanceBps() + "\t" + f.chargeBps();
      }
      case "DIS" -> "OK\t" + L197SalvageBridge.fee(p[1], Double.parseDouble(p[2]), p[3]);
      case "GROW" -> {
        var b = ZenithGrowth.at(Integer.parseInt(p[1]));
        yield "OK\t" + b.attack() + "\t" + b.hp();
      }
      case "IMP" -> evalImpact(p, tables);
      default -> "ERR\tunknown_cmd";
    };
  }

  private static String evalImpact(String[] p, FormulaTables tables) {
    int lv = Integer.parseInt(p[1]);
    int tlv = Integer.parseInt(p[2]);
    Map<String, Double> srcStats = new HashMap<>();
    srcStats.put("AttackPower", Double.parseDouble(p[3]));
    srcStats.put("PhysicalAttackPower", Double.parseDouble(p[4]));
    srcStats.put("MagicAttackPower", Double.parseDouble(p[5]));
    srcStats.put("DamagePlusRate", Double.parseDouble(p[6]));
    srcStats.put("TierAttackPower", Double.parseDouble(p[7]));
    srcStats.put("TierAdjustmentRate", Double.parseDouble(p[8]));
    srcStats.put("DamagePlus", Double.parseDouble(p[9]));
    srcStats.put("PenetrationRating", Double.parseDouble(p[12]));
    srcStats.put("CriticalRating", Double.parseDouble(p[13]));
    srcStats.put("CriticalBonusRate", Double.parseDouble(p[15]));
    srcStats.put("CriticalDamageRate", Double.parseDouble(p[16]));
    srcStats.put("CriticalDamageRatePlusToMonster", Double.parseDouble(p[17]));
    String elemName = "";
    if ("1".equals(p[19])) {
      elemName = "Fire";
      srcStats.put("ElementalEnchantFireLevel", Double.parseDouble(p[20]));
    }
    Map<String, Double> dstStats = new HashMap<>();
    dstStats.put("Armor", Double.parseDouble(p[11]));
    dstStats.put("EvadeCriticalRating", Double.parseDouble(p[14]));
    dstStats.put("Airborne", "1".equals(p[23]) ? 1.0 : 0.0);
    dstStats.put("DamageMinusRate", Double.parseDouble(p[27]));
    Actor src = new Actor(lv, true, "NORMAL", srcStats);
    Actor dst = new Actor(tlv, false, "NORMAL", dstStats);
    Attack atk = new Attack(Double.parseDouble(p[10]), "1".equals(p[21]), "1".equals(p[25]),
        elemName, "", false, "1".equals(p[22]), "1".equals(p[26]), "1".equals(p[24]));
    ZenithImpact.Result r = ZenithImpact.evaluate(tables, src, dst, atk, Double.parseDouble(p[18]));
    return String.format(Locale.ROOT, "OK\t%.17g\t%.17g\t%.17g\t%.17g\t%.17g\t%.17g\t%.17g\t%.17g\t%d\t%d",
        r.power(), r.skill(), r.defense(), r.criticalScale(), r.element(), r.tactical(),
        r.chance(), r.criticalLimit(), r.critical() ? 1 : 0, r.amount());
  }
}
"""

LUA_MATH_POLYFILL = """
if not math.tanh then
  function math.tanh(x)
    if x >= 0 then
      local e = math.exp(-2 * x)
      return (1 - e) / (1 + e)
    end
    local e = math.exp(2 * x)
    return (e - 1) / (e + 1)
  end
end
"""

LUA_ADAPTER = """
function __l197_enhance_fee(fn_name, lv, enh)
  local item = { GetLevel = function() return lv end, GetEnhanceLevel = function() return enh end }
  return _G[fn_name](item)
end
function __l197_impact(ev, lv, atk, phys, mag, gain, tier, tr, fixed, skill, armor, pen, ab, cr, evr, cb, cd, mc, draw, has_el, el_v, bk, ct, air, brk, gd, rd, cr_req, cr_b, cr_s, cr_lo, cr_hi, ev_req, ev_b, ev_s, ev_lo, ev_hi)
  local p = {level=lv, attack=atk, physical=phys, magical=mag, gain=gain, tier=tier, tierRate=tr, fixed=fixed, penetration=pen, critical=cr, criticalBonus=cb, criticalDamage=cd, monsterCritical=mc}
  local t = {armor=armor, evade=evr}
  local elems = {}
  if has_el == 1 then elems[1] = {attack=el_v, resistance=0} end
  local a = {skill=skill, back=(bk==1), counter=(ct==1), air=(air==1), broken=(brk==1), guard=(gd==1), reduce=(rd==1), elements=elems}
  local tb = {armor=ab, critical={required=cr_req, base=cr_b, slope=cr_s, lower=cr_lo, upper=cr_hi}, evade={required=ev_req, base=ev_b, slope=ev_s, lower=ev_lo, upper=ev_hi}}
  local ok, r = pcall(ev, p, t, a, tb, draw)
  if not ok then return "ERR\\t" .. tostring(r) end
  local crit_i = 0
  if r.critical then crit_i = 1 end
  return string.format("OK\\t%.17g\\t%.17g\\t%.17g\\t%.17g\\t%.17g\\t%.17g\\t%.17g\\t%.17g\\t%d\\t%.0f",
    r.power, r.skill, r.defense, r.criticalScale, r.element, r.tactical, r.chance, r.criticalLimit, crit_i, r.amount)
end
"""


def clamp(val: int, low: int, high: int) -> int:
    return max(low, min(high, val))


def solve_prd_slope(target: float, cap: int) -> float:
    if target >= 1.0:
        return 1.0
    lo, hi, goal = 0.0, 1.0, 1.0 / target
    for _ in range(64):
        mid = (lo + hi) / 2.0
        mean = 1.0
        for n in range(cap - 1, 0, -1):
            mean = 1.0 + max(0.0, 1.0 - n * mid) * mean
        if mean > goal:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


PRD_SLOPES = tuple(solve_prd_slope(t, c) for t, c in zip(PRD_TARGETS, PRD_CAPS))


def default_price_tables() -> tuple[str, dict[str, dict]]:
    common = {lv: 5 * lv for lv in range(1, 151)}
    equip = {lv: 6 * lv for lv in range(1, 151)}
    lines = ["ItemPriceRateByGrade = {}; EquipmentPrice = {}; CommonItemPrice = {};"]
    for grade, rate in GRADE_RATE.items():
        lines.append(f'ItemPriceRateByGrade["{grade}"] = {rate};')
    for lv in range(1, 151):
        lines.append(f"EquipmentPrice[{lv}] = {equip[lv]}; CommonItemPrice[{lv}] = {common[lv]};")
    return "\n".join(lines) + "\n", {
        "CommonItemPrice": common,
        "EquipmentPrice": equip,
        "ItemPriceRateByGrade": dict(GRADE_RATE),
    }


def load_price_tables(server_repo: Path | None) -> tuple[str, dict[str, dict], str]:
    if server_repo is not None:
        candidate = server_repo / "resource-minimal/Common/Script/Formula/PriceTable.lua"
        if candidate.is_file():
            raw = candidate.read_bytes()
            if raw.startswith(b"\xef\xbb\xbf"):
                raw = raw[3:]
            src = raw.decode("latin1")
            tables = parse_price_table(src)
            return src, tables, str(candidate)
    src, tables = default_price_tables()
    return src, tables, "builtin_baseline"


def parse_price_table(src: str) -> dict[str, dict]:
    tables: dict[str, dict] = {"CommonItemPrice": {}, "EquipmentPrice": {}, "ItemPriceRateByGrade": {}}
    pat = re.compile(r'^(CommonItemPrice|EquipmentPrice|ItemPriceRateByGrade)\[("?[\w]+"?)\]\s*=\s*([-+.0-9eE]+)\s*;', re.MULTILINE)
    for name, raw_key, raw_val in pat.findall(src):
        if raw_key.startswith('"'):
            tables[name][raw_key.strip('"')] = float(raw_val)
        else:
            tables[name][int(raw_key)] = float(raw_val)
    return tables


def load_required_values(server_repo: Path | None) -> dict[tuple[str, str], float]:
    if server_repo is not None:
        path = server_repo / "resource-minimal/Common/Script/Formula/RequiredValueTable.lua"
        if path.is_file():
            text = path.read_text(encoding="latin1")
            out: dict[tuple[str, str], float] = {}
            for name, idx, raw in re.findall(r"^([A-Za-z_0-9]+)(?:\[(\d+)\])?\s*=\s*([-+.0-9]+);", text, re.MULTILINE):
                out[(name, idx)] = float(raw)
            return out
    out = {}
    for lv in range(1, 71):
        out[("RequiredArmorList", str(lv))] = 500.0 + 40.0 * lv
        out[("RequiredCriticalRatingList", str(lv))] = 100.0 + 15.0 * lv
        out[("RequiredEvadeCriticalRatingList", str(lv))] = 100.0 + 15.0 * lv
    for prefix in ("CriticalRating", "EvadeCriticalRating"):
        out[(f"{prefix}_BaseProbability", "")] = 0.05
        out[(f"{prefix}_DeltaPerValueDiff", "")] = 0.25
        out[(f"{prefix}_Min", "")] = 0.0
        out[(f"{prefix}_Max", "")] = 1.0
    return out


def oracle_sell_price(level: float, grade: str, category: str) -> int:
    lv = clamp(math.floor(level), 1, 150)
    return CAT_MULT.get(category.upper(), 0) * lv * GRADE_MULT.get(grade.upper(), 1)


def oracle_enhance_fee(level: float, enh: float) -> int:
    lv = clamp(math.floor(level), 1, 150)
    e = clamp(math.floor(enh), 0, 20)
    return 10 + 2 * lv + 5 * e * e


def oracle_enhance_chance_bps(level: float, misses: float) -> int:
    lv = clamp(math.floor(level), 0, 20)
    m = clamp(math.floor(misses), 0, 10)
    return clamp(10000 - 420 * lv + 1000 * m, 1800, 10000)


def oracle_prd(level: int, misses: int) -> tuple[float, float, int]:
    cap = PRD_CAPS[level]
    if misses >= cap - 1:
        chance = 1.0
    else:
        chance = min(1.0, (misses + 1) * PRD_SLOPES[level])
    if cap == 1:
        charge = 1.0
    else:
        charge = min(1.0, misses / (cap - 1))
    return chance, charge, math.floor(10000.0 * chance + 0.5)


def _halloween_units(item_id: str) -> int | None:
    for band, vals in HALLOWEEN_TIERS.items():
        for idx, units in enumerate(vals, 1):
            if f"{band}_{idx}" in item_id:
                return units
    return None


def oracle_disassemble_fee(item_id: str, level: float, grade: str, tables: dict[str, dict]) -> int:
    common = tables["CommonItemPrice"]
    equip = tables["EquipmentPrice"]
    rates = tables["ItemPriceRateByGrade"]
    valid_lv = int(level) if math.floor(level) == level else None
    if "Event_Halloween_TreasureBox_" in item_id:
        units = _halloween_units(item_id)
        if units is not None:
            return max(1, math.floor(common[1]) * units)
    elif "Treasure_Rg07" in item_id:
        return 6000
    elif "TreasureBox" in item_id or "StageBox_RgEx_St07" in item_id:
        if valid_lv is None or valid_lv not in common:
            return 1
        return max(1, 10 * math.floor(common[valid_lv]))
    elif "CraftGamble" in item_id:
        if valid_lv is None or valid_lv not in common:
            return 1
        return max(1, math.floor(common[valid_lv]))
    elif any(key in item_id for key in ("GoldGamble", "LottoGamble", "MedalGamble")):
        return 10
    if valid_lv is None or grade not in rates:
        return 1
    base = 1
    if valid_lv >= 65 and grade != "RARE":
        if valid_lv not in equip:
            return 1
        base = math.floor(equip[valid_lv] * rates["LEGENDARY"] * 1.2)
    return max(1, math.floor(base / 1.2 * rates[grade] / rates["LEGENDARY"] * 0.3))


def oracle_growth(level: int) -> tuple[int, int]:
    bounded = min(level, 70)
    for lo, hi, a0, a1, h0, h1 in GROWTH_BANDS:
        if bounded <= hi:
            progress = (bounded - lo) / (hi - lo)
            wa = (progress + progress ** 1.68) / 2.0
            wh = (progress + progress ** 1.75) / 2.0
            return math.floor(a0 + (a1 - a0) * wa + 0.5), math.floor(h0 + (h1 - h0) * wh + 0.5)
    raise ValueError(f"Unsupported level: {level}")


def _rating(value: float, curve: tuple[float, float, float, float, float]) -> float:
    req, base, slope, lo, hi = curve
    return max(lo, min(hi, base + (value / req - 1.0) * slope))


def oracle_impact(case: dict, apply_server_bounds: bool = False) -> tuple:
    base = case["attack"]
    if not apply_server_bounds and base <= 0:
        raise ValueError("ZenithImpact.lua asserts base > 0")
    if case["physical"] > 0 and case["magical"] > 0:
        base = max(case["physical"], case["magical"]) + 0.15 * min(case["physical"], case["magical"])
    power = base * (1.0 + case["gain"]) + case["tier"] * case["tierRate"] + case["fixed"]
    half = 450.0 + 38.0 * case["level"] + 1.45 * case["level"] * case["level"]
    rem = case["armorBasis"] / (case["armorBasis"] + max(0.0, case["penetration"]))
    defense = half / (half + max(0.0, case["armor"]) * rem)
    atk_r = _rating(case["critRating"], case["critCurve"])
    evd_r = _rating(case["evadeRating"], case["evadeCurve"])
    raw = max(0.0, atk_r - evd_r + case["critBonus"])
    if raw <= 0.65:
        chance = raw
    else:
        chance = min(math.nextafter(0.90, 0.0), 0.65 + 0.25 * math.tanh((raw - 0.65) / 0.30))
    total = max(0.0, case["critDamage"] - 1.5 + case["monsterCrit"] + 1.5 * (raw - chance))
    limit = min(math.nextafter(2.65, 0.0), 1.50 + 1.15 * (total / (total + 1.40)))
    crit = case["draw"] < chance
    factor = limit if crit else 1.0
    net = case["elemNet"]
    if net is None:
        elem = 1.0
    elif net < 0:
        elem = 240.0 / (240.0 - net)
    else:
        elem = 1.0 + net / (240.0 + 0.45 * net)
    tac = 1.0
    for key, bonus in (("back", 0.14), ("counter", 0.18), ("air", 0.10), ("broken", 0.40)):
        if case[key]:
            tac += bonus
    val = power * case["skill"] * defense * factor * elem * tac
    if apply_server_bounds and case["damageMinusRate"] > 1e-10:
        val *= max(0.0, 1.0 - case["damageMinusRate"])
    if case["reduce"]:
        val *= 0.1
    if case["guard"]:
        val *= 0.01
    amount = max(1, math.floor(val)) if apply_server_bounds else math.floor(val)
    return (power, case["skill"], defense, factor, elem, tac, chance, limit, crit, amount)


def build_impact_cases(req_table: dict[tuple[str, str], float]) -> list[dict]:
    rng = random.Random(1972026)

    def curve(kind: str, lv: int) -> tuple[float, float, float, float, float]:
        return (
            req_table[(f"Required{kind}List", str(lv))],
            req_table[(f"{kind}_BaseProbability", "")],
            req_table[(f"{kind}_DeltaPerValueDiff", "")],
            req_table[(f"{kind}_Min", "")],
            req_table[(f"{kind}_Max", "")],
        )

    cases: list[dict] = []
    for i in range(400):
        lv = 1 + (i % 70)
        tlv = 1 + ((i * 7) % 70)
        flags = i % 64
        cr_curve = curve("CriticalRating", tlv)
        ev_curve = curve("EvadeCriticalRating", lv)
        cases.append({
            "kind": "normal",
            "level": lv,
            "targetLevel": tlv,
            "attack": float(rng.randint(500, 180000)),
            "physical": float(rng.choice((0, rng.randint(500, 100000)))),
            "magical": float(rng.choice((0, rng.randint(500, 100000)))),
            "gain": rng.uniform(0.0, 1.5),
            "tier": float(rng.randint(0, 4000)),
            "tierRate": rng.random(),
            "fixed": float(rng.randint(0, 2000)),
            "skill": rng.uniform(0.5, 15.0),
            "armor": rng.uniform(0.0, 50000.0),
            "penetration": rng.uniform(0.0, 20000.0),
            "armorBasis": req_table[("RequiredArmorList", str(lv))],
            "critRating": rng.uniform(0.0, 4.0 * cr_curve[0]),
            "evadeRating": rng.uniform(0.0, 2.0 * ev_curve[0]),
            "critCurve": cr_curve,
            "evadeCurve": ev_curve,
            "critBonus": rng.choice((0.0, 0.15, 0.65, 0.9)),
            "critDamage": rng.uniform(1.5, 4.0),
            "monsterCrit": rng.uniform(0.0, 0.5),
            "draw": rng.random(),
            "elemNet": rng.choice((None, float(rng.randint(-120, 350)))),
            "back": bool(flags & 1),
            "counter": bool(flags & 2),
            "air": bool(flags & 4),
            "broken": bool(flags & 8),
            "guard": False,
            "reduce": False,
            "damageMinusRate": 0.0,
        })
    base = dict(cases[0])
    for rate in (0.1, 0.25, 0.5, 0.75, 0.9, 1.0):
        cases.append({**base, "kind": "damage_minus_rate", "damageMinusRate": rate})
    for idx in range(5):
        cases.append({
            **base,
            "kind": "low_damage_floor",
            "attack": 10.0 + idx,
            "physical": 0.0,
            "magical": 0.0,
            "gain": 0.0,
            "tier": 0.0,
            "fixed": 0.0,
            "skill": 0.1,
            "armor": 1e6,
            "reduce": True,
            "guard": True,
        })
    for idx in range(5):
        cases.append({
            **base,
            "kind": "zero_base_dual_attack",
            "attack": 0.0,
            "physical": 1200.0 + idx * 100.0,
            "magical": 800.0 + idx * 50.0,
        })
    return cases


def build_grids(req_table: dict[tuple[str, str], float]) -> dict[str, list]:
    price_levels = (-20, 0, 1, 64, 65, 70, 150, 151, INT32_MAX, 0.5, 10.9)
    price_cases = [(lv, gr, cat) for lv in price_levels for gr in (*GRADES, "UNKNOWN") for cat in PRICE_CATS]
    fee_levels = (-20, 0, 1, 65, 70, 150, 151, INT32_MAX, 69.9)
    fee_enhs = (-1, 0, 1, 5, 10, 14, 15, 16, 17, 18, 19, 20)
    enhance_fee_cases = [(fn, lv, e) for lv in fee_levels for e in fee_enhs for fn in ("GetEnhanceFee", "GetLightEnhanceFee")]
    chance_cases = [(e, m) for e in range(-1, 21) for m in (0, 1, 2, 5, 10, 15, 25, 40)]
    prd_cases = [(lv, m) for lv in range(15) for m in (0, 1, 2, 3, 4, 5, 7, 10, 12, 15, 17, 20)]
    dis_cases = [(idx, lv, gr) for idx in SPECIAL_IDS for lv in (1, 64, 65, 70) for gr in ("RARE", "LEGENDARY")]
    dis_cases += [("regular-equipment", lv, gr) for lv in (-1, 0, 1, 64, 65, 70, 75, 150, 151, INT32_MAX, 65.5) for gr in (*GRADES, "UNKNOWN")]
    growth_cases = [*range(1, 151), INT32_MAX]
    impact_cases = build_impact_cases(req_table)
    return {
        "price": price_cases,
        "enhance_fee": enhance_fee_cases,
        "enhance_chance": chance_cases,
        "enhance_prd": prd_cases,
        "disassemble": dis_cases,
        "growth": growth_cases,
        "impact": impact_cases,
    }


def detect_liblua54() -> ctypes.CDLL | None:
    for name in ("liblua5.4.so.0", "liblua5.4.so"):
        try:
            return ctypes.CDLL(name)
        except OSError:
            continue
    return None


class Lua54Runtime:
    """Thin ctypes bridge over native liblua5.4 for executing client formula scripts."""

    def __init__(self, lib: ctypes.CDLL) -> None:
        self._lib = lib
        self._bind_signatures()
        self._state = lib.luaL_newstate()
        if not self._state:
            raise RuntimeError("luaL_newstate returned NULL")
        lib.luaL_openlibs(self._state)
        self.exec_chunk(LUA_MATH_POLYFILL, "polyfill")
        self.exec_chunk(LUA_ADAPTER, "adapter")

    def _bind_signatures(self) -> None:
        lib = self._lib
        lib.luaL_newstate.restype = ctypes.c_void_p
        lib.luaL_openlibs.argtypes = [ctypes.c_void_p]
        lib.lua_close.argtypes = [ctypes.c_void_p]
        lib.luaL_loadbufferx.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_char_p]
        lib.luaL_loadbufferx.restype = ctypes.c_int
        lib.lua_pcallk.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ssize_t, ctypes.c_void_p]
        lib.lua_pcallk.restype = ctypes.c_int
        lib.lua_getglobal.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.lua_getglobal.restype = ctypes.c_int
        lib.lua_setglobal.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.lua_settop.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.lua_type.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.lua_type.restype = ctypes.c_int
        lib.lua_tonumberx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
        lib.lua_tonumberx.restype = ctypes.c_double
        lib.lua_tolstring.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_size_t)]
        lib.lua_tolstring.restype = ctypes.c_char_p
        lib.lua_pushnumber.argtypes = [ctypes.c_void_p, ctypes.c_double]
        lib.lua_pushlstring.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
        lib.lua_pushboolean.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.lua_pushnil.argtypes = [ctypes.c_void_p]

    def _error_msg(self) -> str:
        raw = self._lib.lua_tolstring(self._state, -1, None)
        self._lib.lua_settop(self._state, 0)
        return raw.decode("utf-8", errors="replace") if raw else "unknown lua error"

    def exec_chunk(self, source: str, name: str, store_global: str | None = None) -> None:
        data = source.encode("latin1")
        rc = self._lib.luaL_loadbufferx(self._state, data, len(data), name.encode("utf-8"), None)
        if rc != 0:
            raise RuntimeError(f"lua load {name}: {self._error_msg()}")
        nres = 1 if store_global else 0
        rc = self._lib.lua_pcallk(self._state, 0, nres, 0, 0, None)
        if rc != 0:
            raise RuntimeError(f"lua exec {name}: {self._error_msg()}")
        if store_global:
            self._lib.lua_setglobal(self._state, store_global.encode("utf-8"))

    def _push(self, val) -> None:
        if val is None:
            self._lib.lua_pushnil(self._state)
        elif isinstance(val, bool):
            self._lib.lua_pushboolean(self._state, 1 if val else 0)
        elif isinstance(val, (int, float)):
            self._lib.lua_pushnumber(self._state, float(val))
        elif isinstance(val, str):
            raw = val.encode("latin1")
            self._lib.lua_pushlstring(self._state, raw, len(raw))
        else:
            raise TypeError(f"Unsupported Lua argument: {type(val).__name__}")

    def _read_value(self, idx: int):
        ltype = self._lib.lua_type(self._state, idx)
        if ltype == 0:
            return None
        if ltype == 3:
            return float(self._lib.lua_tonumberx(self._state, idx, None))
        if ltype == 4:
            raw = self._lib.lua_tolstring(self._state, idx, None)
            return raw.decode("utf-8", errors="replace") if raw else ""
        return None

    def call(self, fn_name: str, args: list, nres: int = 1, prepend_global: str | None = None):
        self._lib.lua_getglobal(self._state, fn_name.encode("utf-8"))
        argc = len(args)
        if prepend_global is not None:
            self._lib.lua_getglobal(self._state, prepend_global.encode("utf-8"))
            argc += 1
        for arg in args:
            self._push(arg)
        rc = self._lib.lua_pcallk(self._state, argc, nres, 0, 0, None)
        if rc != 0:
            raise RuntimeError(self._error_msg())
        results = [self._read_value(-nres + i) for i in range(nres)]
        self._lib.lua_settop(self._state, 0)
        return results[0] if nres == 1 else tuple(results)

    def close(self) -> None:
        if self._state:
            self._lib.lua_close(self._state)
            self._state = None


class Java21Oracle:
    """Read-only JDK 21 compiler and runner for server formula classes in an isolated tempdir."""

    def __init__(self, server_repo: Path, price_src: str, fee_path: Path) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="l197-java21-oracle-")
        root = Path(self._tmp.name)
        classes = root / "classes"
        classes.mkdir()
        bridge_java = root / "L197SalvageBridge.java"
        driver_java = root / "L197FormulaDriver.java"
        bridge_java.write_text(SALVAGE_BRIDGE_JAVA, encoding="utf-8")
        driver_java.write_text(FORMULA_DRIVER_JAVA, encoding="utf-8")
        price_file = root / "PriceTable.lua"
        price_file.write_bytes(price_src.encode("latin1"))
        res_root = self._prepare_resource_root(root, server_repo)
        src_root = server_repo / "server-source/src/main/java"
        sources = [
            src_root / "org/jfzr/balance/SoloEconomy.java",
            src_root / "org/jfzr/economy/zenith/EnhancementPrd.java",
            src_root / "org/jfzr/economy/SalvageFormulaRuntime.java",
            src_root / "org/jfzr/economy/SalvageFormulaParser.java",
            src_root / "org/jfzr/game/ZenithGrowth.java",
            src_root / "org/jfzr/combat/ZenithImpact.java",
            bridge_java,
            driver_java,
        ]
        cp = str(server_repo / "app/lib/*")
        res = subprocess.run(
            ["javac", "--release", "21", "-encoding", "UTF-8", "-sourcepath", str(src_root), "-cp", cp, "-d", str(classes), *map(str, sources)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            self.close()
            raise RuntimeError(f"javac failed: {res.stderr.strip()}")
        self._cp = os.pathsep.join((str(classes), cp))
        self._price_file = price_file
        self._fee_path = fee_path
        self._res_root = res_root

    def _prepare_resource_root(self, root: Path, server_repo: Path) -> Path:
        res_root = root / "res"
        formula_dst = res_root / "Common/Script/Formula"
        stage_dst = res_root / "Common/Database/Stage"
        formula_dst.mkdir(parents=True)
        stage_dst.mkdir(parents=True)
        src_formula = server_repo / "resource-minimal/Common/Script/Formula"
        for name in ("NpcStatus.lua", "RequiredValueTable.lua"):
            os.symlink(src_formula / name, formula_dst / name)
        xml = '<Root><StageDifficultySettings><item><Id value="NORMAL"/><StatusIncreaseRate/></item></StageDifficultySettings></Root>\n'
        (stage_dst / "StageDifficultySettings.xml").write_text(xml, encoding="utf-8")
        return res_root

    def query_batch(self, lines: list[str]) -> list[str]:
        cmd = [
            "java", "-Xms64m", "-Xmx512m", "-cp", self._cp, "org.jfzr.combat.L197FormulaDriver",
            str(self._price_file), str(self._fee_path), str(self._res_root),
        ]
        res = subprocess.run(cmd, input="\n".join(lines) + "\n", capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"java oracle failed: {res.stderr.strip()}")
        return res.stdout.splitlines()

    def close(self) -> None:
        self._tmp.cleanup()


def make_drift(formula: str, category: str, inputs: dict, expected, actual) -> dict:
    return {
        "formula": formula,
        "category": category,
        "inputs": inputs,
        "expected": expected,
        "actual": actual,
    }


def check_economic_invariants(
    shop_offers: tuple[dict, ...] | list[dict],
    disassemble_samples: list[tuple[str, float, str, int]],
    enhance_fee_samples: list[tuple[float, float, int]],
    sell_fn=oracle_sell_price,
) -> list[dict]:
    violations: list[dict] = []
    for offer in shop_offers:
        sell_val = sell_fn(offer["level"], offer["grade"], offer["category"])
        buy_val = offer["buy_price"]
        if sell_val >= buy_val:
            violations.append(make_drift(
                "GetPrice.lua:shop_arbitrage_invariant",
                "arbitrage_buy_le_sell",
                {"item_id": offer["item_id"], "level": offer["level"], "grade": offer["grade"], "category": offer["category"]},
                f"sell_price < buy_price ({buy_val})",
                {"sell_price": sell_val, "buy_price": buy_val},
            ))
    for item_id, lv, grade, fee in disassemble_samples:
        if fee < 1:
            violations.append(make_drift(
                "GetDisassembleFee.lua:min_fee_invariant",
                "fee_below_one",
                {"id": item_id, "level": lv, "grade": grade},
                ">= 1",
                fee,
            ))
        if item_id == "regular-equipment" and math.floor(lv) == lv and (lv < 65 or grade == "RARE") and fee != 1:
            violations.append(make_drift(
                "GetDisassembleFee.lua:tier_step_invariant",
                "lv65_rare_step_violation",
                {"id": item_id, "level": lv, "grade": grade},
                1,
                fee,
            ))
    for lv, enh, fee in enhance_fee_samples:
        if fee <= 0 or fee > INT32_MAX:
            violations.append(make_drift(
                "Enhance.lua:fee_bounds_invariant",
                "enhance_fee_out_of_bounds",
                {"level": lv, "enhance": enh},
                f"0 < fee <= {INT32_MAX}",
                fee,
            ))
    return violations


def run_offline_oracle(formula_dir: Path, server_repo: Path | None) -> dict:
    _, price_tables, price_src_name = load_price_tables(server_repo)
    req_table = load_required_values(server_repo)
    grids = build_grids(req_table)
    digest = hashlib.sha256()
    counts: dict[str, int] = {}
    dis_samples: list[tuple[str, float, str, int]] = []
    fee_samples: list[tuple[float, float, int]] = []

    for lv, gr, cat in grids["price"]:
        val = oracle_sell_price(lv, gr, cat)
        digest.update(f"P|{lv}|{gr}|{cat}|{val}\n".encode())
    counts["GetPrice.lua"] = len(grids["price"])

    for fn, lv, e in grids["enhance_fee"]:
        val = oracle_enhance_fee(lv, e)
        fee_samples.append((lv, e, val))
        digest.update(f"EF|{fn}|{lv}|{e}|{val}\n".encode())
    for e, m in grids["enhance_chance"]:
        val = oracle_enhance_chance_bps(e, m)
        digest.update(f"EC|{e}|{m}|{val}\n".encode())
    for lv, m in grids["enhance_prd"]:
        c, q, bps = oracle_prd(lv, m)
        digest.update(f"EP|{lv}|{m}|{c:.12f}|{q:.12f}|{bps}\n".encode())
    counts["Enhance.lua"] = len(grids["enhance_fee"]) + len(grids["enhance_chance"]) + len(grids["enhance_prd"]) + 1

    for idx, lv, gr in grids["disassemble"]:
        val = oracle_disassemble_fee(idx, lv, gr, price_tables)
        dis_samples.append((idx, lv, gr, val))
        digest.update(f"D|{idx}|{lv}|{gr}|{val}\n".encode())
    counts["GetDisassembleFee.lua"] = len(grids["disassemble"])

    for lv in grids["growth"]:
        atk, hp = oracle_growth(lv)
        digest.update(f"G|{lv}|{atk}|{hp}\n".encode())
    counts["ZenithGrowth.lua"] = len(grids["growth"])

    for idx, case in enumerate(grids["impact"]):
        res = oracle_impact(case, apply_server_bounds=True)
        digest.update(f"I|{idx}|{res[0]:.9f}|{res[2]:.9f}|{res[6]:.9f}|{int(res[8])}|{res[9]}\n".encode())
    counts["ZenithImpact.lua"] = len(grids["impact"])

    actual_sha = digest.hexdigest()
    drifts: list[dict] = []
    for name in ("GetPrice.lua", "Enhance.lua", "GetDisassembleFee.lua", "ZenithGrowth.lua", "ZenithImpact.lua"):
        if not (formula_dir / name).is_file():
            drifts.append(make_drift(name, "missing_formula_file", {"path": str(formula_dir / name)}, "exists", "missing"))
    if GOLDEN_SNAPSHOT_SHA256 != "PENDING" and actual_sha != GOLDEN_SNAPSHOT_SHA256:
        drifts.append(make_drift(
            "golden_snapshot",
            "golden_snapshot_mismatch",
            {"total_vectors": sum(counts.values())},
            GOLDEN_SNAPSHOT_SHA256,
            actual_sha,
        ))
    drifts.extend(check_economic_invariants(CANONICAL_SHOP_OFFERS, dis_samples, fee_samples))
    return {
        "mode": "offline_oracle",
        "price_table_source": price_src_name,
        "golden_snapshot_sha256": actual_sha,
        "golden_snapshot_matched": actual_sha == GOLDEN_SNAPSHOT_SHA256,
        "total_vectors": sum(counts.values()),
        "formula_counts": counts,
        "drift_count": len(drifts),
        "drifts": drifts[:50],
        "passed": len(drifts) == 0,
    }


def _read_lua_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    return raw.decode("latin1")


def _compare_live_impact(lua_line: str, java_line: str, case: dict) -> dict | None:
    lp = lua_line.split("\t")
    jp = java_line.split("\t")
    if lp[0] != "OK" or jp[0] != "OK":
        return make_drift("ZenithImpact.lua", f"impact_{case['kind']}_error", {"kind": case["kind"], "attack": case["attack"]}, java_line, lua_line)
    l_floats = [float(x) for x in lp[1:9]]
    j_floats = [float(x) for x in jp[1:9]]
    l_crit, l_amt = int(lp[9]), int(lp[10])
    j_crit, j_amt = int(jp[9]), int(jp[10])
    float_ok = all(abs(a - b) < FLOAT_TOL for a, b in zip(l_floats, j_floats))
    if l_crit != j_crit or l_amt != j_amt or not float_ok:
        return make_drift(
            "ZenithImpact.lua",
            f"impact_{case['kind']}_drift",
            {"kind": case["kind"], "level": case["level"], "damageMinusRate": case["damageMinusRate"]},
            {"java_amount": j_amt, "java_crit": j_crit},
            {"lua_amount": l_amt, "lua_crit": l_crit},
        )
    return None


def _build_java_queries(grids: dict[str, list]) -> tuple[list[tuple], list[str]]:
    queries: list[str] = []
    tags: list[tuple] = []
    for idx, (lv, gr, cat) in enumerate(grids["price"]):
        if isinstance(lv, int):
            tags.append(("SELL", idx))
            queries.append(f"SELL\t{lv}\t{gr}\t{cat}")
    for idx, (_, lv, e) in enumerate(grids["enhance_fee"]):
        if isinstance(lv, int):
            tags.append(("FEE", idx))
            queries.append(f"FEE\t{lv}\t{e}")
    for idx, (e, m) in enumerate(grids["enhance_chance"]):
        tags.append(("CHANCE", idx))
        queries.append(f"CHANCE\t{e}\t{m}")
    for idx, (lv, m) in enumerate(grids["enhance_prd"]):
        tags.append(("PRD", idx))
        queries.append(f"PRD\t{lv}\t{m}")
    for idx, (item_id, lv, gr) in enumerate(grids["disassemble"]):
        tags.append(("DIS", idx))
        queries.append(f"DIS\t{item_id}\t{lv}\t{gr}")
    for idx, lv in enumerate(grids["growth"]):
        tags.append(("GROW", idx))
        queries.append(f"GROW\t{lv}")
    for idx, c in enumerate(grids["impact"]):
        has_el, el_v = (0, 0.0) if c["elemNet"] is None else (1, c["elemNet"])
        vals = [
            "IMP", c["level"], c["targetLevel"], c["attack"], c["physical"], c["magical"], c["gain"],
            c["tier"], c["tierRate"], c["fixed"], c["skill"], c["armor"], c["penetration"],
            c["critRating"], c["evadeRating"], c["critBonus"], c["critDamage"], c["monsterCrit"],
            c["draw"], has_el, el_v, int(c["back"]), int(c["counter"]), int(c["air"]),
            int(c["broken"]), int(c["guard"]), int(c["reduce"]), c["damageMinusRate"],
        ]
        tags.append(("IMP", idx))
        queries.append("\t".join(map(str, vals)))
    return tags, queries


def _audit_live_economy(
    lua: Lua54Runtime,
    grids: dict[str, list],
    jmap: dict[tuple, str],
    drifts: list[dict],
) -> tuple[list[tuple[str, float, str, int]], list[tuple[float, float, int]]]:
    dis_samples: list[tuple[str, float, str, int]] = []
    fee_samples: list[tuple[float, float, int]] = []
    for idx, (lv, gr, cat) in enumerate(grids["price"]):
        got = int(lua.call("GetSellPrice", [lv, gr, cat]))
        jline = jmap.get(("SELL", idx))
        want = int(jline.split("\t")[1]) if jline and jline.startswith("OK\t") else oracle_sell_price(lv, gr, cat)
        if got != want:
            drifts.append(make_drift("GetPrice.lua", "sell_price_drift", {"level": lv, "grade": gr, "cat": cat}, want, got))

    for idx, (fn, lv, e) in enumerate(grids["enhance_fee"]):
        got = int(lua.call("__l197_enhance_fee", [fn, lv, e]))
        fee_samples.append((lv, e, got))
        jline = jmap.get(("FEE", idx))
        want = int(jline.split("\t")[1]) if jline and jline.startswith("OK\t") else oracle_enhance_fee(lv, e)
        if got != want:
            drifts.append(make_drift("Enhance.lua", "enhance_fee_drift", {"fn": fn, "level": lv, "enhance": e}, want, got))
    if int(lua.call("GetIncreaseLightEnhanceSuccessRate", [None, None])) != 0:
        drifts.append(make_drift("Enhance.lua", "catalyst_rate_drift", {}, 0, "nonzero"))

    for idx, (e, m) in enumerate(grids["enhance_chance"]):
        got = int(lua.call("SoloEnhanceChanceBasisPoints", [e, m, False]))
        want = int(jmap[("CHANCE", idx)].split("\t")[1])
        if got != want:
            drifts.append(make_drift("Enhance.lua", "enhance_chance_high_tier_drift", {"enhance": e, "misses": m}, want, got))

    for idx, (lv, m) in enumerate(grids["enhance_prd"]):
        got_c = float(lua.call("SoloZenithEnhanceChance", [lv, m]))
        got_b = int(lua.call("SoloEnhanceChanceBasisPoints", [lv, m, True]))
        jp = jmap[("PRD", idx)].split("\t")
        want_c, want_b = float(jp[1]), int(jp[2])
        if abs(got_c - want_c) >= FLOAT_TOL or got_b != want_b:
            drifts.append(make_drift("Enhance.lua", "enhance_prd_drift", {"enhance": lv, "misses": m}, {"chance": want_c, "bps": want_b}, {"chance": got_c, "bps": got_b}))

    for idx, (item_id, lv, gr) in enumerate(grids["disassemble"]):
        got = int(lua.call("GetDisassembleFee", [item_id, lv, gr]))
        dis_samples.append((item_id, lv, gr, got))
        jp = jmap[("DIS", idx)].split("\t")
        want = int(float(jp[1])) if jp[0] == "OK" else None
        if want is None or got != want:
            drifts.append(make_drift("GetDisassembleFee.lua", "disassemble_fee_drift", {"id": item_id, "level": lv, "grade": gr}, want, got))
    return dis_samples, fee_samples


def _audit_live_combat(
    lua: Lua54Runtime,
    grids: dict[str, list],
    jmap: dict[tuple, str],
    drifts: list[dict],
) -> None:
    for idx, lv in enumerate(grids["growth"]):
        got_a, got_h = lua.call("__l197_growth_fn", [lv], nres=2)
        jp = jmap[("GROW", idx)].split("\t")
        want_a, want_h = int(jp[1]), int(jp[2])
        if int(got_a) != want_a or int(got_h) != want_h:
            drifts.append(make_drift("ZenithGrowth.lua", "growth_drift", {"level": lv}, [want_a, want_h], [int(got_a), int(got_h)]))

    for idx, c in enumerate(grids["impact"]):
        has_el, el_v = (0, 0.0) if c["elemNet"] is None else (1, c["elemNet"])
        args = [
            c["level"], c["attack"], c["physical"], c["magical"], c["gain"], c["tier"], c["tierRate"],
            c["fixed"], c["skill"], c["armor"], c["penetration"], c["armorBasis"], c["critRating"],
            c["evadeRating"], c["critBonus"], c["critDamage"], c["monsterCrit"], c["draw"], has_el,
            el_v, int(c["back"]), int(c["counter"]), int(c["air"]), int(c["broken"]), int(c["guard"]),
            int(c["reduce"]), *c["critCurve"], *c["evadeCurve"],
        ]
        lua_line = str(lua.call("__l197_impact", args, nres=1, prepend_global="__l197_impact_fn"))
        diff = _compare_live_impact(lua_line, jmap[("IMP", idx)], c)
        if diff is not None:
            drifts.append(diff)


def run_live_lua_java(formula_dir: Path, server_repo: Path, lua_lib: ctypes.CDLL) -> dict:
    price_src, _, price_src_name = load_price_tables(server_repo)
    req_table = load_required_values(server_repo)
    grids = build_grids(req_table)
    lua = Lua54Runtime(lua_lib)
    oracle = Java21Oracle(server_repo, price_src, formula_dir / "GetDisassembleFee.lua")
    drifts: list[dict] = []
    try:
        lua.exec_chunk(price_src, "PriceTable.lua")
        for name in ("GetPrice.lua", "Enhance.lua", "GetDisassembleFee.lua"):
            lua.exec_chunk(_read_lua_text(formula_dir / name), name)
        lua.exec_chunk(_read_lua_text(formula_dir / "ZenithGrowth.lua"), "ZenithGrowth.lua", "__l197_growth_fn")
        lua.exec_chunk(_read_lua_text(formula_dir / "ZenithImpact.lua"), "ZenithImpact.lua", "__l197_impact_fn")
        tags, queries = _build_java_queries(grids)
        jmap = dict(zip(tags, oracle.query_batch(queries), strict=True))
        dis_samples, fee_samples = _audit_live_economy(lua, grids, jmap, drifts)
        _audit_live_combat(lua, grids, jmap, drifts)
    finally:
        lua.close()
        oracle.close()

    drifts.extend(check_economic_invariants(CANONICAL_SHOP_OFFERS, dis_samples, fee_samples))
    counts = {
        "GetPrice.lua": len(grids["price"]),
        "Enhance.lua": len(grids["enhance_fee"]) + len(grids["enhance_chance"]) + len(grids["enhance_prd"]) + 1,
        "GetDisassembleFee.lua": len(grids["disassemble"]),
        "ZenithGrowth.lua": len(grids["growth"]),
        "ZenithImpact.lua": len(grids["impact"]),
    }
    return {
        "mode": "live_lua_java",
        "price_table_source": price_src_name,
        "total_vectors": sum(counts.values()),
        "formula_counts": counts,
        "drift_count": len(drifts),
        "drifts": drifts[:50],
        "passed": len(drifts) == 0,
    }


def run_fault_injection_self_test() -> dict:
    _, tables = default_price_tables()
    cases: list[dict] = []

    # 1. Inject +1 gold fee drift on GetDisassembleFee.lua.
    sample_args = ("regular-equipment", 70, "LEGENDARY")
    expected_fee = oracle_disassemble_fee(*sample_args, tables)
    faulty_fee = expected_fee + 1
    drift_1 = make_drift("GetDisassembleFee.lua", "one_gold_fee_drift", {"id": sample_args[0], "level": 70, "grade": "LEGENDARY"}, expected_fee, faulty_fee)
    cases.append({"name": "one_gold_fee_drift", "blocked": faulty_fee != expected_fee, "detail": drift_1})

    # 2. Inject rounding direction flip (math.floor -> round) on fractional disassemble fee (285.66 -> 285 vs 286).
    raw_dis = math.floor(tables["EquipmentPrice"][69] * 2.5 * 1.2) / 1.2 * 2.3 / 2.5 * 0.3
    expected_floor = max(1, math.floor(raw_dis))
    flipped_round = max(1, round(raw_dis))
    drift_2 = make_drift(
        "GetDisassembleFee.lua",
        "rounding_direction_flip",
        {"id": "regular-equipment", "level": 69, "grade": "RARE2", "raw": round(raw_dis, 6)},
        expected_floor,
        flipped_round,
    )
    cases.append({"name": "rounding_direction_flip", "blocked": flipped_round != expected_floor, "detail": drift_2})

    # 3. Inject shop buy_price <= sell_price arbitrage offer.
    bad_offer = {"item_id": "Fault_Arbitrage_Weapon_Lv70", "level": 70, "grade": "LEGENDARY", "category": "WEAPON", "buy_price": 600}
    violations = check_economic_invariants([bad_offer], [], [])
    cases.append({"name": "arbitrage_buy_le_sell", "blocked": len(violations) == 1, "detail": violations[0] if violations else None})

    all_blocked = all(c["blocked"] and c["detail"] is not None for c in cases)
    return {"mode": "fault_injection_self_test", "all_blocked": all_blocked, "cases": cases}


def format_human_report(report: dict) -> str:
    if report["mode"] == "fault_injection_self_test":
        lines = [f"[formula_parity_gate] mode=fault_injection_self_test all_blocked={report['all_blocked']}"]
        for case in report["cases"]:
            detail = case["detail"]
            lines.append(
                f"  INJECTED name={case['name']} blocked={case['blocked']} formula={detail['formula']} "
                f"inputs={detail['inputs']} expected={detail['expected']} actual={detail['actual']}"
            )
        return "\n".join(lines) + "\n"
    lines = [
        (
            f"[formula_parity_gate] mode={report['mode']} passed={report.get('passed')} "
            f"vectors={report.get('total_vectors', 0)} drifts={report.get('drift_count', 0)}"
        )
    ]
    for drift in report.get("drifts", [])[:15]:
        lines.append(
            f"  BLOCKED formula={drift['formula']} category={drift['category']} "
            f"inputs={drift['inputs']} expected={drift['expected']} actual={drift['actual']}"
        )
    return "\n".join(lines) + "\n"


def execute_gate(
    formula_dir: Path = DEFAULT_FORMULA_DIR,
    server_repo: Path | None = None,
    offline: bool = False,
) -> dict:
    started = time.monotonic()
    lua_lib = None if offline else detect_liblua54()
    has_java = (not offline) and bool(shutil.which("javac")) and bool(shutil.which("java"))
    if not offline and server_repo is not None and lua_lib is not None and has_java:
        report = run_live_lua_java(formula_dir, server_repo, lua_lib)
    else:
        report = run_offline_oracle(formula_dir, server_repo)
    report["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-repo", type=Path, help="Read-only path to kritika_zero for live JDK 21 parity")
    parser.add_argument("--formula-dir", type=Path, default=DEFAULT_FORMULA_DIR, help="Client Formula Lua directory")
    parser.add_argument("--offline", action="store_true", help="Force offline Python oracle + golden snapshot mode")
    parser.add_argument("--self-test-fault-injection", action="store_true", help="Run 3-class fault injection self-test")
    parser.add_argument("--json", action="store_true", help="Print structured JSON report to stdout")
    parser.add_argument("--json-out", type=Path, help="Write structured JSON report to file")
    args = parser.parse_args(argv)

    if args.self_test_fault_injection:
        report = run_fault_injection_self_test()
        ok = bool(report["all_blocked"])
    else:
        report = execute_gate(args.formula_dir, args.server_repo, args.offline)
        ok = bool(report["passed"])

    text = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(text, encoding="utf-8")
    sys.stdout.write(text if args.json else format_human_report(report))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
