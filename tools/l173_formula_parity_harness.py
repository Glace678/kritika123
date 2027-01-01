#!/usr/bin/env python3
# 【模块职责】统一 L173 五份核心 Lua 公式万级对表门禁，集成 liblua5.4 实跑、formula_subset 交叉与离线/JDK21 双模神谕。
# 【上游入口与下游输出】命令行独立运行，默认离线校验，--server-repo 实时编译服务端 Java 并核验 6 项哈希；输出 JSON 汇总。
# 【线程模型与不变量】单进程串行执行，Lua 状态与临时 .class 严格隔离于 TemporaryDirectory 并自动清理，只读仓库资产。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅修改本主入口文件，不越锁改动其他门禁或公式；修改后验证离线与 --server-repo 双模式。
"""Unified L173 regression gate for all 5 core Lua formulas (>=14,119 vectors).

Covers GetPrice.lua, Enhance.lua, GetDisassembleFee.lua, ZenithGrowth.lua, and
ZenithImpact.lua using real liblua5.4.so.0 (via ctypes, with fallback to
formula_subset.py / l173_lua_runtime.py), cross-checks formula_subset.py
compatibility, syncs both SoloEconomy and EnhanceService +15..+19 high-tier PRD
curves, and optionally compiles live JDK 21 server oracles via --server-repo.
"""

from __future__ import annotations

import argparse
import ctypes as C
import hashlib
import json
import math
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import time

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
DEFAULT_FORMULA_DIR = REPO_ROOT / "Resource/Common/Script/Formula"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))
from formula_subset import Program  # noqa: E402

GRADES = ("LOW", "MIDDLE", "HIGH", "RARE", "RARE1", "RARE2", "RARE3", "LEGENDARY", "MYTH", "HEAVEN")
GRADE_MULT = dict(zip(GRADES, (1, 2, 3, 4, 4, 4, 4, 5, 6, 7)))
GRADE_RATE = dict(zip(GRADES, (1.0, 1.2, 1.5, 2.0, 2.1, 2.3, 2.5, 2.5, 2.5, 2.5)))
CATEGORIES = ("COMMON", "CONSUME", "MATERIAL", "EQUIPMENT", "WEAPON", "ARMOR", "ACCESSORY", "", "OTHER")
CAT_MULT = {"COMMON": 1, "CONSUME": 1, "MATERIAL": 1, "EQUIPMENT": 2, "WEAPON": 2, "ARMOR": 2, "ACCESSORY": 2}
PRD_TARGETS = (1.0, 0.96, 0.92, 0.88, 0.84, 0.80, 0.75, 0.55, 0.46, 0.38, 0.30, 0.22, 0.15, 0.11, 0.08)
PRD_CAPS = (1, 2, 2, 2, 2, 2, 2, 3, 4, 4, 5, 7, 10, 13, 18)
SOLO_HIGH_TIER_TARGETS = (0.065, 0.055, 0.045, 0.035, 0.025)
SOLO_HIGH_TIER_CAPS = (22, 26, 32, 41, 58)
SERVICE_HIGH_TIER_TARGETS = (0.030, 0.025, 0.020, 0.017, 0.015)
SERVICE_HIGH_TIER_CAPS = (48, 58, 72, 85, 96)
GROWTH_BANDS = (
    (1, 15, 85, 310, 1200, 4500),
    (16, 35, 350, 1280, 5000, 16500),
    (36, 55, 1400, 3950, 18000, 48000),
    (56, 65, 4200, 8200, 52000, 96000),
    (66, 70, 8800, 14500, 105000, 168000),
)
SERVER_HASH_FILES = (
    "balance/SoloEconomy",
    "balance/EnhanceService",
    "game/TownShopSync",
    "economy/SalvageFormulas",
    "economy/DisassembleService",
    "combat/DamageFormulaEngine",
)
HALLOWEEN_TIERS = {
    "15": (290, 414, 592, 846, 1208),
    "30": (580, 828, 1182, 1690, 2414),
    "40": (772, 1104, 1576, 2252, 3218),
    "50": (966, 1380, 1970, 2816, 4022),
    "60": (2318, 3312, 4730, 6756, 9652),
}
FIXED_FALLBACK_SPECIALS = (
    "Event_Halloween_TreasureBox_unknown",
    "Treasure_Rg07",
    "GoldGamble",
    "LottoGamble",
    "MedalGamble",
)
LEVEL_SCALED_SPECIALS = ("TreasureBox", "StageBox_RgEx_St07", "CraftGamble")
INT32_MIN, INT32_MAX = -2147483648, 2147483647
NAN, PINF, NINF = float("nan"), float("inf"), float("-inf")
TABLE_SENTINEL = ("__LUA_TABLE__",)
LUA_TNIL, LUA_TBOOLEAN, LUA_TNUMBER = 0, 1, 3

LUA_ENHANCE_HELPER = """
function __l173_fee(fn_name, lv, enh)
    local item = {
        GetLevel = function() return lv end,
        GetEnhanceLevel = function() return enh end,
    }
    return _G[fn_name](item)
end
"""

LUA_IMPACT_HELPER = """
if not math.tanh then
    math.tanh = function(x)
        local e = math.exp(2 * x)
        return (e - 1) / (e + 1)
    end
end
function __l173_eval_impact(
    lv, atk, phys, mag, gain, tier, tierRate, fixed, skill, armor, pen, basis,
    critR, evadeR, critBonus, critDmg, monCrit, draw, hasEl, elVal,
    back, counter, air, broken, guard, reduce, dmgMinus
)
    local p = {
        level = lv, attack = atk, physical = phys, magical = mag, gain = gain,
        tier = tier, tierRate = tierRate, fixed = fixed, penetration = pen,
        critical = critR, criticalBonus = critBonus, criticalDamage = critDmg,
        monsterCritical = monCrit,
    }
    local t = { armor = armor, evade = evadeR, damageMinusRate = dmgMinus }
    local elems = {}
    if hasEl == 1 then
        elems[1] = { attack = elVal, resistance = 0 }
    end
    local a = {
        skill = skill, back = back == 1, counter = counter == 1, air = air == 1,
        broken = broken == 1, guard = guard == 1, reduce = reduce == 1, elements = elems,
    }
    local tb = {
        armor = basis,
        critical = { required = 1, base = 0, slope = 1, lower = 0, upper = 10 },
        evade = { required = 1, base = 0, slope = 1, lower = 0, upper = 10 },
    }
    local r = __l173_impact_fn(p, t, a, tb, draw)
    return r.power, r.skill, r.defense, r.criticalScale, r.element,
           r.tactical, r.chance, r.criticalLimit, r.critical and 1 or 0, r.amount
end
"""

