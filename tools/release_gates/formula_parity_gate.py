#!/usr/bin/env python3
# 【模块职责】发布门禁：基于 liblua5.4 对 ZenithGrowth 与 ZenithImpact 四象限边界矩阵执行双端对表与红灯阻断。
# 【上游入口与下游输出】命令行传入 --server-repo 执行；输出 JSON 汇总与分象限反例，存在任意漂移或异常即返回非零退出码。
# 【线程模型与不变量】单进程隔离 Lua 5.4 状态与临时 Java 编译目录，只读客户端 Lua 与服务端 Java，不修改仓库任何公式文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】严禁吞错放行或修改原版公式；变更后运行 test_l197_formula_parity_gate.py 与实测验收。
"""Release gate for ZenithGrowth.lua (151) and ZenithImpact.lua (320 four-quadrant) parity."""

from __future__ import annotations

import argparse
import ctypes as C
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FORMULA_DIR = REPO_ROOT / "Resource/Common/Script/Formula"
INT32_MAX, FLOAT_TOL, MIN_DAMAGE_PLUS_RATE = 2147483647, 1e-9, -0.99
IMPACT_METRICS = ("power", "skill", "defense", "criticalScale", "element", "tactical", "chance", "criticalLimit")
QUADRANT_ORDER = ("normal", "damage_minus_rate", "sub_one_floor", "neg_gain_debuff")
GROWTH_BANDS = (
    (1, 15, 85, 310, 1200, 4500), (16, 35, 350, 1280, 5000, 16500),
    (36, 55, 1400, 3950, 18000, 48000), (56, 65, 4200, 8200, 52000, 96000),
    (66, 70, 8800, 14500, 105000, 168000),
)
MINIMAL_DIFFICULTY_XML = (
    '<Root><StageDifficultySettings><item><Id value="NORMAL"/>'
    "<StatusIncreaseRate/></item></StageDifficultySettings></Root>\n"
)
JAVA_PROBE_SOURCE = r"""package org.jfzr.combat;
import java.io.*; import java.nio.charset.StandardCharsets; import java.nio.file.Path; import java.util.*;
import org.jfzr.combat.DamageFormulaEngine.*; import org.jfzr.game.ZenithGrowth;
public final class L197FormulaGateProbe {
  static final String[] ELEMS = {"None", "Fire", "Ice Fire"};
  static final String[] SRC_K = {"AttackPower","PhysicalAttackPower","MagicAttackPower","DamagePlusRate",
    "TierAttackPower","TierAdjustmentRate","DamagePlus","PenetrationRating","CriticalRating","CriticalBonusRate",
    "CriticalDamageRate","CriticalDamageRatePlusToMonster","ElementalEnchantFireLevel","ElementalEnchantIceLevel"};
  static final int[] SRC_I = {4,5,6,7,8,9,10,13,14,16,17,18,19,24};
  public static void main(String[] args) throws Exception {
    FormulaTables tables = FormulaTables.load(Path.of(args[0]));
    try (var r = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
      for (String line; (line = r.readLine()) != null; ) {
        String[] p = line.split("\t", -1);
        if ("G".equals(p[0])) {
          var b = ZenithGrowth.at(Integer.parseInt(p[1]));
          System.out.println("G\t" + p[1] + "\t" + b.attack() + "\t" + b.hp());
        } else if ("I".equals(p[0])) { evalImpact(tables, p); }
      }
    }
  }
  static void evalImpact(FormulaTables tables, String[] p) {
    Map<String, Double> src = new HashMap<>(), dst = new HashMap<>();
    for (int i = 0; i < SRC_K.length; i++) src.put(SRC_K[i], Double.parseDouble(p[SRC_I[i]]));
    int bits = Integer.parseInt(p[21]);
    dst.put("Armor", Double.parseDouble(p[12])); dst.put("EvadeCriticalRating", Double.parseDouble(p[15]));
    dst.put("Resist_Fire", Double.parseDouble(p[20])); dst.put("Resist_Ice", Double.parseDouble(p[25]));
    dst.put("Airborne", (double) (bits & 4)); dst.put("DamageMinusRate", Double.parseDouble(p[26]));
    Attack atk = new Attack(Double.parseDouble(p[11]), (bits & 1) != 0, (bits & 16) != 0,
        ELEMS[Integer.parseInt(p[23])], "", false, (bits & 2) != 0, (bits & 32) != 0, (bits & 8) != 0);
    var res = ZenithImpact.evaluate(tables, new Actor(Integer.parseInt(p[2]), true, "PLAYER", src),
        new Actor(Integer.parseInt(p[3]), false, "BOSS", dst), atk, Double.parseDouble(p[22]));
    System.out.println("I\t" + p[1] + "\t" + res.power() + "\t" + res.skill() + "\t" + res.defense() + "\t"
        + res.criticalScale() + "\t" + res.element() + "\t" + res.tactical() + "\t" + res.chance() + "\t"
        + res.criticalLimit() + "\t" + (res.critical() ? 1 : 0) + "\t" + res.amount());
  }
}
"""


