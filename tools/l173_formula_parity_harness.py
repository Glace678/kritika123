#!/usr/bin/env python3
# 【模块职责】在 L173 写锁内执行五份核心 Lua 公式跨端对表门禁，并冻结 ZenithImpact 四项契约检测与补丁规格。
# 【上游入口与下游输出】命令行独立运行；优先通过 liblua5.4.so.0 实跑 Resource/Common/Script/Formula/*.lua 并输出 JSON 汇总。
# 【线程模型与不变量】单进程确定性纯计算，只读源码与资源，不改仓库文件；默认锁内 3 公式零偏差放行，--strict-all 全量阻断。
# 【安全修改指南（供人类与轻量 AI 阅读）】严禁擅自改动原版伤害/成长系数或越锁修改 ZenithImpact.lua；改动后验证默认与 --strict-all 双模式。
"""L173 5-formula Lua/Java parity gate with 4 frozen ZenithImpact contracts."""

from __future__ import annotations

import argparse, ctypes as C, itertools, json, math, random, sys, time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FORMULA_DIR = REPO_ROOT / "Resource/Common/Script/Formula"
MIN_DAMAGE_PLUS_RATE, DOUBLE_MIN_NORMAL = -0.99, sys.float_info.min
GRADES = ("LOW", "MIDDLE", "HIGH", "RARE", "RARE1", "RARE2", "RARE3", "LEGENDARY", "MYTH", "HEAVEN")
GRADE_MULT = dict(zip(GRADES, (1, 2, 3, 4, 4, 4, 4, 5, 6, 7)))
GRADE_RATE = dict(zip(GRADES, (1.0, 1.2, 1.5, 2.0, 2.1, 2.3, 2.5, 2.5, 2.5, 2.5)))
CATEGORIES = ("COMMON", "CONSUME", "MATERIAL", "EQUIPMENT", "WEAPON", "ARMOR", "ACCESSORY", "", "OTHER")
CAT_MULT = {"COMMON": 1, "CONSUME": 1, "MATERIAL": 1, "EQUIPMENT": 2, "WEAPON": 2, "ARMOR": 2, "ACCESSORY": 2}
PRD_TARGETS = (1.0, 0.96, 0.92, 0.88, 0.84, 0.80, 0.75, 0.55, 0.46, 0.38, 0.30, 0.22, 0.15, 0.11, 0.08)
PRD_CAPS = (1, 2, 2, 2, 2, 2, 2, 3, 4, 4, 5, 7, 10, 13, 18)
GROWTH_BANDS = (
    (1, 15, 85, 310, 1200, 4500), (16, 35, 350, 1280, 5000, 16500),
    (36, 55, 1400, 3950, 18000, 48000), (56, 65, 4200, 8200, 52000, 96000), (66, 70, 8800, 14500, 105000, 168000),
)
HALLOWEEN_UNITS = {
    "15": (290, 414, 592, 846, 1208), "30": (580, 828, 1182, 1690, 2414),
    "40": (772, 1104, 1576, 2252, 3218), "50": (966, 1380, 1970, 2816, 4022), "60": (2318, 3312, 4730, 6756, 9652),
}
CATEGORY_PLAN = (
    ("normal", 1800, 173001), ("damage_minus_rate", 300, 173002), ("sub_one_damage", 250, 173003),
    ("zero_attack_dual_pm", 150, 173004), ("negative_damage_plus_rate", 20, 173005),
)
IMPACT_METRICS = ("power", "skill", "defense", "criticalScale", "element", "tactical", "chance", "criticalLimit")
FROZEN_FIX_CONTRACT = (
    {"id": "zero_attack_dual_pm", "lua_lines": "Resource/Common/Script/Formula/ZenithImpact.lua:L10-L22",
     "java_source": "PlayerStatusCalculator.java:L85-L99; ZenithImpact.java:L117-L125",
     "change": "Remove early assert(base > 0) at L12 so dual physical/magical merge runs first; keep assert(result > 0) at L20."},
    {"id": "negative_damage_plus_rate", "lua_lines": "Resource/Common/Script/Formula/ZenithImpact.lua:L18-L21",
     "java_source": "ZenithImpact.java:L17, L115-L146",
     "change": "Mirror safeZenithPower: when effective <= 0 clamp gain to math.max(-0.99, gain), re-evaluate, else fall back to math.max(2.2250738585072014e-308, base * (1 + -0.99))."},
    {"id": "damage_minus_rate", "lua_lines": "Resource/Common/Script/Formula/ZenithImpact.lua:L99-L105",
     "java_source": "ZenithImpact.java:L166-L169",
     "change": "After L99 read minusRate = finite(target.damageMinusRate or 0); if minusRate > 1e-10 multiply value by math.max(0, 1 - minusRate)."},
    {"id": "sub_one_damage", "lua_lines": "Resource/Common/Script/Formula/ZenithImpact.lua:L110",
     "java_source": "ZenithImpact.java:L179",
     "change": "Replace amount = math.floor(value) at L110 with amount = math.max(1, math.floor(value))."},
)
ENHANCE_SHIM = (
    "if not math.tanh then math.tanh = function(x) local e=math.exp(2*x); return (e-1)/(e+1) end end\n"
    "function __l173_enhance_fee(name, lv, enh) return _G[name]({ GetLevel = function() return lv end, GetEnhanceLevel = function() return enh end }) end\n"
)