JAVA_DRIVER = r"""package org.jfzr.economy;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import org.jfzr.balance.SoloEconomy;
import org.jfzr.economy.zenith.EnhancementPrd;
import org.jfzr.game.ZenithGrowth;

public final class L173OracleDriver {
  private static final double[] SVC_TARGETS = {0.030, 0.025, 0.020, 0.017, 0.015};
  private static final int[] SVC_CAPS = {48, 58, 72, 85, 96};
  private static final EnhancementPrd.Profile[] SVC_HIGH = buildServiceHigh();
  private static Map<String, SalvageFormulaRuntime.Fn> fns;
  private static Map<String, Object> globals;

  private static EnhancementPrd.Profile[] buildServiceHigh() {
    var out = new EnhancementPrd.Profile[SVC_TARGETS.length];
    for (int i = 0; i < SVC_TARGETS.length; i++) {
      out[i] = new EnhancementPrd.Profile(
          SVC_TARGETS[i], SVC_CAPS[i], EnhancementPrd.solve(SVC_TARGETS[i], SVC_CAPS[i]));
    }
    return out;
  }

  private static void initSalvage(Path pricePath, Path feePath) throws Exception {
    Map<String, SalvageFormulaRuntime.Fn> defs = new HashMap<>();
    List<Map.Entry<SalvageFormulaRuntime.Chunk, List<SalvageFormulaRuntime.Stmt>>> chunks = new ArrayList<>();
    for (Path p : List.of(pricePath, feePath)) {
      String src = Files.readString(p, StandardCharsets.ISO_8859_1);
      if (src.startsWith("\u00ef\u00bb\u00bf")) {
        src = src.substring(3);
      }
      var chunk = new SalvageFormulaRuntime.Chunk();
      var parser = new SalvageFormulaParser(p.getFileName().toString(), src, defs, chunk);
      chunks.add(Map.entry(chunk, parser.block(Set.of("<eof>"), true)));
    }
    fns = Map.copyOf(defs);
    var env = new SalvageFormulaRuntime.Env(fns, new HashMap<>(), null);
    for (var e : chunks) {
      SalvageFormulaRuntime.block(
          e.getValue(), new SalvageFormulaRuntime.Scope(env, null, e.getKey(), e.getKey().upvalues));
      e.getKey().freeze();
    }
    Map<String, Object> g = new HashMap<>();
    env.globals.forEach((k, v) -> g.put(k, v instanceof Map<?, ?> m ? Map.copyOf(m) : v));
    globals = Map.copyOf(g);
  }

  private static String un(String s) { return "<NIL>".equals(s) ? null : s; }

  public static void main(String[] args) throws Exception {
    initSalvage(Path.of(args[0]), Path.of(args[1]));
    try (var br = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
         var out = new BufferedWriter(new OutputStreamWriter(System.out, StandardCharsets.UTF_8))) {
      for (String line; (line = br.readLine()) != null; ) {
        String[] p = line.split("\t", -1);
        try {
          switch (p[0]) {
            case "SELL" -> out.write("OK\t" + SoloEconomy.sell(Integer.parseInt(p[1]), un(p[2]), un(p[3])) + "\n");
            case "FEE" -> out.write("OK\t" + SoloEconomy.enhanceFee(Integer.parseInt(p[1]), Integer.parseInt(p[2])) + "\n");
            case "CHANCE" -> out.write("OK\t" + SoloEconomy.enhanceChance(Integer.parseInt(p[1]), Integer.parseInt(p[2])) + "\n");
            case "PRD" -> {
              var prof = EnhancementPrd.profile(Integer.parseInt(p[1]));
              int m = Integer.parseInt(p[2]);
              var f = prof.forecast(m);
              out.write("OK\t" + prof.chance(m) + "\t" + f.chanceBps() + "\t" + f.chargeBps() + "\n");
            }
            case "PRD_SVC" -> {
              int lv = Integer.parseInt(p[1]);
              int m = Integer.parseInt(p[2]);
              if (lv < 15 || lv > 19 || m < 0) {
                throw new IllegalArgumentException("Out of EnhanceService high-tier PRD range");
              }
              var prof = SVC_HIGH[lv - 15];
              var f = prof.forecast(m);
              out.write("OK\t" + prof.chance(m) + "\t" + f.chanceBps() + "\t" + f.chargeBps() + "\n");
            }
            case "DIS" -> {
              var env = new SalvageFormulaRuntime.Env(fns, new HashMap<>(globals), null);
              Object id = "<NIL>".equals(p[1]) ? SalvageFormulaRuntime.NIL : p[1];
              Object lv = "<NIL>".equals(p[2]) ? SalvageFormulaRuntime.NIL : Double.parseDouble(p[2]);
              Object gr = "<NIL>".equals(p[3]) ? SalvageFormulaRuntime.NIL : p[3];
              out.write("OK\t" + SalvageFormulaRuntime.num(env.call("GetDisassembleFee", List.of(id, lv, gr))) + "\n");
            }
            case "GROWTH" -> {
              var b = ZenithGrowth.at(Integer.parseInt(p[1]));
              out.write("OK\t" + b.attack() + "\t" + b.hp() + "\n");
            }
            default -> out.write("ERR\tunknown\n");
          }
        } catch (Exception ex) {
          out.write("ERR\t" + ex.getClass().getSimpleName() + "\n");
        }
      }
      out.flush();
    }
  }
}
"""


def read_lua(path: Path) -> str:
    raw = path.read_bytes()
    return (raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw).decode("latin1")


def load_price_table(formula_dir: Path, server_repo: Path | None):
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


def is_finite_num(val) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def is_positive_int(val) -> bool:
    return is_finite_num(val) and val >= 1 and math.floor(val) == val


def clamp(val, low, high):
    return max(low, min(high, val))


def lua_tonumber(val):
    if isinstance(val, bool) or val is None or val is TABLE_SENTINEL:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        try:
            return float(val)
        except ValueError:
            return None
    return None


def solve_prd_slope(target: float, cap: int) -> float:
    if target >= 1.0:
        return 1.0
    lo, hi, goal = 0.0, 1.0, 1.0 / target
    for _ in range(64):
        mid, mean = (lo + hi) * 0.5, 1.0
        for n in range(cap - 1, 0, -1):
            q = 1.0 - n * mid
            if q > 0.0:
                mean = 1.0 + q * mean
        if mean > goal:
            lo = mid
        else:
            hi = mid
    return (lo + hi) * 0.5


PRD_SLOPES = tuple(solve_prd_slope(t, c) for t, c in zip(PRD_TARGETS, PRD_CAPS))
SOLO_HIGH_SLOPES = tuple(solve_prd_slope(t, c) for t, c in zip(SOLO_HIGH_TIER_TARGETS, SOLO_HIGH_TIER_CAPS))
SERVICE_HIGH_SLOPES = tuple(solve_prd_slope(t, c) for t, c in zip(SERVICE_HIGH_TIER_TARGETS, SERVICE_HIGH_TIER_CAPS))