class Lua54FormulaRunner:
    """Executes ZenithGrowth.lua and ZenithImpact.lua via liblua5.4 C API."""

    def __init__(self, formula_dir: Path):
        self.lib = C.CDLL("liblua5.4.so.0")
        self._bind_api()
        self.state = self.lib.luaL_newstate()
        if not self.state:
            raise RuntimeError("Failed to allocate Lua 5.4 state")
        self.lib.luaL_openlibs(self.state)
        shim = (
            b"if math.tanh == nil then math.tanh = function(x) local e = math.exp(-2*math.abs(x)); "
            b"local t = (1-e)/(1+e); if x < 0 then return -t end return t end end"
        )
        if self.lib.luaL_loadbufferx(self.state, shim, len(shim), b"@compat", None) or self.lib.lua_pcallk(self.state, 0, 0, 0, None, None):
            raise RuntimeError(self._pop_error())
        self._load_module(formula_dir / "ZenithGrowth.lua", "__zenith_growth")
        self._load_module(formula_dir / "ZenithImpact.lua", "__zenith_impact")

    def _bind_api(self):
        vp, ci, cd, cp, sz = C.c_void_p, C.c_int, C.c_double, C.c_char_p, C.c_size_t
        specs = (
            ("luaL_newstate", [], vp), ("luaL_openlibs", [vp], None), ("lua_close", [vp], None),
            ("luaL_loadbufferx", [vp, cp, sz, cp, cp], ci), ("lua_pcallk", [vp, ci, ci, ci, vp, vp], ci),
            ("lua_setglobal", [vp, cp], None), ("lua_getglobal", [vp, cp], ci),
            ("lua_createtable", [vp, ci, ci], None), ("lua_setfield", [vp, ci, cp], None),
            ("lua_getfield", [vp, ci, cp], ci), ("lua_rawseti", [vp, ci, C.c_longlong], None),
            ("lua_pushnumber", [vp, cd], None), ("lua_pushboolean", [vp, ci], None),
            ("lua_tonumberx", [vp, ci, C.POINTER(ci)], cd), ("lua_toboolean", [vp, ci], ci),
            ("lua_tolstring", [vp, ci, C.POINTER(sz)], cp), ("lua_settop", [vp, ci], None),
        )
        for name, argtypes, restype in specs:
            fn = getattr(self.lib, name)
            fn.argtypes = argtypes
            if restype is not None:
                fn.restype = restype

    def _load_module(self, path: Path, global_name: str):
        raw = path.read_bytes()
        if self.lib.luaL_loadbufferx(self.state, raw, len(raw), f"@{path.name}".encode("utf-8"), None):
            raise RuntimeError(f"Lua load failed for {path.name}: {self._pop_error()}")
        if self.lib.lua_pcallk(self.state, 0, 1, 0, None, None):
            raise RuntimeError(f"Lua init failed for {path.name}: {self._pop_error()}")
        self.lib.lua_setglobal(self.state, global_name.encode("utf-8"))

    def _pop_error(self) -> str:
        size = C.c_size_t()
        ptr = self.lib.lua_tolstring(self.state, -1, C.byref(size))
        msg = C.string_at(ptr, size.value).decode("utf-8", "replace") if ptr else "<non-string error>"
        self.lib.lua_settop(self.state, 0)
        return msg

    def _push_value(self, value):
        if isinstance(value, bool):
            self.lib.lua_pushboolean(self.state, 1 if value else 0)
            return
        if isinstance(value, (int, float)):
            self.lib.lua_pushnumber(self.state, float(value))
            return
        if isinstance(value, list):
            self.lib.lua_createtable(self.state, len(value), 0)
            for idx, item in enumerate(value, start=1):
                self._push_value(item)
                self.lib.lua_rawseti(self.state, -2, idx)
            return
        if isinstance(value, dict):
            self.lib.lua_createtable(self.state, 0, len(value))
            for key, item in value.items():
                self._push_value(item)
                self.lib.lua_setfield(self.state, -2, key.encode("utf-8"))
            return
        raise TypeError(f"Unsupported Lua argument: {value!r}")

    def _read_field_number(self, name: str) -> float:
        self.lib.lua_getfield(self.state, -1, name.encode("utf-8"))
        ok = C.c_int()
        num = self.lib.lua_tonumberx(self.state, -1, C.byref(ok))
        self.lib.lua_settop(self.state, -2)
        if not ok.value:
            raise RuntimeError(f"Lua result field {name!r} is not a number")
        return num

    def call_growth(self, level: int) -> tuple[tuple[int, int] | None, str | None]:
        self.lib.lua_getglobal(self.state, b"__zenith_growth")
        self.lib.lua_pushnumber(self.state, float(level))
        if self.lib.lua_pcallk(self.state, 1, 2, 0, None, None):
            return None, self._pop_error()
        ok_atk, ok_hp = C.c_int(), C.c_int()
        atk = self.lib.lua_tonumberx(self.state, -2, C.byref(ok_atk))
        hp = self.lib.lua_tonumberx(self.state, -1, C.byref(ok_hp))
        self.lib.lua_settop(self.state, 0)
        if not (ok_atk.value and ok_hp.value):
            return None, "ZenithGrowth returned non-number"
        return (int(atk), int(hp)), None

    def call_impact(self, vec: dict) -> tuple[dict | None, str | None]:
        self.lib.lua_getglobal(self.state, b"__zenith_impact")
        for key in ("lua_source", "lua_target", "lua_attack", "lua_tables"):
            self._push_value(vec[key])
        self.lib.lua_pushnumber(self.state, float(vec["draw"]))
        if self.lib.lua_pcallk(self.state, 5, 1, 0, None, None):
            return None, self._pop_error()
        result = {m: self._read_field_number(m) for m in IMPACT_METRICS}
        self.lib.lua_getfield(self.state, -1, b"critical")
        result["critical"] = bool(self.lib.lua_toboolean(self.state, -1))
        self.lib.lua_settop(self.state, -2)
        result["amount"] = int(self._read_field_number("amount"))
        self.lib.lua_settop(self.state, 0)
        return result, None

    def close(self):
        if self.state:
            self.lib.lua_close(self.state)
            self.state = None