class Lua54Runner:
    """Thin ctypes bridge over system liblua5.4.so.0 for isolated formula execution."""

    def __init__(self):
        self.lib = C.CDLL("liblua5.4.so.0")
        vp, ci, cs, cp, cd, cl = C.c_void_p, C.c_int, C.c_size_t, C.c_char_p, C.c_double, C.c_longlong
        for name, args, res in (
            ("luaL_newstate", [], vp), ("luaL_openlibs", [vp], None), ("lua_close", [vp], None),
            ("luaL_loadbufferx", [vp, cp, cs, cp, cp], ci), ("lua_pcallk", [vp, ci, ci, ci, vp, vp], ci),
            ("lua_settop", [vp, ci], None), ("lua_getglobal", [vp, cp], ci), ("lua_setglobal", [vp, cp], None),
            ("lua_getfield", [vp, ci, cp], ci), ("lua_setfield", [vp, ci, cp], None),
            ("lua_rawgeti", [vp, ci, cl], ci), ("lua_rawseti", [vp, ci, cl], None), ("lua_createtable", [vp, ci, ci], None),
            ("lua_pushnil", [vp], None), ("lua_pushboolean", [vp, ci], None), ("lua_pushnumber", [vp, cd], None),
            ("lua_pushlstring", [vp, cp, cs], None), ("lua_type", [vp, ci], ci), ("lua_toboolean", [vp, ci], ci),
            ("lua_tonumberx", [vp, ci, C.POINTER(ci)], cd), ("lua_tolstring", [vp, ci, C.POINTER(cs)], cp),
        ):
            fn = getattr(self.lib, name)
            fn.argtypes = args
            if res is not None:
                fn.restype = res
        self.state = self.lib.luaL_newstate()
        if not self.state:
            raise RuntimeError("Failed to allocate Lua 5.4 state")
        self.lib.luaL_openlibs(self.state)
        self.exec_source("__shim__", ENHANCE_SHIM)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        if self.state:
            self.lib.lua_close(self.state)
            self.state = None

    def _pop_error(self):
        sz = C.c_size_t()
        ptr = self.lib.lua_tolstring(self.state, -1, C.byref(sz))
        msg = C.string_at(ptr, sz.value).decode("utf-8", "replace") if ptr else "<lua error>"
        self.lib.lua_settop(self.state, 0)
        return msg

    def exec_source(self, name, source, store_global=None):
        raw = source.encode("latin1")
        if self.lib.luaL_loadbufferx(self.state, raw, len(raw), name.encode("utf-8"), None):
            raise RuntimeError(f"Lua load failed ({name}): {self._pop_error()}")
        if self.lib.lua_pcallk(self.state, 0, 1 if store_global else 0, 0, None, None):
            raise RuntimeError(f"Lua exec failed ({name}): {self._pop_error()}")
        if store_global:
            self.lib.lua_setglobal(self.state, store_global.encode("utf-8"))

    def load_file(self, path, store_global=None):
        raw = path.read_bytes()
        self.exec_source(path.name, (raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw).decode("latin1"), store_global)

    def _push(self, value):
        if value is None:
            return self.lib.lua_pushnil(self.state)
        if isinstance(value, bool):
            return self.lib.lua_pushboolean(self.state, int(value))
        if isinstance(value, (int, float)):
            return self.lib.lua_pushnumber(self.state, float(value))
        if isinstance(value, str):
            raw = value.encode("utf-8")
            return self.lib.lua_pushlstring(self.state, raw, len(raw))
        if isinstance(value, dict):
            self.lib.lua_createtable(self.state, 0, len(value))
            for k, v in value.items():
                self._push(v)
                self.lib.lua_rawseti(self.state, -2, k) if isinstance(k, int) else self.lib.lua_setfield(self.state, -2, str(k).encode("utf-8"))
            return None
        raise TypeError(f"Unsupported Lua value: {type(value).__name__}")

    def _read_value(self, idx):
        kind = self.lib.lua_type(self.state, idx)
        if kind == 1:
            return bool(self.lib.lua_toboolean(self.state, idx))
        if kind == 3:
            return float(self.lib.lua_tonumberx(self.state, idx, C.byref(C.c_int())))
        if kind == 4:
            sz = C.c_size_t()
            ptr = self.lib.lua_tolstring(self.state, idx, C.byref(sz))
            return C.string_at(ptr, sz.value).decode("utf-8", "replace")
        return None

    def _read_keys(self, keys, drop_none=False):
        out = {}
        for key in keys:
            self.lib.lua_rawgeti(self.state, -1, key) if isinstance(key, int) else self.lib.lua_getfield(self.state, -1, key.encode("utf-8"))
            val = self._read_value(-1)
            self.lib.lua_settop(self.state, -2)
            if val is not None or not drop_none:
                out[key] = val
        self.lib.lua_settop(self.state, 0)
        return out

    def call(self, fn_name, *args, nret=1, fields=None):
        self.lib.lua_getglobal(self.state, fn_name.encode("utf-8"))
        for arg in args:
            self._push(arg)
        if self.lib.lua_pcallk(self.state, len(args), nret, 0, None, None):
            raise RuntimeError(self._pop_error())
        if fields is not None:
            return self._read_keys(fields)
        vals = tuple(self._read_value(-nret + i) for i in range(nret))
        self.lib.lua_settop(self.state, 0)
        return vals[0] if nret == 1 else vals

    def read_table(self, global_name, keys):
        self.lib.lua_getglobal(self.state, global_name.encode("utf-8"))
        return self._read_keys(keys, drop_none=True)