def ref_sell(level, grade, cat) -> int:
    raw = lua_tonumber(level)
    if raw is None or math.isnan(raw):
        raw = 1.0
    lv = math.floor(clamp(raw, 1.0, 150.0))
    g_key = grade.upper() if isinstance(grade, str) else ""
    c_key = cat.upper() if isinstance(cat, str) else ""
    return CAT_MULT.get(c_key, 0) * lv * GRADE_MULT.get(g_key, 1)


def ref_enhance_fee(level, enh) -> int:
    raw_lv = lua_tonumber(level)
    lv = math.floor(clamp(0.0 if (raw_lv is None or math.isnan(raw_lv)) else raw_lv, 1.0, 150.0))
    raw_e = lua_tonumber(enh)
    e = math.floor(clamp(0.0 if (raw_e is None or math.isnan(raw_e)) else raw_e, 0.0, 20.0))
    return 10 + 2 * lv + 5 * e * e


def _prd_eval(slope: float, cap: int, misses: int):
    chance = 1.0 if misses >= cap - 1 else min(1.0, (misses + 1) * slope)
    charge = 1.0 if cap == 1 else min(1.0, misses / (cap - 1))
    return chance, charge, math.floor(10000.0 * chance + 0.5)


def ref_enhance_chance(level, misses) -> int:
    raw_lv = lua_tonumber(level)
    lv = 0 if (raw_lv is None or math.isnan(raw_lv)) else math.floor(clamp(raw_lv, -1e9, 1e9))
    raw_m = lua_tonumber(misses)
    m = 0 if (raw_m is None or math.isnan(raw_m)) else math.floor(clamp(raw_m, -1e9, 1e9))
    if lv >= 15:
        idx = min(lv, 19) - 15
        return _prd_eval(SOLO_HIGH_SLOPES[idx], SOLO_HIGH_TIER_CAPS[idx], max(0, m))[2]
    return clamp(10000 - 420 * max(0, lv) + 1000 * clamp(m, 0, 10), 1800, 10000)


def ref_prd(level, misses):
    if not (is_finite_num(level) and is_finite_num(misses)):
        return None
    if math.floor(level) != level or math.floor(misses) != misses:
        return None
    lv, m = int(level), int(misses)
    if lv < 0 or lv > 14 or m < 0:
        return None
    return _prd_eval(PRD_SLOPES[lv], PRD_CAPS[lv], m)


def ref_service_high_tier_prd(level, misses):
    if not (is_finite_num(level) and is_finite_num(misses)):
        return None
    if math.floor(level) != level or math.floor(misses) != misses:
        return None
    lv, m = int(level), int(misses)
    if lv < 15 or lv > 19 or m < 0:
        return None
    idx = lv - 15
    return _prd_eval(SERVICE_HIGH_SLOPES[idx], SERVICE_HIGH_TIER_CAPS[idx], m)


def _valid_lua_level(level):
    lv = lua_tonumber(level)
    if lv is None or not math.isfinite(lv) or math.floor(lv) != lv:
        return None
    return int(lv)


def _halloween_units(item_id: str):
    for band, vals in HALLOWEEN_TIERS.items():
        for idx, units in enumerate(vals, 1):
            if f"{band}_{idx}" in item_id:
                return units
    return None


def ref_disassemble(item_id, level, grade, tables) -> int:
    common = tables.get("CommonItemPrice", {}) if tables else {}
    equip = tables.get("EquipmentPrice", {}) if tables else {}
    rates = tables.get("ItemPriceRateByGrade", {}) if tables else {}
    if isinstance(item_id, str):
        if "Event_Halloween_TreasureBox_" in item_id:
            units = _halloween_units(item_id)
            if units is not None:
                unit_p = common.get(1)
                return max(1, math.floor(unit_p) * units) if is_finite_num(unit_p) else 1
        elif "Treasure_Rg07" in item_id:
            return 6000
        elif "TreasureBox" in item_id or "StageBox_RgEx_St07" in item_id:
            lv = _valid_lua_level(level)
            price = common.get(lv) if lv is not None else None
            return max(1, 10 * math.floor(price)) if is_finite_num(price) else 1
        elif "CraftGamble" in item_id:
            lv = _valid_lua_level(level)
            price = common.get(lv) if lv is not None else None
            return max(1, math.floor(price)) if is_finite_num(price) else 1
        elif any(k in item_id for k in ("GoldGamble", "LottoGamble", "MedalGamble")):
            return 10
    lv = _valid_lua_level(level)
    if lv is None or not isinstance(grade, str):
        return 1
    grade_rate = rates.get(grade)
    legend_rate = rates.get("LEGENDARY")
    if not (is_finite_num(grade_rate) and is_finite_num(legend_rate) and legend_rate != 0):
        return 1
    base = 1
    if lv >= 65 and grade != "RARE":
        equip_p = equip.get(lv)
        if not is_finite_num(equip_p):
            return 1
        base = math.floor(equip_p * legend_rate * 1.2)
    return max(1, math.floor(base / 1.2 * grade_rate / legend_rate * 0.3))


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
    elem = 1.0 if net is None else (240.0 / (240.0 - net) if net < 0 else 1.0 + net / (240.0 + 0.45 * net))
    tac = 1.0 + sum(b for k, b in (("back", 0.14), ("counter", 0.18), ("air", 0.10), ("broken", 0.40)) if case[k])
    val = power * case["skill"] * defense * factor * elem * tac
    if case["damageMinusRate"] > 1e-10:
        val *= max(0.0, 1.0 - case["damageMinusRate"])
    if case["reduce"]:
        val *= 0.1
    if case["guard"]:
        val *= 0.01
    return (power, case["skill"], defense, factor, elem, tac, chance, limit, crit, max(1, math.floor(val)))