def load_required_table(server_repo: Path | None) -> dict[tuple[str, str], float]:
    if server_repo is not None:
        table_path = server_repo / "resource-minimal/Common/Script/Formula/RequiredValueTable.lua"
        if table_path.is_file():
            text = table_path.read_text(encoding="latin1")
            found = re.findall(r"^([A-Za-z_0-9]+)(?:\[(\d+)\])?\s*=\s*([-+.0-9]+);", text, re.MULTILINE)
            return {(name, idx): float(val) for name, idx, val in found}
    table = {
        ("CriticalRating_BaseProbability", ""): 1.0, ("CriticalRating_DeltaPerValueDiff", ""): 1.0,
        ("CriticalRating_Min", ""): 0.0, ("CriticalRating_Max", ""): 6.0,
        ("EvadeCriticalRating_BaseProbability", ""): 1.0, ("EvadeCriticalRating_DeltaPerValueDiff", ""): 1.0,
        ("EvadeCriticalRating_Min", ""): 0.0, ("EvadeCriticalRating_Max", ""): 1.0,
    }
    for lv in range(1, 71):
        table[("RequiredArmorList", str(lv))] = float(1000 + lv * 50)
        table[("RequiredCriticalRatingList", str(lv))] = float(1000 + lv * 20)
        table[("RequiredEvadeCriticalRatingList", str(lv))] = float(1000 + lv * 20)
    return table


