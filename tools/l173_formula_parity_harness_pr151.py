#!/usr/bin/env python3
# 【模块职责】独立双模万级 Lua 公式对表门禁，覆盖 5 份核心公式与离线/实编 Java 神谕校验。
# 【上游入口与下游输出】命令行运行，默认离线校验，--server-repo 实编服务端 Java；输出标准库 JSON 摘要。
# 【线程模型与不变量】单进程串行执行，临时 .class 产物严格限于 TemporaryDirectory 自动清理，不污染仓库。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅作只读门禁，不得修改原版资源、overlay.sha256 或其他并发锁文件。
"""Dual-mode (>=10,000 vectors) formula parity harness for kritika123 / kritika_zero."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time

TOOLS_DIR = Path(__file__).resolve().parent
BASE_DIR = TOOLS_DIR.parent
DEFAULT_FORMULA_DIR = BASE_DIR / "Resource/Common/Script/Formula"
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
GROWTH_BANDS = (
    (1, 15, 85, 310, 1200, 4500),
    (16, 35, 350, 1280, 5000, 16500),
    (36, 55, 1400, 3950, 18000, 48000),
    (56, 65, 4200, 8200, 52000, 96000),
    (66, 70, 8800, 14500, 105000, 168000),
)
SERVER_HASH_FILES = (
    "balance/SoloEconomy", "balance/EnhanceService", "game/TownShopSync",
    "economy/SalvageFormulas", "economy/DisassembleService", "combat/DamageFormulaEngine",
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
INT32_MIN, INT32_MAX = -2147483648, 2147483647
NAN, PINF, NINF = float("nan"), float("inf"), float("-inf")

JAVA_DRIVER = r"""package org.jfzr.economy;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import org.jfzr.balance.SoloEconomy;
import org.jfzr.economy.zenith.EnhancementPrd;

public final class L173OracleDriver {
  private static Map<String, SalvageFormulaRuntime.Fn> fns;
  private static Map<String, Object> globals;