class Lua54State:
    """Thin ctypes wrapper over system liblua5.4.so.0."""

    def __init__(self, lib):
        self.lib = lib
        self.state = lib.luaL_newstate()
        if not self.state:
            raise RuntimeError("Failed to allocate Lua 5.4 state")
        lib.luaL_openlibs(self.state)

    def exec_chunk(self, name: str, source: str, nresults: int = 0):
        raw = source.encode("latin1")
        if self.lib.luaL_loadbufferx(self.state, raw, len(raw), name.encode("utf-8"), None):
            raise RuntimeError(f"Lua load failed for {name}: {self._pop_error()}")
        if self.lib.lua_pcallk(self.state, 0, nresults, 0, None, None):
            raise RuntimeError(f"Lua exec failed for {name}: {self._pop_error()}")

    def load_return_as_global(self, name: str, source: str, global_name: str):
        self.exec_chunk(name, source, nresults=1)
        self.lib.lua_setglobal(self.state, global_name.encode("utf-8"))

    def _pop_error(self) -> str:
        size = C.c_size_t()
        ptr = self.lib.lua_tolstring(self.state, -1, C.byref(size))
        msg = C.string_at(ptr, size.value).decode("utf-8", "replace") if ptr else "<non-string error>"
        self.lib.lua_settop(self.state, 0)
        return msg

    def _push(self, val):
        if val is None:
            self.lib.lua_pushnil(self.state)
        elif val is TABLE_SENTINEL:
            self.lib.lua_createtable(self.state, 0, 0)
        elif isinstance(val, bool):
            self.lib.lua_pushboolean(self.state, 1 if val else 0)
        elif isinstance(val, (int, float)):
            self.lib.lua_pushnumber(self.state, float(val))
        elif isinstance(val, str):
            raw = val.encode("utf-8")
            self.lib.lua_pushlstring(self.state, raw, len(raw))
        else:
            raise TypeError(f"Unsupported Lua argument: {val!r}")

    def _read_value(self, idx: int):
        t = self.lib.lua_type(self.state, idx)
        if t == LUA_TNIL:
            return None
        if t == LUA_TBOOLEAN:
            return bool(self.lib.lua_toboolean(self.state, idx))
        if t == LUA_TNUMBER:
            ok = C.c_int()
            return self.lib.lua_tonumberx(self.state, idx, C.byref(ok))
        size = C.c_size_t()
        ptr = self.lib.lua_tolstring(self.state, idx, C.byref(size))
        return C.string_at(ptr, size.value).decode("utf-8", "replace") if ptr else None

    def call(self, fn_name: str, args, nresults: int = 1):
        self.lib.lua_getglobal(self.state, fn_name.encode("utf-8"))
        for arg in args:
            self._push(arg)
        if self.lib.lua_pcallk(self.state, len(args), nresults, 0, None, None):
            raise RuntimeError(self._pop_error())
        if nresults == 1:
            val = self._read_value(-1)
            self.lib.lua_settop(self.state, 0)
            return val
        vals = tuple(self._read_value(-nresults + i) for i in range(nresults))
        self.lib.lua_settop(self.state, 0)
        return vals

    def close(self):
        if self.state:
            self.lib.lua_close(self.state)
            self.state = None


def load_liblua54():
    try:
        lib = C.CDLL("liblua5.4.so.0")
    except OSError:
        return None
    lib.luaL_newstate.restype = C.c_void_p
    lib.luaL_openlibs.argtypes = [C.c_void_p]
    lib.lua_close.argtypes = [C.c_void_p]
    lib.luaL_loadbufferx.argtypes = [C.c_void_p, C.c_char_p, C.c_size_t, C.c_char_p, C.c_char_p]
    lib.luaL_loadbufferx.restype = C.c_int
    lib.lua_pcallk.argtypes = [C.c_void_p, C.c_int, C.c_int, C.c_int, C.c_void_p, C.c_void_p]
    lib.lua_pcallk.restype = C.c_int
    lib.lua_getglobal.argtypes = [C.c_void_p, C.c_char_p]
    lib.lua_getglobal.restype = C.c_int
    lib.lua_setglobal.argtypes = [C.c_void_p, C.c_char_p]
    lib.lua_pushnil.argtypes = [C.c_void_p]
    lib.lua_pushboolean.argtypes = [C.c_void_p, C.c_int]
    lib.lua_pushnumber.argtypes = [C.c_void_p, C.c_double]
    lib.lua_pushlstring.argtypes = [C.c_void_p, C.c_char_p, C.c_size_t]
    lib.lua_createtable.argtypes = [C.c_void_p, C.c_int, C.c_int]
    lib.lua_type.argtypes = [C.c_void_p, C.c_int]
    lib.lua_type.restype = C.c_int
    lib.lua_toboolean.argtypes = [C.c_void_p, C.c_int]
    lib.lua_toboolean.restype = C.c_int
    lib.lua_tonumberx.argtypes = [C.c_void_p, C.c_int, C.POINTER(C.c_int)]
    lib.lua_tonumberx.restype = C.c_double
    lib.lua_tolstring.argtypes = [C.c_void_p, C.c_int, C.POINTER(C.c_size_t)]
    lib.lua_tolstring.restype = C.c_char_p
    lib.lua_settop.argtypes = [C.c_void_p, C.c_int]
    return lib