def _rating_scale(table: dict, key: str, level: int) -> dict:
    return {
        "required": table[(f"Required{key}List", str(level))], "base": table[(f"{key}_BaseProbability", "")],
        "slope": table[(f"{key}_DeltaPerValueDiff", "")], "lower": table[(f"{key}_Min", "")],
        "upper": table[(f"{key}_Max", "")],
    }


def _pack_vector(sid: int, quadrant: str, rng: random.Random, table: dict, overrides: dict) -> dict:
    level, t_lv = overrides.get("level", 1 + sid % 70), overrides.get("target_level", rng.choice((1, 15, 35, 55, 65, 70)))
    cr, ev = _rating_scale(table, "CriticalRating", t_lv), _rating_scale(table, "EvadeCriticalRating", level)
    cfg = {
        "attack": float(rng.randint(4000, 90000)), "physical": rng.choice((0.0, float(rng.randint(1200, 45000)))),
        "magical": rng.choice((0.0, float(rng.randint(1200, 45000)))), "gain": round(rng.uniform(0.0, 1.5), 4),
        "tier": float(rng.randint(0, 3000)), "tier_rate": round(rng.uniform(0.5, 1.5), 4),
        "fixed": float(rng.randint(0, 1500)), "skill": round(rng.uniform(0.8, 12.0), 4),
        "armor": float(rng.randint(0, 4000)), "penetration": float(rng.randint(0, 3000)),
        "crit_rating": rng.uniform(0.0, 3.0 * cr["required"]), "evade_rating": rng.uniform(0.0, 1.5 * ev["required"]),
        "crit_bonus": rng.choice((0.0, 0.25, 0.65, 0.85, 1.2)), "crit_damage": round(rng.uniform(1.5, 4.5), 4),
        "monster_crit": round(rng.uniform(0.0, 0.8), 4), "elem_mode": sid % 3, "flags": sid % 16,
        "draw": round(rng.uniform(0.0, 0.99), 4), "damage_minus_rate": 0.0,
    }
    cfg.update(overrides)
    f_atk, f_res = float(rng.randint(0, 260)), float(rng.randint(0, 220))
    i_atk, i_res = float(rng.randint(0, 260)), float(rng.randint(0, 220))
    elems = []
    if cfg["elem_mode"] >= 1:
        elems.append({"attack": f_atk, "resistance": f_res})
    if cfg["elem_mode"] == 2:
        elems.append({"attack": i_atk, "resistance": i_res})
    flags = cfg["flags"]
    return {
        "sample_id": sid, "quadrant": quadrant, "level": level, "target_level": t_lv,
        "damage_minus_rate": cfg["damage_minus_rate"], "draw": cfg["draw"], "flags": flags,
        "elem_mode": cfg["elem_mode"], "fire_atk": f_atk, "fire_res": f_res, "ice_atk": i_atk, "ice_res": i_res,
        "lua_source": {
            "level": level, "attack": cfg["attack"], "physical": cfg["physical"], "magical": cfg["magical"],
            "gain": cfg["gain"], "tier": cfg["tier"], "tierRate": cfg["tier_rate"], "fixed": cfg["fixed"],
            "penetration": cfg["penetration"], "critical": cfg["crit_rating"], "criticalBonus": cfg["crit_bonus"],
            "criticalDamage": cfg["crit_damage"], "monsterCritical": cfg["monster_crit"],
        },
        "lua_target": {"armor": cfg["armor"], "evade": cfg["evade_rating"], "damageMinusRate": cfg["damage_minus_rate"]},
        "lua_attack": {
            "skill": cfg["skill"], "back": bool(flags & 1), "counter": bool(flags & 2), "air": bool(flags & 4),
            "broken": bool(flags & 8), "guard": bool(flags & 16), "reduce": bool(flags & 32), "elements": elems,
        },
        "lua_tables": {"armor": table[("RequiredArmorList", str(level))], "critical": cr, "evade": ev},
    }