class _Tracker:
    def __init__(self, sample_limit=3):
        self.total = self.matched = self.drift = self.crash = 0
        self.samples, self.limit = [], sample_limit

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

    def run(self, fn, check, sample_ok, sample_err):
        try:
            got = fn()
            self.record(check(got), sample_ok(got))
        except RuntimeError as exc:
            self.record(False, sample_err(str(exc)), crashed=True)

    def report(self, name, write_locked):
        return {"file": name, "write_locked": write_locked, "total": self.total, "matched": self.matched, "drift": self.drift, "crash": self.crash, "samples": self.samples, "status": "pass" if (self.drift == 0 and self.crash == 0) else "drift_detected"}

def _clamp(val, low, high):
    return max(low, min(high, val))


def _solve_prd_slope(target, cap):
    if target == 1.0:
        return 1.0
    lo, hi, goal = 0.0, 1.0, 1.0 / target
    for _ in range(64):
        mid, mean = (lo + hi) / 2.0, 1.0
        for step in range(cap - 1, 0, -1):
            mean = 1.0 + max(0.0, 1.0 - step * mid) * mean
        lo, hi = (mid, hi) if mean > goal else (lo, mid)
    return (lo + hi) / 2.0


def _check_get_price(formula_dir):
    tr, levels = _Tracker(), (-20, 0, 1, 15, 35, 55, 65, 70, 100, 150, 151, 200)
    with Lua54Runner() as lua:
        lua.load_file(formula_dir / "GetPrice.lua")
        for lv, gr, cat in itertools.product(levels, (*GRADES, "rare", None, "UNKNOWN"), (*CATEGORIES, "equipment", None)):
            want = _clamp(math.floor(lv), 1, 150) * GRADE_MULT.get((gr or "").upper(), 1) * CAT_MULT.get((cat or "").upper(), 0)
            tr.run(lambda: lua.call("GetSellPrice", lv, gr, cat), lambda g: g == want, lambda g: {"args": [lv, gr, cat], "lua": g, "java": want}, lambda e: {"args": [lv, gr, cat], "error": e})
    return tr.report("GetPrice.lua", True)