class JavaOracle:
    """Compiles and queries live JDK 21 server classes inside a TemporaryDirectory."""

    def __init__(self, server_repo: Path, price_src: str, fee_path: Path):
        if not shutil.which("javac") or not shutil.which("java"):
            raise RuntimeError("JDK 21 javac and java are required for --server-repo mode")
        self._tmp = tempfile.TemporaryDirectory(prefix="l173-java-oracle-")
        root = Path(self._tmp.name)
        classes = root / "classes"
        classes.mkdir()
        driver = root / "L173OracleDriver.java"
        driver.write_text(JAVA_DRIVER, encoding="utf-8")
        stub_bal = root / "SoloBalance.java"
        stub_bal.write_text("package org.jfzr.balance; public final class SoloBalance {}", encoding="utf-8")
        stub_prof = root / "SingleplayerBalanceProfile.java"
        stub_prof.write_text(
            "package org.jfzr.balance; public final class SingleplayerBalanceProfile {"
            " public boolean active() { return false; }"
            " public static SingleplayerBalanceProfile resolve(SoloBalance b) { return new SingleplayerBalanceProfile(); } }",
            encoding="utf-8",
        )
        price_file = root / "PriceTable.lua"
        price_file.write_bytes(price_src.encode("latin1"))
        src = server_repo / "server-source/src/main/java/org/jfzr"
        files = [
            src / "balance/SoloEconomy.java",
            src / "economy/zenith/EnhancementPrd.java",
            src / "economy/SalvageFormulaRuntime.java",
            src / "economy/SalvageFormulaParser.java",
            src / "game/ZenithGrowth.java",
            stub_bal,
            stub_prof,
            driver,
        ]
        res = subprocess.run(
            ["javac", "--release", "21", "-encoding", "UTF-8", "-d", str(classes), *map(str, files)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            self.close()
            raise RuntimeError(f"javac failed: {res.stderr.strip()}")
        self._classes, self._price_file, self._fee_path = classes, price_file, fee_path

    def query_batch(self, lines: list[str]) -> list[str]:
        cmd = [
            "java", "-Xms64m", "-Xmx512m", "-cp", str(self._classes),
            "org.jfzr.economy.L173OracleDriver", str(self._price_file), str(self._fee_path),
        ]
        res = subprocess.run(cmd, input="\n".join(lines) + "\n", capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"java oracle failed: {res.stderr.strip()}")
        return res.stdout.splitlines()

    def close(self):
        self._tmp.cleanup()


def audit_server_hashes(server_repo: Path):
    verify_src = (TOOLS_DIR / "verify-overlay-parity.py").read_text(encoding="utf-8")
    details = {}
    matched_count = 0
    for rel in SERVER_HASH_FILES:
        path = server_repo / "server-source/src/main/java/org/jfzr" / (rel + ".java")
        actual = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() if path.is_file() else None
        matched = bool(actual and actual in verify_src)
        if matched:
            matched_count += 1
        details[rel] = {
            "exists": path.is_file(),
            "matched_pinned": matched,
            "stale": not matched,
            "actual_sha256": actual,
        }
    summary = {"total": len(SERVER_HASH_FILES), "matched": matched_count, "stale": len(SERVER_HASH_FILES) - matched_count}
    return details, summary


def make_bucket(in_lock: bool):
    return {
        "in_lock": in_lock,
        "vectors": 0,
        "passed": 0,
        "mismatches": 0,
        "errors": 0,
        "out_of_lock_drifts": 0,
        "subset_mismatches": 0,
        "samples": [],
    }


def record(bucket, ok: bool, kind: str = "mismatch", detail=None, blocking: bool = True):
    bucket["vectors"] += 1
    if ok:
        bucket["passed"] += 1
        return
    if not blocking:
        bucket["out_of_lock_drifts"] += 1
        if len(bucket["samples"]) < 5 and detail is not None:
            bucket["samples"].append(detail)
        return
    bucket["errors" if kind == "error" else "mismatches"] += 1
    if detail is not None and len(bucket["samples"]) < 10:
        bucket["samples"].insert(0, detail)


def _nil_token(val) -> str:
    return "<NIL>" if val is None else str(val)


def _num_eq(a, b) -> bool:
    if a is None or b is None:
        return a is b
    if is_finite_num(a) and is_finite_num(b):
        return abs(float(a) - float(b)) <= 1e-12
    return a == b


def audit_price(formula_dir: Path, liblua, java_oracle):
    bucket = make_bucket(True)
    src = read_lua(formula_dir / "GetPrice.lua")
    prog = Program([("GetPrice", src)])
    lua_st = Lua54State(liblua) if liblua else None
    if lua_st:
        lua_st.exec_chunk("GetPrice.lua", src)
    levels = [
        *range(-20, 201, 5), 1, 64, 65, 70, 149, 150, 151, INT32_MIN, INT32_MAX,
        0.5, 10.9, 149.9, NAN, PINF, NINF, None, "", "abc", "42", True, False,
    ]
    cases = [(lv, gr, cat) for lv in levels for gr in (*GRADES, "rare", "UNKNOWN", "", None) for cat in (*CATEGORIES, "equipment", None)]
    jmap = {}
    if java_oracle:
        idxs = [i for i, c in enumerate(cases) if type(c[0]) is int]
        queries = [f"SELL\t{cases[i][0]}\t{_nil_token(cases[i][1])}\t{_nil_token(cases[i][2])}" for i in idxs]
        for i, line in zip(idxs, java_oracle.query_batch(queries), strict=True):
            if line.startswith("OK\t"):
                jmap[i] = int(line.split("\t")[1])
    try:
        for idx, (lv, gr, cat) in enumerate(cases):
            want = jmap.get(idx, ref_sell(lv, gr, cat))
            try:
                got = lua_st.call("GetSellPrice", [lv, gr, cat]) if lua_st else prog.runtime().call("GetSellPrice", [lv, gr, cat])
                if lua_st:
                    sub = prog.runtime().call("GetSellPrice", [lv, gr, cat])
                    if not _num_eq(got, sub):
                        bucket["subset_mismatches"] += 1
            except Exception as exc:
                record(bucket, False, "error", {"case": [str(lv), gr, cat], "error": f"{type(exc).__name__}: {exc}"})
                continue
            record(bucket, _num_eq(got, want), detail={"case": [str(lv), gr, cat], "got": got, "want": want})
    finally:
        if lua_st:
            lua_st.close()
    return bucket


def _enhance_java_map(java_oracle, fee_levels, enh_levels, misses_grid):
    if not java_oracle:
        return {}
    tags, queries = [], []
    for lv in fee_levels:
        if type(lv) is int:
            for e in enh_levels:
                if type(e) is int:
                    tags.append(("FEE", lv, e))
                    queries.append(f"FEE\t{lv}\t{e}")
    for e in range(-3, 25):
        for m in (x for x in misses_grid if type(x) is int):
            tags.extend([("CHANCE", e, m), ("PRD", e, m), ("PRD_SVC", e, m)])
            queries.extend([f"CHANCE\t{e}\t{m}", f"PRD\t{e}\t{m}", f"PRD_SVC\t{e}\t{m}"])
    return dict(zip(tags, java_oracle.query_batch(queries), strict=True))


def _check_enhance_fees(lua_st, prog, fee_levels, enh_levels, jmap, bucket):
    for lv in fee_levels:
        for e in enh_levels:
            jline = jmap.get(("FEE", lv, e), "")
            want = int(jline.split("\t")[1]) if jline.startswith("OK\t") else ref_enhance_fee(lv, e)
            for fn in ("GetEnhanceFee", "GetLightEnhanceFee"):
                try:
                    got = lua_st.call("__l173_fee", [fn, lv, e]) if lua_st else prog.runtime().call(fn, [{"GetLevel": lv, "GetEnhanceLevel": e}])
                    if lua_st:
                        sub = prog.runtime().call(fn, [{"GetLevel": lv, "GetEnhanceLevel": e}])
                        if not _num_eq(got, sub):
                            bucket["subset_mismatches"] += 1
                except Exception as exc:
                    record(bucket, False, "error", {"fn": fn, "case": [str(lv), str(e)], "error": f"{type(exc).__name__}: {exc}"})
                    continue
                record(bucket, _num_eq(got, want), detail={"fn": fn, "case": [str(lv), str(e)], "got": got, "want": want})
    if lua_st:
        for bad_item in (None, 0, 123, "sword", True, False, TABLE_SENTINEL):
            got = lua_st.call("GetEnhanceFee", [bad_item])
            record(bucket, _num_eq(got, 12), detail={"fn": "GetEnhanceFee_bad_item", "case": str(bad_item), "got": got, "want": 12})
    got_cat = lua_st.call("GetIncreaseLightEnhanceSuccessRate", [TABLE_SENTINEL, TABLE_SENTINEL]) if lua_st else prog.runtime().call("GetIncreaseLightEnhanceSuccessRate", [{}, {}])
    record(bucket, _num_eq(got_cat, 0), detail={"fn": "GetIncreaseLightEnhanceSuccessRate", "got": got_cat, "want": 0})


def _check_prd_case(lua_st, prog, e, m, jmap, bucket):
    is_high = is_finite_num(e) and math.floor(e) == e and 15 <= int(e) <= 19
    jline = jmap.get(("PRD_SVC" if is_high else "PRD", e, m), "")
    want = ref_service_high_tier_prd(e, m) if is_high else ref_prd(e, m)
    if jline.startswith("OK\t") and want is not None:
        p = jline.split("\t")
        want = (float(p[1]), want[1], int(p[2]))
    elif jline.startswith("ERR\t"):
        want = None
    try:
        if lua_st:
            got_c = lua_st.call("SoloZenithEnhanceChance", [e, m])
            got_q = lua_st.call("SoloZenithEnhanceCharge", [e, m])
            got_b = lua_st.call("SoloEnhanceChanceBasisPoints", [e, m, True])
            sub_b = prog.runtime().call("SoloEnhanceChanceBasisPoints", [e, m, True])
            if not _num_eq(got_b, sub_b):
                bucket["subset_mismatches"] += 1
        else:
            got_c = prog.runtime().call("SoloZenithEnhanceChance", [e, m])
            got_q = prog.runtime().call("SoloZenithEnhanceCharge", [e, m])
            got_b = prog.runtime().call("SoloEnhanceChanceBasisPoints", [e, m, True])
    except Exception as exc:
        record(bucket, False, "error", {"fn": "prd", "case": [str(e), str(m)], "error": f"{type(exc).__name__}: {exc}"})
        return
    if is_high or (is_finite_num(e) and math.floor(e) == e and int(e) == 20):
        ok = (want is not None and is_finite_num(got_c) and abs(got_c - want[0]) <= 1e-14
              and is_finite_num(got_q) and abs(got_q - want[1]) <= 1e-14 and _num_eq(got_b, want[2]))
        if want is None:
            ok = got_c is None and got_q is None and got_b is None
        record(bucket, ok, detail={"fn": "enhance_service_high_tier_prd", "case": [str(e), str(m)], "got": [got_c, got_q, got_b], "want": want}, blocking=False)
        return
    if want is None:
        ok = got_c is None and got_q is None and got_b is None
    else:
        ok = (is_finite_num(got_c) and abs(got_c - want[0]) <= 1e-14
              and is_finite_num(got_q) and abs(got_q - want[1]) <= 1e-14 and _num_eq(got_b, want[2]))
    record(bucket, ok, detail={"fn": "prd", "case": [str(e), str(m)], "got": [got_c, got_q, got_b], "want": want})


def audit_enhance(formula_dir: Path, liblua, java_oracle):
    bucket = make_bucket(True)
    src = read_lua(formula_dir / "Enhance.lua")
    prog = Program([("Enhance", src)])
    lua_st = Lua54State(liblua) if liblua else None
    if lua_st:
        lua_st.exec_chunk("Enhance.lua", src)
        lua_st.exec_chunk("enhance_helper.lua", LUA_ENHANCE_HELPER)
    fee_levels = [*range(-20, 201, 20), 0, 1, 65, 70, 150, 151, INT32_MIN, INT32_MAX, 1.5, 69.9, NAN, PINF, NINF, None]
    enh_levels = [*range(-3, 25), 0.5, 19.9, NAN, PINF, NINF, None]
    misses_grid = [*range(-3, 20), 25, 50, 99, 100, 101, 102, 105, 1.5, NAN, PINF, NINF, None]
    jmap = _enhance_java_map(java_oracle, fee_levels, enh_levels, misses_grid)
    try:
        _check_enhance_fees(lua_st, prog, fee_levels, enh_levels, jmap, bucket)
        for e in enh_levels:
            for m in misses_grid:
                jline = jmap.get(("CHANCE", e, m), "")
                want_l = int(jline.split("\t")[1]) if jline.startswith("OK\t") else ref_enhance_chance(e, m)
                is_high = isinstance(e, (int, float)) and not isinstance(e, bool) and not math.isnan(e) and e >= 15
                try:
                    got_l = lua_st.call("SoloEnhanceChanceBasisPoints", [e, m, False]) if lua_st else prog.runtime().call("SoloEnhanceChanceBasisPoints", [e, m, False])
                    if lua_st:
                        sub_l = prog.runtime().call("SoloEnhanceChanceBasisPoints", [e, m, False])
                        if not _num_eq(got_l, sub_l):
                            bucket["subset_mismatches"] += 1
                    record(bucket, _num_eq(got_l, want_l), detail={"fn": "solo_economy_chance_bps", "case": [str(e), str(m)], "got": got_l, "want": want_l}, blocking=not is_high)
                except Exception as exc:
                    record(bucket, False, "error", {"fn": "solo_economy_chance_bps", "case": [str(e), str(m)], "error": f"{type(exc).__name__}: {exc}"})
                _check_prd_case(lua_st, prog, e, m, jmap, bucket)
    finally:
        if lua_st:
            lua_st.close()
    return bucket


def _build_disassemble_cases():
    normal = []
    for lv in range(1, 151):
        for gr in GRADES:
            normal.append(("regular-equipment", lv, gr))
    for band in HALLOWEEN_TIERS:
        for tier in range(1, 6):
            for gr in GRADES:
                normal.append((f"Event_Halloween_TreasureBox_{band}_{tier}", 65, gr))
    for item_id in FIXED_FALLBACK_SPECIALS:
        for lv in (1, 64, 65, 70, 150):
            for gr in GRADES:
                normal.append((item_id, lv, gr))
    for item_id in LEVEL_SCALED_SPECIALS:
        for lv in (1, 15, 30, 50, 64, 65, 70, 100, 132, 150):
            for gr in GRADES:
                normal.append((item_id, lv, gr))
    edge = []
    bad_levels = (None, 0, -1, -150, 151, 9999, INT32_MIN, INT32_MAX, 1.5, 65.5, NAN, PINF, NINF, "abc", "", True, False)
    probe_ids = ("regular-equipment", "TreasureBox", "StageBox_RgEx_St07", "CraftGamble", "Event_Halloween_TreasureBox_15_1", "Event_Halloween_TreasureBox_unknown", "Treasure_Rg07", "GoldGamble")
    for item_id in probe_ids:
        for lv in bad_levels:
            edge.append((item_id, lv, "LEGENDARY"))
    for gr in GRADES:
        edge.append(("regular-equipment", 65.5, gr))
    for gr in (None, "", "UNKNOWN", "rare", "legendary", "myth", 123, True, False):
        for lv in (1, 64, 65, 70, 150):
            edge.append(("regular-equipment", lv, gr))
    for item_id in (None, "", 0, 123, True, False):
        for lv, gr in ((1, "RARE"), (65, "LEGENDARY"), (150, None), (0, "UNKNOWN")):
            edge.append((item_id, lv, gr))
    table_probes = [
        (TABLE_SENTINEL, 65, "LEGENDARY"),
        ("regular-equipment", TABLE_SENTINEL, "LEGENDARY"),
        ("regular-equipment", 65, TABLE_SENTINEL),
        ("TreasureBox", TABLE_SENTINEL, "RARE"),
        (TABLE_SENTINEL, TABLE_SENTINEL, TABLE_SENTINEL),
    ]
    unloaded = [
        ("regular-equipment", 1, "LOW"), ("regular-equipment", 65, "LEGENDARY"),
        ("regular-equipment", 150, "HEAVEN"), ("Event_Halloween_TreasureBox_15_1", 65, "RARE"),
        ("Event_Halloween_TreasureBox_60_5", 65, "LEGENDARY"), ("Event_Halloween_TreasureBox_unknown", 65, "LEGENDARY"),
        ("Treasure_Rg07", 65, "RARE"), ("TreasureBox", 65, "RARE"),
        ("StageBox_RgEx_St07", 70, "LEGENDARY"), ("CraftGamble", 65, "RARE"),
        ("GoldGamble", 65, "RARE"), (None, None, None),
    ]
    return normal, edge, table_probes, unloaded


def _eval_dis_group(cases, lua_st, prog, tables, jlines, bucket, check_subset: bool):
    for pos, (idx, lv, gr) in enumerate(cases):
        want = ref_disassemble(idx, lv, gr, tables)
        try:
            got = lua_st.call("GetDisassembleFee", [idx, lv, gr]) if lua_st else prog.runtime().call("GetDisassembleFee", [idx, lv, gr])
            if lua_st and check_subset:
                sub = prog.runtime().call("GetDisassembleFee", [idx, lv, gr])
                if not _num_eq(got, sub):
                    bucket["subset_mismatches"] += 1
        except Exception as exc:
            record(bucket, False, "error", {"case": [str(idx), str(lv), str(gr)], "error": f"{type(exc).__name__}: {exc}"})
            continue
        ok = is_positive_int(got) and int(got) == want
        if ok and jlines and pos < len(jlines):
            jp = jlines[pos].split("\t")
            ok = jp[0] == "OK" and abs(float(jp[1]) - float(got)) < 1e-9
        record(bucket, ok, detail={"case": [str(idx), str(lv), str(gr)], "got": got, "want": want})


def audit_disassemble(formula_dir: Path, price_src: str, price_tables, liblua, java_oracle):
    bucket = make_bucket(True)
    fee_src = read_lua(formula_dir / "GetDisassembleFee.lua")
    prog_full = Program([("PriceTable", price_src), ("GetDisassembleFee", fee_src)])
    prog_unloaded = Program([("GetDisassembleFee", fee_src)])
    lua_full = Lua54State(liblua) if liblua else None
    lua_unloaded = Lua54State(liblua) if liblua else None
    if lua_full:
        lua_full.exec_chunk("PriceTable.lua", price_src)
        lua_full.exec_chunk("GetDisassembleFee.lua", fee_src)
    if lua_unloaded:
        lua_unloaded.exec_chunk("GetDisassembleFee.lua", fee_src)
    normal, edge, table_probes, unloaded = _build_disassemble_cases()
    jlines = java_oracle.query_batch([f"DIS\t{i}\t{lv}\t{gr}" for i, lv, gr in normal]) if java_oracle else []
    try:
        _eval_dis_group(normal, lua_full, prog_full, price_tables, jlines, bucket, check_subset=True)
        _eval_dis_group(edge, lua_full, prog_full, price_tables, [], bucket, check_subset=True)
        if lua_full:
            _eval_dis_group(table_probes, lua_full, prog_full, price_tables, [], bucket, check_subset=False)
        _eval_dis_group(unloaded, lua_unloaded, prog_unloaded, None, [], bucket, check_subset=True)
    finally:
        if lua_full:
            lua_full.close()
        if lua_unloaded:
            lua_unloaded.close()
    return bucket


def audit_growth(formula_dir: Path, liblua, java_oracle):
    bucket = make_bucket(True)
    src = read_lua(formula_dir / "ZenithGrowth.lua")
    lua_st = Lua54State(liblua) if liblua else None
    py_rt, py_fn = None, None
    if lua_st:
        lua_st.load_return_as_global("ZenithGrowth.lua", src, "__l173_growth_fn")
    else:
        from l173_lua_runtime import LuaRuntime  # noqa: E402
        py_rt = LuaRuntime()
        py_fn = py_rt.load_file(formula_dir / "ZenithGrowth.lua")
    valid_levels = [*range(1, 151), INT32_MAX]
    jmap = {}
    if java_oracle:
        for lv, line in zip(valid_levels, java_oracle.query_batch([f"GROWTH\t{lv}" for lv in valid_levels]), strict=True):
            if line.startswith("OK\t"):
                p = line.split("\t")
                jmap[lv] = (int(p[1]), int(p[2]))
    try:
        for lv in valid_levels:
            want = jmap.get(lv, ref_growth(lv))
            try:
                res = lua_st.call("__l173_growth_fn", [lv], nresults=2) if lua_st else py_rt.call(py_fn, lv).values
                got = (int(res[0]), int(res[1]))
            except Exception as exc:
                record(bucket, False, "error", {"level": lv, "error": f"{type(exc).__name__}: {exc}"})
                continue
            record(bucket, got == want, detail={"level": lv, "got": got, "want": want})
        for bad in (0, -1, -100, INT32_MIN, 0.5, 1.5, 65.5, PINF, NINF, NAN, "1", "", True, False, None):
            rejected = False
            try:
                if lua_st:
                    lua_st.call("__l173_growth_fn", [bad], nresults=2)
                else:
                    py_rt.call(py_fn, bad)
            except Exception:
                rejected = True
            record(bucket, rejected, detail={"bad_level": str(bad), "rejected": rejected})
    finally:
        if lua_st:
            lua_st.close()
    return bucket


def _build_impact_cases():
    rng = random.Random(1732026)
    cases = []
    for i in range(440):
        lv, flags = 1 + (i % 70), i % 64
        cases.append({
            "kind": "normal", "level": lv, "attack": rng.randint(500, 180000),
            "physical": rng.choice((0, rng.randint(500, 100000))), "magical": rng.choice((0, rng.randint(500, 100000))),
            "gain": rng.uniform(0.0, 1.5), "tier": rng.randint(0, 4000), "tierRate": rng.random(),
            "fixed": rng.randint(0, 2000), "skill": rng.uniform(0.5, 15.0), "armor": rng.uniform(0.0, 50000.0),
            "penetration": rng.uniform(0.0, 20000.0), "armorBasis": 500.0 + 40.0 * lv,
            "critRating": rng.uniform(0.05, 0.95), "evadeRating": rng.uniform(0.0, 0.25),
            "critBonus": rng.choice((0.0, 0.15, 0.65, 0.9)), "critDamage": rng.uniform(1.5, 4.0),
            "monsterCrit": rng.uniform(0.0, 0.5), "draw": rng.random(), "elemNet": rng.choice((None, rng.randint(-120, 350))),
            "back": bool(flags & 1), "counter": bool(flags & 2), "air": bool(flags & 4),
            "broken": bool(flags & 8), "guard": False, "reduce": False, "damageMinusRate": 0.0,
        })
    base = dict(cases[0])
    cases += [{**base, "kind": "damage_minus_rate", "damageMinusRate": r} for r in (0.1, 0.25, 0.5, 0.75, 0.9, 1.0)]
    cases += [{**base, "kind": "low_damage_floor", "attack": 10.0, "physical": 0.0, "magical": 0.0, "gain": 0.0,
               "tier": 0.0, "fixed": 0.0, "skill": 0.1, "armor": 1e6, "reduce": True, "guard": True} for _ in range(10)]
    cases += [{**base, "kind": "zero_base_dual_attack", "attack": 0.0, "physical": 1200.0, "magical": 800.0} for _ in range(10)]
    return cases


def _impact_args(c):
    has_el, el_val = (0, 0.0) if c["elemNet"] is None else (1, float(c["elemNet"]))
    return [
        c["level"], c["attack"], c["physical"], c["magical"], c["gain"], c["tier"], c["tierRate"], c["fixed"],
        c["skill"], c["armor"], c["penetration"], c["armorBasis"], c["critRating"] + 1.0, c["evadeRating"] + 1.0,
        c["critBonus"], c["critDamage"], c["monsterCrit"], c["draw"], has_el, el_val,
        int(c["back"]), int(c["counter"]), int(c["air"]), int(c["broken"]), int(c["guard"]), int(c["reduce"]),
        c["damageMinusRate"],
    ]


def audit_impact(formula_dir: Path, liblua):
    bucket = make_bucket(False)
    src = read_lua(formula_dir / "ZenithImpact.lua")
    cases = _build_impact_cases()
    lua_st = Lua54State(liblua) if liblua else None
    py_rt, py_fn = None, None
    if lua_st:
        lua_st.load_return_as_global("ZenithImpact.lua", src, "__l173_impact_fn")
        lua_st.exec_chunk("impact_helper.lua", LUA_IMPACT_HELPER)
    else:
        from l173_lua_runtime import LuaRuntime  # noqa: E402
        py_rt = LuaRuntime()
        py_fn = py_rt.load_file(formula_dir / "ZenithImpact.lua")
    try:
        for case in cases:
            want = ref_impact_java(case)
            blocking = case["kind"] == "normal"
            try:
                if lua_st:
                    res = lua_st.call("__l173_eval_impact", _impact_args(case), nresults=10)
                    got = (*map(float, res[:8]), bool(res[8]), int(res[9]))
                else:
                    elems = {} if case["elemNet"] is None else {1: {"attack": float(case["elemNet"]), "resistance": 0.0}}
                    p = {"level": case["level"], "attack": case["attack"], "physical": case["physical"], "magical": case["magical"],
                         "gain": case["gain"], "tier": case["tier"], "tierRate": case["tierRate"], "fixed": case["fixed"],
                         "penetration": case["penetration"], "critical": case["critRating"] + 1.0,
                         "criticalBonus": case["critBonus"], "criticalDamage": case["critDamage"], "monsterCritical": case["monsterCrit"]}
                    t = {"armor": case["armor"], "evade": case["evadeRating"] + 1.0, "damageMinusRate": case["damageMinusRate"]}
                    a = {"skill": case["skill"], "back": case["back"], "counter": case["counter"], "air": case["air"],
                         "broken": case["broken"], "guard": case["guard"], "reduce": case["reduce"], "elements": elems}
                    tb = {"armor": case["armorBasis"],
                          "critical": {"required": 1.0, "base": 0.0, "slope": 1.0, "lower": 0.0, "upper": 10.0},
                          "evade": {"required": 1.0, "base": 0.0, "slope": 1.0, "lower": 0.0, "upper": 10.0}}
                    r = py_rt.call(py_fn, p, t, a, tb, case["draw"])
                    got = (r["power"], r["skill"], r["defense"], r["criticalScale"], r["element"],
                           r["tactical"], r["chance"], r["criticalLimit"], bool(r["critical"]), int(r["amount"]))
            except Exception as exc:
                record(bucket, False, "error", {"kind": case["kind"], "error": f"{type(exc).__name__}: {exc}"}, blocking=blocking)
                continue
            ok = got[8] == want[8] and got[9] == want[9] and all(abs(got[i] - want[i]) < 1e-9 for i in range(8))
            record(bucket, ok, detail={"kind": case["kind"], "got_amount": got[9], "want_amount": want[9]}, blocking=blocking)
    finally:
        if lua_st:
            lua_st.close()
    return bucket


def build_report(args) -> dict:
    started = time.monotonic()
    liblua = load_liblua54()
    lua_runtime = "liblua5.4" if liblua else "formula_subset_fallback"
    price_src, price_tables, price_source = load_price_table(args.formula_dir, args.server_repo)
    java_oracle = JavaOracle(args.server_repo, price_src, args.formula_dir / "GetDisassembleFee.lua") if args.server_repo else None
    try:
        formulas = {
            "GetPrice.lua": audit_price(args.formula_dir, liblua, java_oracle),
            "Enhance.lua": audit_enhance(args.formula_dir, liblua, java_oracle),
            "GetDisassembleFee.lua": audit_disassemble(args.formula_dir, price_src, price_tables, liblua, java_oracle),
            "ZenithGrowth.lua": audit_growth(args.formula_dir, liblua, java_oracle),
            "ZenithImpact.lua": audit_impact(args.formula_dir, liblua),
        }
    finally:
        if java_oracle:
            java_oracle.close()
    server_hashes, hash_summary = audit_server_hashes(args.server_repo) if args.server_repo else (None, None)
    blocking_fail = sum(b["mismatches"] + b["errors"] + b["subset_mismatches"] for b in formulas.values())
    out_lock_fail = sum(b["out_of_lock_drifts"] for b in formulas.values())
    passed = (blocking_fail == 0 and out_lock_fail == 0) if args.strict_all else (blocking_fail == 0)
    return {
        "gate": "L173_unified_5_formulas",
        "mode": "server_java_oracle" if args.server_repo else "offline",
        "lua_runtime": lua_runtime,
        "subset_crosscheck": bool(liblua),
        "price_table_source": price_source,
        "strict_all": args.strict_all,
        "formula_dir": str(args.formula_dir),
        "server_repo": str(args.server_repo) if args.server_repo else None,
        "server_hashes_summary": hash_summary,
        "server_hashes": server_hashes,
        "high_tier_prd_curves": {
            "SoloEconomy": {"levels": "15..19", "targets": list(SOLO_HIGH_TIER_TARGETS), "caps": list(SOLO_HIGH_TIER_CAPS)},
            "EnhanceService": {"levels": "15..19", "targets": list(SERVICE_HIGH_TIER_TARGETS), "caps": list(SERVICE_HIGH_TIER_CAPS)},
        },
        "total_vectors": sum(b["vectors"] for b in formulas.values()),
        "in_lock_failures": blocking_fail,
        "out_of_lock_failures": out_lock_fail,
        "passed": passed,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "formulas": formulas,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-repo", type=Path, default=None, help="Path to kritika_zero for live JDK 21 oracle")
    parser.add_argument("--formula-dir", type=Path, default=DEFAULT_FORMULA_DIR, help="Formula Lua directory")
    parser.add_argument("--strict-all", action="store_true", help="Fail on out-of-lock upstream drift too")
    parser.add_argument("--json-out", type=Path, default=None, help="Write JSON summary report to this path")
    args = parser.parse_args(argv)
    report = build_report(args)
    text = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