def build_growth_levels() -> list[int]:
    return [*range(1, 151), INT32_MAX]


def build_impact_vectors(table: dict) -> list[dict]:
    rng, vectors, sid, sub_modes = random.Random(1972026), [], 1, (16, 32, 48)
    for idx in range(200):
        vectors.append(_pack_vector(sid, "normal", rng, table, {"flags": idx % 16}))
        sid += 1
    for idx in range(50):
        vectors.append(_pack_vector(sid, "damage_minus_rate", rng, table, {
            "attack": float(rng.randint(8000, 80000)), "skill": round(rng.uniform(1.0, 8.0), 4),
            "armor": float(rng.randint(0, 1500)), "flags": idx % 16,
            "damage_minus_rate": round(0.05 + (0.85 * idx / 49.0), 4),
        }))
        sid += 1
    for idx in range(50):
        vectors.append(_pack_vector(sid, "sub_one_floor", rng, table, {
            "attack": float(rng.randint(10, 60)), "physical": 0.0, "magical": 0.0, "gain": 0.0,
            "tier": 0.0, "fixed": 0.0, "skill": round(rng.uniform(0.05, 0.25), 4),
            "armor": float(rng.randint(120000, 900000)), "penetration": 0.0,
            "flags": sub_modes[idx % 3] | (idx % 4), "elem_mode": 0, "draw": 1.0,
        }))
        sid += 1
    for idx in range(20):
        vectors.append(_pack_vector(sid, "neg_gain_debuff", rng, table, {
            "attack": float(rng.randint(2000, 40000)), "physical": 0.0, "magical": 0.0,
            "gain": round(-1.0 - 0.15 * idx, 4), "tier": 0.0, "tier_rate": 1.0, "fixed": 0.0, "flags": idx % 16,
        }))
        sid += 1
    return vectors


def ref_growth(level: int) -> tuple[int, int]:
    bounded = min(level, 70)
    for first, last, low_atk, high_atk, low_hp, high_hp in GROWTH_BANDS:
        if bounded <= last:
            p = (bounded - first) / (last - first)
            return (
                math.floor(low_atk + (high_atk - low_atk) * (p + p ** 1.68) / 2.0 + 0.5),
                math.floor(low_hp + (high_hp - low_hp) * (p + p ** 1.75) / 2.0 + 0.5),
            )
    raise RuntimeError("Missing ZenithGrowth band")


def _ref_rating(value: float, scale: dict) -> float:
    return max(scale["lower"], min(scale["base"] + (value / scale["required"] - 1.0) * scale["slope"], scale["upper"]))