def _check_enhance(formula_dir):
    tr, slopes = _Tracker(), [_solve_prd_slope(PRD_TARGETS[lv], PRD_CAPS[lv]) for lv in range(15)]
    with Lua54Runner() as lua:
        lua.load_file(formula_dir / "Enhance.lua")
        for lv, enh in itertools.product((-5, 0, 1, 30, 70, 150, 180), (-1, 0, 5, 10, 15, 20, 22)):
            want = 10 + 2 * _clamp(lv, 1, 150) + 5 * (_clamp(enh, 0, 20) ** 2)
            tr.run(
                lambda: (lua.call("__l173_enhance_fee", "GetEnhanceFee", lv, enh), lua.call("__l173_enhance_fee", "GetLightEnhanceFee", lv, enh), lua.call("GetIncreaseLightEnhanceSuccessRate", {}, 0)),
                lambda g: g == (want, want, 0), lambda g: {"kind": "fee", "args": [lv, enh], "lua": g[0], "java": want}, lambda e: {"kind": "fee", "args": [lv, enh], "error": e},
            )
        for lv, misses in itertools.product(range(15), range(19)):
            cap = PRD_CAPS[lv]
            wp = 1.0 if misses >= cap - 1 else min(1.0, (misses + 1) * slopes[lv])
            wc = 1.0 if cap == 1 else min(1.0, misses / (cap - 1))
            wb, wo = math.floor(10000 * wp + 0.5), _clamp(10000 - 420 * _clamp(lv, 0, 20) + 1000 * _clamp(misses, 0, 10), 1800, 10000)
            tr.run(
                lambda: (lua.call("SoloZenithEnhanceChance", lv, misses), lua.call("SoloZenithEnhanceCharge", lv, misses), lua.call("SoloEnhanceChanceBasisPoints", lv, misses, True), lua.call("SoloEnhanceChanceBasisPoints", lv, misses, False)),
                lambda g: abs(g[0] - wp) <= 1e-12 and abs(g[1] - wc) <= 1e-12 and g[2] == wb and g[3] == wo,
                lambda g: {"kind": "prd", "args": [lv, misses], "lua": g[0], "java": wp}, lambda e: {"kind": "prd", "args": [lv, misses], "error": e},
            )
    return tr.report("Enhance.lua", True)