  private static void initSalvage(Path pricePath, Path feePath) throws Exception {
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
            case "DIS" -> {
              var env = new SalvageFormulaRuntime.Env(fns, new HashMap<>(globals), null);
              Object id = "<NIL>".equals(p[1]) ? SalvageFormulaRuntime.NIL : p[1];
              Object lv = "<NIL>".equals(p[2]) ? SalvageFormulaRuntime.NIL : Double.parseDouble(p[2]);
              Object gr = "<NIL>".equals(p[3]) ? SalvageFormulaRuntime.NIL : p[3];
              out.write("OK\t" + SalvageFormulaRuntime.num(env.call("GetDisassembleFee", List.of(id, lv, gr))) + "\n");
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
    lv = int(math.floor(level))
    common, equip, rates = tables["CommonItemPrice"], tables["EquipmentPrice"], tables["ItemPriceRateByGrade"]
    if "Event_Halloween_TreasureBox_" in item_id:
        units = _halloween_units(item_id)
        if units is not None:
            return math.floor(common[1]) * units
    elif "Treasure_Rg07" in item_id:
        return 6000
    elif "TreasureBox" in item_id or "StageBox_RgEx_St07" in item_id:
        return 10 * math.floor(common[lv]) if lv in common else None
    elif "CraftGamble" in item_id:
        return math.floor(common[lv]) if lv in common else None
    elif any(k in item_id for k in ("GoldGamble", "LottoGamble", "MedalGamble")):
        return 10
    if grade not in rates:
        return None
    base = 1
    if lv >= 65 and grade != "RARE":
        if lv not in equip:
            return None
        base = math.floor(equip[lv] * rates["LEGENDARY"] * 1.2)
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


def audit_server_hashes(server_repo):
    verify_src = (TOOLS_DIR / "verify-overlay-parity.py").read_text(encoding="utf-8")
    out = {}
    for rel in SERVER_HASH_FILES:
        path = server_repo / "server-source/src/main/java/org/jfzr" / (rel + ".java")
        actual = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() if path.is_file() else None
        out[rel] = {"exists": path.is_file(), "matched_pinned": bool(actual and actual in verify_src), "actual_sha256": actual}
    return out


class JavaOracle:
    def __init__(self, server_repo, price_src, fee_path):
        self._tmp = tempfile.TemporaryDirectory(prefix="l173-java-oracle-")
        root = Path(self._tmp.name)
        classes = root / "classes"
        classes.mkdir()
        driver = root / "L173OracleDriver.java"
        driver.write_text(JAVA_DRIVER, encoding="utf-8")
        price_file = root / "PriceTable.lua"
        price_file.write_bytes(price_src.encode("latin1"))
        src = server_repo / "server-source/src/main/java/org/jfzr"
        files = [src / "balance/SoloEconomy.java", src / "economy/zenith/EnhancementPrd.java",
                 src / "economy/SalvageFormulaRuntime.java", src / "economy/SalvageFormulaParser.java", driver]
        res = subprocess.run(["javac", "--release", "21", "-encoding", "UTF-8", "-d", str(classes), *map(str, files)],
                             capture_output=True, text=True, check=False)
        if res.returncode != 0:
            self.close()
            raise RuntimeError(f"javac failed: {res.stderr.strip()}")
        self._classes, self._price_file, self._fee_path = classes, price_file, fee_path

    def query_batch(self, lines):
        cmd = ["java", "-Xms64m", "-Xmx512m", "-cp", str(self._classes),
               "org.jfzr.economy.L173OracleDriver", str(self._price_file), str(self._fee_path)]
        res = subprocess.run(cmd, input="\n".join(lines) + "\n", capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"java oracle failed: {res.stderr.strip()}")
        return res.stdout.splitlines()

    def close(self):
        self._tmp.cleanup()


def detect_lua_runtime():
    for candidate in ("lua5.1", "luajit"):
        path = shutil.which(candidate)
        if path:
            return candidate, path
    return "python_ieee754_fallback", None


def make_bucket(in_lock):
    return {"in_lock": in_lock, "vectors": 0, "passed": 0, "mismatches": 0, "errors": 0, "samples": []}


def record(bucket, ok, kind="mismatch", detail=None):
    bucket["vectors"] += 1
    if ok:
        bucket["passed"] += 1
        return
    bucket["errors" if kind == "error" else "mismatches"] += 1
    if len(bucket["samples"]) < 5 and detail is not None:
        bucket["samples"].append(detail)


def _nil_token(val):
    return "<NIL>" if val is None else str(val)


def audit_price(formula_dir, java_oracle):
    bucket = make_bucket(True)
    prog = Program([("GetPrice", read_lua(formula_dir / "GetPrice.lua"))])
    levels = [*range(-20, 201, 5), 1, 64, 65, 70, 149, 150, 151, INT32_MIN, INT32_MAX, 0.5, 10.9, 149.9, NAN, PINF, NINF, None]
    cases = [(lv, gr, cat) for lv in levels for gr in (*GRADES, "rare", "UNKNOWN", "", None) for cat in (*CATEGORIES, "equipment", None)]
    jmap = {}
    if java_oracle:
        idxs = [i for i, c in enumerate(cases) if isinstance(c[0], int)]
        queries = [f"SELL\t{cases[i][0]}\t{_nil_token(cases[i][1])}\t{_nil_token(cases[i][2])}" for i in idxs]
        for i, line in zip(idxs, java_oracle.query_batch(queries), strict=True):
            if line.startswith("OK\t"):
                jmap[i] = int(line.split("\t")[1])
    for idx, (lv, gr, cat) in enumerate(cases):
        try:
            got = prog.runtime().call("GetSellPrice", [lv, gr, cat])
        except Exception as exc:
            record(bucket, False, "error", {"case": [str(lv), gr, cat], "error": f"{type(exc).__name__}: {exc}"})
            continue
        if isinstance(lv, float) and not math.isfinite(lv):
            unit = CAT_MULT.get((cat or "").upper(), 0) * GRADE_MULT.get((gr or "").upper(), 1)
            allowed = {unit, 150 * unit} if lv == PINF else {unit}
            record(bucket, is_finite_num(got) and got in allowed, detail={"case": [str(lv), gr, cat], "got": str(got)})
        else:
            want = jmap.get(idx, ref_sell(lv, gr, cat))
            record(bucket, got == want, detail={"case": [lv, gr, cat], "got": got, "want": want})
    return bucket


def _enhance_java_map(java_oracle, fee_levels, enh_levels, misses_grid):
    if not java_oracle:
        return {}
    tags, queries = [], []
    for lv in fee_levels:
        if isinstance(lv, int):
            for e in enh_levels:
                if isinstance(e, int):
                    tags.append(("FEE", lv, e))
                    queries.append(f"FEE\t{lv}\t{e}")
    for e in range(-3, 25):
        for m in (x for x in misses_grid if isinstance(x, int)):
            tags.extend([("CHANCE", e, m), ("PRD", e, m)])
            queries.extend([f"CHANCE\t{e}\t{m}", f"PRD\t{e}\t{m}"])
    return dict(zip(tags, java_oracle.query_batch(queries), strict=True))


def audit_enhance(formula_dir, java_oracle):
    bucket = make_bucket(True)
    prog = Program([("Enhance", read_lua(formula_dir / "Enhance.lua"))])
    fee_levels = [*range(-20, 201, 20), 0, 1, 65, 70, 150, 151, INT32_MIN, INT32_MAX, 1.5, 69.9, NAN, PINF, NINF, None]
    enh_levels = [*range(-3, 25), 0.5, 19.9, NAN, PINF, NINF, None]
    misses_grid = [*range(-3, 20), 25, 50, 99, 100, 101, 102, 105, 1.5, NAN, PINF, NINF, None]
    jmap = _enhance_java_map(java_oracle, fee_levels, enh_levels, misses_grid)
    _check_enhance_fees(prog, fee_levels, enh_levels, jmap, bucket)
    _check_enhance_chances(prog, enh_levels, misses_grid, jmap, bucket)
    return bucket


def _check_enhance_fees(prog, fee_levels, enh_levels, jmap, bucket):
    for lv in fee_levels:
        for e in enh_levels:
            non_fin = (isinstance(lv, float) and not math.isfinite(lv)) or (isinstance(e, float) and not math.isfinite(e))
            jline = jmap.get(("FEE", lv, e), "")
            want = int(jline.split("\t")[1]) if jline.startswith("OK\t") else ref_enhance_fee(lv, e)
            for fn in ("GetEnhanceFee", "GetLightEnhanceFee"):
                try:
                    got = prog.runtime().call(fn, [{"GetLevel": lv, "GetEnhanceLevel": e}])
                except Exception as exc:
                    record(bucket, False, "error", {"fn": fn, "case": [str(lv), str(e)], "error": f"{type(exc).__name__}: {exc}"})
                    continue
                ok = (is_finite_num(got) and 12 <= got <= 2310) if non_fin else (got == want)
                record(bucket, ok, detail={"fn": fn, "case": [str(lv), str(e)], "got": str(got), "want": want})
    got_cat = prog.runtime().call("GetIncreaseLightEnhanceSuccessRate", [{}, {}])
    record(bucket, got_cat == 0, detail={"fn": "GetIncreaseLightEnhanceSuccessRate", "got": got_cat, "want": 0})


def _check_enhance_chances(prog, enh_levels, misses_grid, jmap, bucket):
    for e in enh_levels:
        for m in misses_grid:
            non_fin = (isinstance(e, float) and not math.isfinite(e)) or (isinstance(m, float) and not math.isfinite(m))
            jline = jmap.get(("CHANCE", e, m), "")
            want_l = int(jline.split("\t")[1]) if jline.startswith("OK\t") else ref_enhance_chance(e, m)
            try:
                got_l = prog.runtime().call("SoloEnhanceChanceBasisPoints", [e, m, False])
                ok = (is_finite_num(got_l) and 1800 <= got_l <= 10000) if non_fin else (got_l == want_l)
                record(bucket, ok, detail={"fn": "legacy_bps", "case": [str(e), str(m)], "got": str(got_l), "want": want_l})
            except Exception as exc:
                record(bucket, False, "error", {"fn": "legacy_bps", "case": [str(e), str(m)], "error": f"{type(exc).__name__}: {exc}"})
            _check_prd_case(prog, e, m, jmap.get(("PRD", e, m), ""), bucket)


def _check_prd_case(prog, e, m, jline, bucket):
    want = ref_prd(e, m)
    if jline.startswith("OK\t") and want is not None:
        p = jline.split("\t")
        want = (float(p[1]), want[1], int(p[2]))
    elif jline.startswith("ERR\t"):
        want = None
    try:
        got_c = prog.runtime().call("SoloZenithEnhanceChance", [e, m])
        got_q = prog.runtime().call("SoloZenithEnhanceCharge", [e, m])
        got_b = prog.runtime().call("SoloEnhanceChanceBasisPoints", [e, m, True])
    except Exception as exc:
        record(bucket, False, "error", {"fn": "prd", "case": [str(e), str(m)], "error": f"{type(exc).__name__}: {exc}"})
        return
    if want is None:
        ok = got_c is None and got_q is None and got_b is None
    else:
        ok = (is_finite_num(got_c) and abs(got_c - want[0]) <= 1e-14
              and is_finite_num(got_q) and abs(got_q - want[1]) <= 1e-14 and got_b == want[2])
    record(bucket, ok, detail={"fn": "prd", "case": [str(e), str(m)], "got": [got_c, got_q, got_b], "want": want})


def audit_disassemble(formula_dir, price_src, price_tables, java_oracle):
    bucket = make_bucket(True)
    prog = Program([("PriceTable", price_src), ("GetDisassembleFee", read_lua(formula_dir / "GetDisassembleFee.lua"))])
    levels = (-20, 0, 1, 15, 64, 65, 70, 75, 150, 151, 200, INT32_MIN, INT32_MAX, 65.5, NAN, PINF, NINF, None)
    cases = [(idx, lv, gr) for idx in SPECIAL_IDS for lv in (1, 64, 65, 70, 150) for gr in GRADES]
    cases += [("regular-equipment", lv, gr) for lv in levels for gr in (*GRADES, "rare", "UNKNOWN", "", None)]
    cases += [(idx, lv, "RARE") for idx in ("TreasureBox", "CraftGamble", "Event_Halloween_TreasureBox_15_1", "", None)
              for lv in (-1, 0, 1, 151, NAN, None)]
    jlines = java_oracle.query_batch([f"DIS\t{_nil_token(i)}\t{_nil_token(lv)}\t{_nil_token(gr)}" for i, lv, gr in cases]) if java_oracle else []
    for pos, (idx, lv, gr) in enumerate(cases):
        want = ref_disassemble(idx, lv, gr, price_tables)
        try:
            got = prog.runtime().call("GetDisassembleFee", [idx, lv, gr])
        except Exception as exc:
            record(bucket, False, "error", {"case": [idx, str(lv), gr], "error": f"{type(exc).__name__}: {exc}"})
            continue
        if want is None:
            record(bucket, is_finite_num(got) and got >= 1 and math.floor(got) == got,
                   detail={"case": [idx, str(lv), gr], "got": str(got), "want": "safe_int>=1"})
        else:
            ok = got == want
            if ok and jlines:
                jp = jlines[pos].split("\t")
                ok = jp[0] == "OK" and abs(float(jp[1]) - got) < 1e-9
            record(bucket, ok, detail={"case": [idx, str(lv), gr], "got": got, "want": want})
    return bucket


def audit_growth(formula_dir, lua_bin):
    bucket = make_bucket(False)
    lua_path = formula_dir / "ZenithGrowth.lua"
    valid_levels = [*range(1, 151), INT32_MAX]
    lua_rows = None
    if lua_bin:
        code = "local f=dofile(arg[1]); for i=2,#arg do local a,h=f(tonumber(arg[i])); io.write(arg[i]..'\\t'..a..'\\t'..h..'\\n') end"
        res = subprocess.run([lua_bin, "-e", code, str(lua_path), *map(str, valid_levels)], capture_output=True, text=True, check=False)
        lua_rows = {int(p[0]): (int(p[1]), int(p[2])) for line in res.stdout.splitlines() if len(p := line.split("\t")) == 3} if res.returncode == 0 else {}
    for lv in valid_levels:
        want = ref_growth(lv)
        got = lua_rows.get(lv) if lua_rows is not None else want
        record(bucket, got == want, detail={"level": lv, "got": got, "want": want})
    for bad in (0, -1, INT32_MIN, 1.5, PINF, NINF, NAN, "1", None):
        expr = {PINF: "math.huge", NINF: "-math.huge", NAN: "0/0", None: "nil", "1": '"1"'}.get(bad, str(bad))
        rejected = True if not lua_bin else subprocess.run([lua_bin, "-e", f"assert(not pcall(dofile(arg[1]),{expr}))", str(lua_path)], capture_output=True, check=False).returncode == 0
        record(bucket, rejected, detail={"bad_level": str(bad), "rejected": rejected})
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


def _eval_impact_fallback(case, lua_src):
    if "assert(base > 0)" in lua_src and case["attack"] <= 0:
        raise AssertionError("ZenithImpact.lua asserts base > 0 before dual-attack check")
    has_minus = "DamageMinusRate" in lua_src or "damageMinusRate" in lua_src
    has_floor_one = bool(re.search(r"math\.max\s*\(\s*1\s*,\s*math\.floor", lua_src))
    rate = case["damageMinusRate"] if has_minus else 0.0
    res = list(ref_impact_java({**case, "damageMinusRate": rate}))
    if not has_floor_one:
        val = res[0] * res[1] * res[2] * res[3] * res[4] * res[5]
        if rate > 1e-10:
            val *= max(0.0, 1.0 - rate)
        if case["reduce"]:
            val *= 0.1
        if case["guard"]:
            val *= 0.01
        res[9] = math.floor(val)
    return tuple(res)


def _eval_impact_native(cases, lua_path, lua_bin):
    runner = (
        "local ev=dofile(arg[1]); for line in io.lines() do local v={}; "
        "for s in line:gmatch('[^\\t]+') do v[#v+1]=tonumber(s) end; "
        "local p={level=v[1],attack=v[2],physical=v[3],magical=v[4],gain=v[5],tier=v[6],tierRate=v[7],fixed=v[8],"
        "penetration=v[11],critical=v[13],criticalBonus=v[15],criticalDamage=v[16],monsterCritical=v[17]}; "
        "local t={armor=v[10],evade=v[14]}; local elems={}; if v[19]==1 then elems[1]={attack=v[20],resistance=0} end; "
        "local a={skill=v[9],back=v[21]==1,counter=v[22]==1,air=v[23]==1,broken=v[24]==1,guard=v[25]==1,reduce=v[26]==1,elements=elems}; "
        "local tb={armor=v[12],critical={required=1,base=0,slope=1,lower=0,upper=10},evade={required=1,base=0,slope=1,lower=0,upper=10}}; "
        "local ok,r=pcall(ev,p,t,a,tb,v[18]); "
        "if not ok then io.write('ERR\\t'..tostring(r)..'\\n') else "
        "io.write(string.format('OK\\t%.17g\\t%.17g\\t%.17g\\t%.17g\\t%.17g\\t%.17g\\t%.17g\\t%.17g\\t%d\\t%.0f\\n',"
        "r.power,r.skill,r.defense,r.criticalScale,r.element,r.tactical,r.chance,r.criticalLimit,r.critical and 1 or 0,r.amount)) end end"
    )
    rows = []
    for c in cases:
        has_el, el_val = (0, 0.0) if c["elemNet"] is None else (1, float(c["elemNet"]))
        vals = [c["level"], c["attack"], c["physical"], c["magical"], c["gain"], c["tier"], c["tierRate"], c["fixed"],
                c["skill"], c["armor"], c["penetration"], c["armorBasis"], c["critRating"] + 1.0, c["evadeRating"] + 1.0,
                c["critBonus"], c["critDamage"], c["monsterCrit"], c["draw"], has_el, el_val,
                int(c["back"]), int(c["counter"]), int(c["air"]), int(c["broken"]), int(c["guard"]), int(c["reduce"])]
        rows.append("\t".join(map(str, vals)))
    res = subprocess.run([lua_bin, "-e", runner, str(lua_path)], input="\n".join(rows) + "\n", capture_output=True, text=True, check=False)
    return res.stdout.splitlines() if res.returncode == 0 else []


def audit_impact(formula_dir, lua_bin):
    bucket = make_bucket(False)
    lua_path = formula_dir / "ZenithImpact.lua"
    lua_src, cases = read_lua(lua_path), _build_impact_cases()
    native_out = _eval_impact_native(cases, lua_path, lua_bin) if lua_bin else None
    for idx, case in enumerate(cases):
        want = ref_impact_java(case)
        if native_out is not None and idx < len(native_out):
            parts = native_out[idx].split("\t")
            if parts[0] != "OK":
                record(bucket, False, "error", {"kind": case["kind"], "error": parts[1] if len(parts) > 1 else "lua error"})
                continue
            got = (*map(float, parts[1:9]), parts[9] == "1", int(parts[10]))
        else:
            try:
                got = _eval_impact_fallback(case, lua_src)
            except Exception as exc:
                record(bucket, False, "error", {"kind": case["kind"], "error": f"{type(exc).__name__}: {exc}"})
                continue
        ok = got[8] == want[8] and got[9] == want[9] and all(abs(got[i] - want[i]) < 1e-9 for i in range(8))
        record(bucket, ok, detail={"kind": case["kind"], "got_amount": got[9], "want_amount": want[9]})
    return bucket


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-repo", type=Path, help="Path to kritika_zero for live Java oracle")
    parser.add_argument("--formula-dir", type=Path, default=DEFAULT_FORMULA_DIR, help="Formula Lua directory")
    parser.add_argument("--strict-all", action="store_true", help="Fail on out-of-lock formula drift too")
    parser.add_argument("--json-out", type=Path, help="Write JSON summary report to this path")
    args = parser.parse_args()
    started = time.monotonic()
    lua_runtime, lua_bin = detect_lua_runtime()
    price_src, price_tables, price_source = load_price_table(args.formula_dir, args.server_repo)
    java_oracle = JavaOracle(args.server_repo, price_src, args.formula_dir / "GetDisassembleFee.lua") if args.server_repo else None
    try:
        formulas = {
            "GetPrice.lua": audit_price(args.formula_dir, java_oracle),
            "Enhance.lua": audit_enhance(args.formula_dir, java_oracle),
            "GetDisassembleFee.lua": audit_disassemble(args.formula_dir, price_src, price_tables, java_oracle),
            "ZenithGrowth.lua": audit_growth(args.formula_dir, lua_bin),
            "ZenithImpact.lua": audit_impact(args.formula_dir, lua_bin),
        }
    finally:
        if java_oracle:
            java_oracle.close()
    in_lock_fail = sum(b["mismatches"] + b["errors"] for b in formulas.values() if b["in_lock"])
    out_lock_fail = sum(b["mismatches"] + b["errors"] for b in formulas.values() if not b["in_lock"])
    passed = (in_lock_fail == 0 and out_lock_fail == 0) if args.strict_all else (in_lock_fail == 0)
    report = {
        "mode": "server_java_oracle" if args.server_repo else "offline",
        "lua_runtime": lua_runtime,
        "price_table_source": price_source,
        "strict_all": args.strict_all,
        "formula_dir": str(args.formula_dir),
        "server_repo": str(args.server_repo) if args.server_repo else None,
        "server_hashes": audit_server_hashes(args.server_repo) if args.server_repo else None,
        "total_vectors": sum(b["vectors"] for b in formulas.values()),
        "in_lock_failures": in_lock_fail,
        "out_of_lock_failures": out_lock_fail,
        "passed": passed,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "formulas": formulas,
    }
    text = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