def ref_impact(vec: dict) -> dict:
    src, dst, atk, tbl = vec["lua_source"], vec["lua_target"], vec["lua_attack"], vec["lua_tables"]
    base = src["attack"]
    if src["physical"] > 0 and src["magical"] > 0:
        base = max(src["physical"], src["magical"]) + 0.15 * min(src["physical"], src["magical"])
    tier = src["tier"] * src["tierRate"]
    power = base * (1.0 + src["gain"]) + tier + src["fixed"]
    if not math.isfinite(power) or power <= 0.0:
        adj = base * (1.0 + max(MIN_DAMAGE_PLUS_RATE, src["gain"])) + tier + src["fixed"]
        power = adj if (math.isfinite(adj) and adj > 0.0) else max(sys.float_info.min, base * 0.01)
    half = 450.0 + 38.0 * src["level"] + 1.45 * src["level"] * src["level"]
    defense = half / (half + max(0.0, dst["armor"]) * (tbl["armor"] / (tbl["armor"] + max(0.0, src["penetration"]))))
    raw = max(0.0, _ref_rating(src["critical"], tbl["critical"]) - _ref_rating(dst["evade"], tbl["evade"]) + src["criticalBonus"])
    chance = raw if raw <= 0.65 else min(math.nextafter(0.90, 0.0), 0.65 + 0.25 * math.tanh((raw - 0.65) / 0.30))
    total = max(0.0, src["criticalDamage"] - 1.5 + src["monsterCritical"] + 1.5 * (raw - chance))
    limit = min(math.nextafter(2.65, 0.0), 1.50 + 1.15 * (total / (total + 1.40)))
    is_crit = vec["draw"] < chance
    crit_scale, elem_scale, tactic = limit if is_crit else 1.0, 1.0, 1.0
    if atk["elements"]:
        best = max(item["attack"] - item["resistance"] for item in atk["elements"])
        elem_scale = 240.0 / (240.0 - best) if best < 0.0 else 1.0 + best / (240.0 + 0.45 * best)
    for key, bonus in (("back", 0.14), ("counter", 0.18), ("air", 0.10), ("broken", 0.40)):
        if atk[key]:
            tactic += bonus
    value = power * atk["skill"] * defense * crit_scale * elem_scale * tactic
    if vec["damage_minus_rate"] > 1e-10:
        value *= max(0.0, 1.0 - vec["damage_minus_rate"])
    if atk["reduce"]:
        value *= 0.1
    if atk["guard"]:
        value *= 0.01
    return {
        "power": power, "skill": atk["skill"], "defense": defense, "criticalScale": crit_scale,
        "element": elem_scale, "tactical": tactic, "chance": chance, "criticalLimit": limit,
        "critical": is_crit, "amount": max(1, math.floor(value)),
    }


def _prepare_java_resources(server_repo: Path, tmp_path: Path) -> Path:
    res_root = tmp_path / "resources"
    formula_dst = res_root / "Common/Script/Formula"
    formula_dst.mkdir(parents=True)
    for name in ("RequiredValueTable.lua", "NpcStatus.lua"):
        shutil.copy2(server_repo / "resource-minimal/Common/Script/Formula" / name, formula_dst / name)
    xml_dst = res_root / "Common/Database/Stage/StageDifficultySettings.xml"
    xml_dst.parent.mkdir(parents=True)
    src_xml = server_repo / "resource-minimal/Common/Database/Stage/StageDifficultySettings.xml"
    if src_xml.is_file():
        shutil.copy2(src_xml, xml_dst)
    else:
        xml_dst.write_text(MINIMAL_DIFFICULTY_XML, encoding="utf-8")
    return res_root