def _resolve_price_table(formula_dir, server_repo):
    candidates = [formula_dir / "PriceTable.lua"] + [
        b / "resource-minimal/Common/Script/Formula/PriceTable.lua"
        for b in (server_repo, REPO_ROOT.parent / "kritika_zero", Path("/app/kritika_zero")) if b
    ]
    for path in candidates:
        if path.is_file():
            raw = path.read_bytes()
            return (raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw).decode("latin1"), str(path)
    lines = ["ItemPriceRateByGrade = {}; EquipmentPrice = {}; CommonItemPrice = {};"]
    lines += [f'ItemPriceRateByGrade["{g}"] = {r};' for g, r in GRADE_RATE.items()]
    lines += [f"EquipmentPrice[{lv}] = {500.0 + 120.0 * lv}; CommonItemPrice[{lv}] = {100.0 + 15.0 * lv};" for lv in range(1, 151)]
    return "\n".join(lines) + "\n", "builtin_baseline"


def _ref_disassemble_fee(item_id, lv, grade, tables):
    common, equip, rates = tables["CommonItemPrice"], tables["EquipmentPrice"], tables["ItemPriceRateByGrade"]
    if "Event_Halloween_TreasureBox_" in item_id:
        units = next((u for b, vs in HALLOWEEN_UNITS.items() for i, u in enumerate(vs, 1) if f"{b}_{i}" in item_id), None)
        if units is not None:
            return max(1, math.floor(common[1]) * units)
    if "Treasure_Rg07" in item_id:
        return 6000
    if "TreasureBox" in item_id or "StageBox_RgEx_St07" in item_id:
        return max(1, 10 * math.floor(common[lv]))
    if "CraftGamble" in item_id:
        return max(1, math.floor(common[lv]))
    if any(tag in item_id for tag in ("GoldGamble", "LottoGamble", "MedalGamble")):
        return 10
    base = math.floor(equip[lv] * rates["LEGENDARY"] * 1.2) if (lv >= 65 and grade != "RARE") else 1
    return max(1, math.floor(base / 1.2 * rates[grade] / rates["LEGENDARY"] * 0.3))


def _check_disassemble(formula_dir, server_repo):
    price_src, price_source = _resolve_price_table(formula_dir, server_repo)
    tr = _Tracker()
    cases = [("regular-equipment", lv, gr) for lv in range(1, 151) for gr in GRADES]
    cases += [(f"Event_Halloween_TreasureBox_{b}_{t}", 65, gr) for b in HALLOWEEN_UNITS for t in range(1, 6) for gr in GRADES]
    cases += [(i, lv, gr) for i in ("Treasure_Rg07", "TreasureBox", "StageBox_RgEx_St07", "CraftGamble", "GoldGamble") for lv in (1, 64, 65, 70, 150) for gr in GRADES]
    edges = ((None, 65, "RARE"), ("regular-equipment", 0, "RARE"), ("regular-equipment", 151, "LEGENDARY"), ("regular-equipment", 65.5, "UNKNOWN"), ("TreasureBox", None, None))
    with Lua54Runner() as lua:
        lua.exec_source("PriceTable.lua", price_src)
        tables = {"CommonItemPrice": lua.read_table("CommonItemPrice", range(1, 151)), "EquipmentPrice": lua.read_table("EquipmentPrice", range(1, 151)), "ItemPriceRateByGrade": lua.read_table("ItemPriceRateByGrade", GRADES)}
        lua.load_file(formula_dir / "GetDisassembleFee.lua")
        for iid, lv, gr in cases:
            want = _ref_disassemble_fee(iid, lv, gr, tables)
            tr.run(lambda: lua.call("GetDisassembleFee", iid, lv, gr), lambda g: g == want, lambda g: {"args": [iid, lv, gr], "lua": g, "java": want}, lambda e: {"args": [iid, lv, gr], "error": e})
        for iid, lv, gr in edges:
            tr.run(lambda: lua.call("GetDisassembleFee", iid, lv, gr), lambda g: isinstance(g, float) and math.isfinite(g) and g >= 1 and math.floor(g) == g, lambda g: {"edge": [iid, lv, gr], "lua": g}, lambda e: {"edge": [iid, lv, gr], "error": e})
    rep = tr.report("GetDisassembleFee.lua", True)
    rep["price_table_source"] = price_source
    return rep


def _check_zenith_growth(formula_dir):
    tr = _Tracker()
    with Lua54Runner() as lua:
        lua.load_file(formula_dir / "ZenithGrowth.lua", store_global="__zenith_growth")
        for lv in range(1, 151):
            bounded = min(lv, 70)
            lo, hi, a0, a1, h0, h1 = next(b for b in GROWTH_BANDS if bounded <= b[1])
            prog = (bounded - lo) / (hi - lo)
            want = (math.floor(a0 + (a1 - a0) * (prog + prog ** 1.68) / 2.0 + 0.5), math.floor(h0 + (h1 - h0) * (prog + prog ** 1.75) / 2.0 + 0.5))
            tr.run(lambda: lua.call("__zenith_growth", lv, nret=2), lambda g: tuple(int(x) for x in g) == want, lambda g: {"level": lv, "lua": g, "java": want}, lambda e: {"level": lv, "error": e})
    return tr.report("ZenithGrowth.lua", False)


def _ref_safe_zenith_power(source):
    base = source["attack"]
    if source["physical"] > 0 and source["magical"] > 0:
        base = max(source["physical"], source["magical"]) + 0.15 * min(source["physical"], source["magical"])
    rate, tier, plus = source["gain"], source["tier"] * source["tierRate"], source["fixed"]
    effective = base * (1.0 + rate) + tier + plus
    if math.isfinite(effective) and effective > 0:
        return effective
    adjusted = base * (1.0 + max(MIN_DAMAGE_PLUS_RATE, rate)) + tier + plus
    if math.isfinite(adjusted) and adjusted > 0:
        return adjusted
    return max(DOUBLE_MIN_NORMAL, base * (1.0 + MIN_DAMAGE_PLUS_RATE))


def _ref_elem(elements):
    if not elements:
        return 1.0
    best = max(pair["attack"] - pair["resistance"] for pair in elements.values())
    return 240.0 / (240.0 - best) if best < 0 else 1.0 + best / (240.0 + 0.45 * best)


def _ref_zenith_impact(source, target, attack, tables, draw):
    power = _ref_safe_zenith_power(source)
    half = 450.0 + 38.0 * source["level"] + 1.45 * source["level"] * source["level"]
    defense = half / (half + max(0.0, target["armor"]) * (tables["armor"] / (tables["armor"] + max(0.0, source["penetration"]))))
    rating = lambda v, s: max(s["lower"], min(s["base"] + (v / s["required"] - 1.0) * s["slope"], s["upper"]))
    raw = max(0.0, rating(source["critical"], tables["critical"]) - rating(target["evade"], tables["evade"]) + source["criticalBonus"])
    chance = raw if raw <= 0.65 else min(math.nextafter(0.90, 0.0), 0.65 + 0.25 * math.tanh((raw - 0.65) / 0.30))
    total = max(0.0, source["criticalDamage"] - 1.5 + source["monsterCritical"] + 1.5 * (raw - chance))
    limit = min(math.nextafter(2.65, 0.0), 1.5 + 1.15 * (total / (total + 1.4)))
    is_crit = draw < chance
    crit_scale, elem = (limit if is_crit else 1.0), _ref_elem(attack["elements"])
    tact = 1.0 + sum(b for k, b in (("back", 0.14), ("counter", 0.18), ("air", 0.10), ("broken", 0.40)) if attack[k])
    val = power * attack["skill"] * defense * crit_scale * elem * tact
    minus_rate = target.get("damageMinusRate", 0.0)
    if minus_rate > 1e-10:
        val *= max(0.0, 1.0 - minus_rate)
    if attack["reduce"]:
        val *= 0.1
    if attack["guard"]:
        val *= 0.01
    return {
        "power": power, "skill": attack["skill"], "defense": defense, "criticalScale": crit_scale, "element": elem,
        "tactical": tact, "chance": chance, "criticalLimit": limit, "critical": is_crit, "amount": max(1, math.floor(val)),
    }