def run_java_reference(server_repo: Path, levels: list[int], vectors: list[dict]) -> tuple[dict, dict]:
    java, javac = shutil.which("java"), shutil.which("javac")
    if not java or not javac:
        raise RuntimeError("javac and java are required for real Java server verification")
    src_root = server_repo / "server-source/src/main/java"
    libs = os.pathsep.join(str(p) for p in sorted((server_repo / "app/lib").glob("*.jar")))
    server_jar = server_repo / "server-source/build/server.jar"
    lines = [f"G\t{lv}" for lv in levels]
    for v in vectors:
        s, d, a = v["lua_source"], v["lua_target"], v["lua_attack"]
        cols = (
            "I", v["sample_id"], v["level"], v["target_level"], s["attack"], s["physical"], s["magical"],
            s["gain"], s["tier"], s["tierRate"], s["fixed"], a["skill"], d["armor"], s["penetration"],
            s["critical"], d["evade"], s["criticalBonus"], s["criticalDamage"], s["monsterCritical"],
            v["fire_atk"], v["fire_res"], v["flags"], v["draw"], v["elem_mode"], v["ice_atk"], v["ice_res"],
            v["damage_minus_rate"],
        )
        lines.append("\t".join(str(c) for c in cols))
    with TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        classes = tmp_path / "classes"
        classes.mkdir()
        probe = tmp_path / "L197FormulaGateProbe.java"
        probe.write_text(JAVA_PROBE_SOURCE, encoding="utf-8")
        res_root = _prepare_java_resources(server_repo, tmp_path)
        jar_entry = str(server_jar) if server_jar.is_file() else ""
        cp = os.pathsep.join(p for p in (str(classes), jar_entry, libs) if p)
        cmd = [javac, "--release", "21", "-encoding", "UTF-8", "-cp", cp, "-d", str(classes)]
        if not server_jar.is_file():
            cmd.extend(["-sourcepath", str(src_root)])
        subprocess.run([*cmd, str(probe)], check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        proc = subprocess.run(
            [java, "-Xmx256m", "-cp", cp, "org.jfzr.combat.L197FormulaGateProbe", str(res_root)],
            input="\n".join(lines) + "\n", text=True, capture_output=True, check=True,
        )
    growth_map, impact_map = {}, {}
    for line in proc.stdout.splitlines():
        p = line.split("\t")
        if p[0] == "G":
            growth_map[int(p[1])] = (int(p[2]), int(p[3]))
        elif p[0] == "I":
            impact_map[int(p[1])] = {
                **{m: float(p[i + 2]) for i, m in enumerate(IMPACT_METRICS)},
                "critical": p[10] == "1", "amount": int(p[11]),
            }
    return growth_map, impact_map


def _summarize_input(vec: dict) -> dict:
    s, d, a = vec["lua_source"], vec["lua_target"], vec["lua_attack"]
    return {
        "level": vec["level"], "target_level": vec["target_level"], "attack": s["attack"], "gain": s["gain"],
        "skill": a["skill"], "armor": d["armor"], "damage_minus_rate": vec["damage_minus_rate"],
        "guard": a["guard"], "reduce": a["reduce"], "draw": vec["draw"],
    }


def _evaluate_growth(runner: Lua54FormulaRunner, levels: list[int], expected: dict) -> dict:
    failures = []
    for lv in levels:
        lua_val, lua_err = runner.call_growth(lv)
        java_val = expected[lv]
        if lua_err is not None:
            failures.append({"file": "ZenithGrowth.lua", "level": lv, "failure_type": "lua_runtime_error", "lua_error": lua_err, "java_result": list(java_val)})
        elif lua_val != java_val:
            failures.append({"file": "ZenithGrowth.lua", "level": lv, "failure_type": "value_mismatch", "lua_result": list(lua_val), "java_result": list(java_val)})
    return {
        "file": "ZenithGrowth.lua", "total": len(levels), "passed": len(levels) - len(failures),
        "failed": len(failures), "status": "PASS" if not failures else "FAIL", "representative_failures": failures[:5],
    }


def _compare_impact_case(vec: dict, lua_res: dict | None, lua_err: str | None, java_res: dict) -> tuple[float, dict | None]:
    base = {"sample_id": vec["sample_id"], "quadrant": vec["quadrant"], "file": "ZenithImpact.lua", "input": _summarize_input(vec), "java_amount": java_res["amount"]}
    if lua_err is not None:
        return 0.0, {**base, "failure_type": "lua_runtime_error", "lua_amount": None, "lua_error": lua_err, "diff": None}
    max_err = max(abs(lua_res[m] - java_res[m]) for m in IMPACT_METRICS)
    if lua_res["amount"] != java_res["amount"] or lua_res["critical"] != java_res["critical"]:
        return max_err, {**base, "failure_type": "damage_mismatch", "lua_amount": lua_res["amount"], "lua_error": None, "diff": lua_res["amount"] - java_res["amount"]}
    if not math.isfinite(max_err) or max_err >= FLOAT_TOL:
        return max_err, {**base, "failure_type": "float_metric_mismatch", "lua_amount": lua_res["amount"], "lua_error": None, "max_float_error": max_err}
    return max_err, None


def _evaluate_impact(runner: Lua54FormulaRunner, vectors: list[dict], expected: dict) -> dict:
    quads = {n: {"total": 0, "passed": 0, "failed": 0, "lua_runtime_errors": 0, "max_float_error": 0.0, "representative_failures": []} for n in QUADRANT_ORDER}
    for vec in vectors:
        q = quads[vec["quadrant"]]
        q["total"] += 1
        lua_res, lua_err = runner.call_impact(vec)
        max_err, failure = _compare_impact_case(vec, lua_res, lua_err, expected[vec["sample_id"]])
        q["max_float_error"] = max(q["max_float_error"], max_err)
        if failure is None:
            q["passed"] += 1
            continue
        q["failed"] += 1
        if failure["failure_type"] == "lua_runtime_error":
            q["lua_runtime_errors"] += 1
        if len(q["representative_failures"]) < 3:
            q["representative_failures"].append(failure)
    for q in quads.values():
        q["status"] = "PASS" if q["failed"] == 0 else "FAIL"
    total_failed = sum(q["failed"] for q in quads.values())
    return {
        "file": "ZenithImpact.lua", "total": len(vectors), "passed": len(vectors) - total_failed,
        "failed": total_failed, "lua_runtime_errors": sum(q["lua_runtime_errors"] for q in quads.values()),
        "max_float_error": max(q["max_float_error"] for q in quads.values()),
        "status": "PASS" if total_failed == 0 else "FAIL", "quadrants": quads,
    }


def resolve_server_repo(explicit: Path | None) -> Path | None:
    if explicit is not None:
        return explicit.resolve()
    for candidate in (REPO_ROOT.parent / "kritika_zero", Path("/app/kritika_zero")):
        if (candidate / "server-source/src/main/java/org/jfzr/combat/ZenithImpact.java").is_file():
            return candidate.resolve()
    return None


def run_gate(server_repo: Path | None = None, formula_dir: Path | None = None, offline_reference: bool = False) -> dict:
    resolved_formulas, resolved_server = (formula_dir or DEFAULT_FORMULA_DIR).resolve(), resolve_server_repo(server_repo)
    levels, vectors = build_growth_levels(), build_impact_vectors(load_required_table(resolved_server))
    use_java = (not offline_reference) and (resolved_server is not None) and bool(shutil.which("javac"))
    if use_java:
        expected_growth, expected_impact = run_java_reference(resolved_server, levels, vectors)
        backend = "java_real"
    else:
        expected_growth = {lv: ref_growth(lv) for lv in levels}
        expected_impact = {v["sample_id"]: ref_impact(v) for v in vectors}
        backend = "python_reference"
    runner = Lua54FormulaRunner(resolved_formulas)
    try:
        growth_report = _evaluate_growth(runner, levels, expected_growth)
        impact_report = _evaluate_impact(runner, vectors, expected_impact)
    finally:
        runner.close()
    passed = (growth_report["failed"] == 0) and (impact_report["failed"] == 0)
    return {
        "gate": "zenith_formula_parity", "passed": passed, "status": "PASS" if passed else "BLOCKED",
        "lua_runtime": "liblua5.4", "reference_backend": backend, "formula_dir": str(resolved_formulas),
        "zenith_growth": growth_report, "zenith_impact": impact_report,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-repo", type=Path, default=None, help="Path to kritika_zero repository")
    parser.add_argument("--formula-dir", type=Path, default=None, help="Path to Formula directory")
    parser.add_argument("--offline-reference", action="store_true", help="Use offline Python reference")
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON report output path")
    args = parser.parse_args(argv)
    report = run_gate(args.server_repo, args.formula_dir, args.offline_reference)
    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