def _apply_impact_category(category, rng, idx, source, target, attack):
    if category == "damage_minus_rate":
        target["damageMinusRate"], attack["guard"], attack["reduce"] = round(rng.uniform(0.15, 1.0), 4), False, False
        return
    if category == "sub_one_damage":
        source.update({"attack": float(rng.randint(5, 40)), "physical": 0.0, "magical": 0.0, "gain": 0.0, "tier": 0.0, "fixed": 0.0})
        target["armor"] = float(rng.randint(80000, 300000))
        attack.update({"skill": 0.05, "guard": True, "reduce": True})
        return
    if category == "zero_attack_dual_pm":
        source.update({"attack": 0.0, "physical": float(rng.randint(1200, 30000)), "magical": float(rng.randint(1200, 30000))})
        attack["guard"] = attack["reduce"] = False
        return
    if category == "negative_damage_plus_rate":
        fixed = 0.0 if idx < 15 else -round(source["attack"] * 0.05, 2)
        source.update({"gain": round(-1.0 - rng.uniform(0.0, 4.0), 4), "tier": 0.0, "fixed": fixed})
        attack["guard"] = attack["reduce"] = False


def _build_impact_vector(category, seed, idx):
    rng, lv, tlv, flags = random.Random(seed * 1000003 + idx), 1 + (idx % 70), 1 + ((idx * 7) % 70), idx % 64
    source = {
        "level": lv, "attack": float(rng.randint(800, 45000)), "physical": float(rng.choice((0, rng.randint(500, 40000)))),
        "magical": float(rng.choice((0, rng.randint(500, 40000)))), "gain": round(rng.uniform(0.0, 1.2), 4),
        "tier": float(rng.randint(0, 1500)), "tierRate": round(rng.uniform(0.2, 1.0), 4), "fixed": float(rng.randint(0, 800)),
        "penetration": float(rng.randint(0, 5000)), "critical": float(rng.randint(0, 3000)),
        "criticalBonus": round(rng.uniform(0.0, 0.8), 4), "criticalDamage": round(rng.uniform(1.5, 2.4), 4), "monsterCritical": round(rng.uniform(0.0, 0.5), 4),
    }
    target = {"armor": float(rng.randint(0, 6000)), "evade": float(rng.randint(0, 1200)), "damageMinusRate": 0.0}
    elems = {i: {"attack": float(rng.randint(0, 300)), "resistance": float(rng.randint(0, 250))} for i in range(1, (idx % 3) + 1)}
    attack = {"skill": round(rng.uniform(0.5, 12.0), 4), "back": bool(flags & 1), "counter": bool(flags & 2), "air": bool(flags & 4), "broken": bool(flags & 8), "guard": bool(flags & 16), "reduce": bool(flags & 32), "elements": elems}
    tables = {
        "armor": 300.0 + 35.0 * lv + 0.9 * lv * lv,
        "critical": {"required": 200.0 + 18.0 * tlv, "base": 0.12, "slope": 0.15, "lower": 0.0, "upper": 1.2},
        "evade": {"required": 180.0 + 16.0 * lv, "base": 0.05, "slope": 0.10, "lower": 0.0, "upper": 0.5},
    }
    _apply_impact_category(category, rng, idx, source, target, attack)
    return source, target, attack, tables, round(rng.uniform(0.0, 1.0), 6)


def _run_impact_category(lua, fields, name, count, seed):
    tr = _Tracker(sample_limit=2)
    for idx in range(count):
        src, tgt, atk, tbls, draw = _build_impact_vector(name, seed, idx)
        want = _ref_zenith_impact(src, tgt, atk, tbls, draw)
        tr.run(
            lambda: lua.call("__zenith_impact", src, tgt, atk, tbls, draw, fields=fields),
            lambda g: int(g["amount"]) == want["amount"] and bool(g["critical"]) == want["critical"] and all(abs(float(g[k]) - float(want[k])) <= 1e-9 for k in IMPACT_METRICS),
            lambda g: {"index": idx, "lua_amount": int(g["amount"]), "java_amount": want["amount"]},
            lambda e: {"index": idx, "error": e, "java_amount": want["amount"]},
        )
    return {"total": tr.total, "matched": tr.matched, "drift": tr.drift, "crash": tr.crash, "samples": tr.samples}


def _check_zenith_impact(formula_dir):
    fields = (*IMPACT_METRICS, "critical", "amount")
    with Lua54Runner() as lua:
        lua.load_file(formula_dir / "ZenithImpact.lua", store_global="__zenith_impact")
        cats = {name: _run_impact_category(lua, fields, name, count, seed) for name, count, seed in CATEGORY_PLAN}
    tot, mat = sum(c["total"] for c in cats.values()), sum(c["matched"] for c in cats.values())
    drf, crs = sum(c["drift"] for c in cats.values()), sum(c["crash"] for c in cats.values())
    return {"file": "ZenithImpact.lua", "write_locked": False, "total": tot, "matched": mat, "drift": drf, "crash": crs, "status": "pass" if (drf == 0 and crs == 0) else "drift_detected", "categories": cats, "frozen_fix_contract": list(FROZEN_FIX_CONTRACT)}

def run_harness(formula_dir=DEFAULT_FORMULA_DIR, server_repo=None, strict_all=False):
    started = time.perf_counter()
    results = [_check_get_price(formula_dir), _check_enhance(formula_dir), _check_disassemble(formula_dir, server_repo), _check_zenith_growth(formula_dir), _check_zenith_impact(formula_dir)]
    by_name = {item["file"]: item for item in results}
    locked_ok = all(by_name[n]["drift"] == 0 and by_name[n]["crash"] == 0 for n in ("GetPrice.lua", "Enhance.lua", "GetDisassembleFee.lua"))
    growth_ok = by_name["ZenithGrowth.lua"]["drift"] == 0 and by_name["ZenithGrowth.lua"]["crash"] == 0
    impact = by_name["ZenithImpact.lua"]
    normal_ok = impact["categories"]["normal"]["drift"] == 0 and impact["categories"]["normal"]["crash"] == 0
    passed = (locked_ok and growth_ok and impact["drift"] == 0 and impact["crash"] == 0) if strict_all else (locked_ok and normal_ok)
    warnings = [f"Out-of-lock ZenithImpact.lua has {impact['drift']} drifts and {impact['crash']} crashes across 4 frozen contracts."] if (impact["drift"] or impact["crash"]) else []
    return {"mode": "strict_all" if strict_all else "l173_write_lock", "lua_runtime": "liblua5.4.so.0", "passed": passed, "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2), "formula_dir": str(formula_dir), "warnings": warnings, "formulas": results, "zenith_impact": {k: impact[k] for k in ("total", "matched", "drift", "crash", "categories", "frozen_fix_contract")}}

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--strict-all", action="store_true", help="Fail on any drift or crash across all 5 formulas")
    p.add_argument("--formula-dir", type=Path, default=DEFAULT_FORMULA_DIR, help="Formula directory path")
    p.add_argument("--server-repo", type=Path, default=None, help="Optional kritika_zero repository path")
    p.add_argument("--output", type=Path, default=None, help="Optional JSON report output path")
    args = p.parse_args(argv)
    report = run_harness(args.formula_dir.resolve(), args.server_repo, strict_all=args.strict_all)
    encoded = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)
    return 0 if report["passed"] else 1

if __name__ == "__main__":
    sys.exit(main())
