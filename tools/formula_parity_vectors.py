#!/usr/bin/env python3
# 【模块职责】独立双模万级 Lua 公式对表门禁，覆盖 5 份核心公式与离线/实编 Java 神谕校验。
# 【上游入口与下游输出】命令行运行，默认离线校验，--server-repo 实编服务端 Java；输出标准库 JSON 摘要。
# 【线程模型与不变量】单进程串行执行，临时 .class 产物严格限于 TemporaryDirectory 自动清理，不污染仓库。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅作只读门禁，不得修改原版资源、overlay.sha256 或其他并发锁文件。
"""Dual-mode (>=10,000 vectors) formula parity harness for kritika123 / kritika_zero."""

from formula_parity_reference import (
    CATEGORIES,
    CAT_MULT,
    GRADES,
    GRADE_MULT,
    SPECIAL_IDS,
    is_finite_num,
    load_price_table,
    read_lua,
    ref_disassemble,
    ref_enhance_chance,
    ref_enhance_fee,
    ref_growth,
    ref_impact_java,
    ref_prd,
    ref_sell,
)
from formula_parity_java import JavaOracle
from formula_parity_impact import IMPACT_METRICS
from l173_lua_runtime import LuaAssertionError, LuaRuntime, LuaRuntimeError
import argparse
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
BASE_DIR = TOOLS_DIR.parent
DEFAULT_FORMULA_DIR = BASE_DIR / "Resource/Common/Script/Formula"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))
from formula_subset import Program  # noqa: E402

SERVER_HASH_FILES = (
    "balance/SoloEconomy", "balance/EnhanceService", "game/TownShopSync",
    "economy/SalvageFormulas", "economy/DisassembleService", "combat/DamageFormulaEngine",
)
INT32_MIN, INT32_MAX = -2147483648, 2147483647
NAN, PINF, NINF = float("nan"), float("inf"), float("-inf")


def audit_server_hashes(server_repo):
    verify_src = (TOOLS_DIR / "verify-overlay-parity.py").read_text(encoding="utf-8")
    out = {}
    for rel in SERVER_HASH_FILES:
        path = server_repo / "server-source/src/main/java/org/jfzr" / (rel + ".java")
        actual = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() if path.is_file() else None
        out[rel] = {"exists": path.is_file(), "matched_pinned": bool(actual and actual in verify_src), "actual_sha256": actual}
    return out


def detect_lua_runtime():
    for candidate in ("lua5.1", "luajit"):
        path = shutil.which(candidate)
        if path:
            return candidate, path
    return "owned_lua_evaluator", None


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


def _native_rows(lua_bin, script, formula, inputs):
    with tempfile.TemporaryDirectory(prefix="kritika-formulas-") as directory:
        driver = Path(directory) / "evaluate.lua"
        driver.write_text(script, encoding="utf-8")
        result = subprocess.run([lua_bin, str(driver), str(formula)], input="\\n".join(inputs) + "\\n",
                                capture_output=True, text=True, check=True)
    rows = result.stdout.splitlines()
    if len(rows) != len(inputs):
        raise RuntimeError(f"Lua returned {len(rows)} records for {len(inputs)} formula inputs")
    return rows


def _growth_input(value):
    if value is None:
        return "nil"
    if isinstance(value, str):
        return "string:" + value
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return str(value)


def _native_growth(formula, lua_bin, levels):
    driver = """
local evaluate = dofile(arg[1])
for line in io.lines() do
    local v = tonumber(line)
    if line == "nan" then v = 0/0
    elseif line == "inf" then v = math.huge
    elseif line == "-inf" then v = -math.huge
    elseif line:sub(1,7) == "string:" then v = line:sub(8) end
    local ok,a,h = pcall(evaluate,v)
    if ok then print("OK",a,h) else print("ERR",a) end
end
"""
    return _native_rows(lua_bin, driver, formula, [_growth_input(v) for v in levels])


def audit_growth(formula_dir, lua_bin):
    bucket = make_bucket(False)
    formula = formula_dir / "ZenithGrowth.lua"
    levels = [*range(1, 151), INT32_MAX, 0, -1, INT32_MIN, 1.5, PINF, NINF, NAN, "1", None]
    native = _native_growth(formula, lua_bin, levels) if lua_bin else None
    if native is None:
        runtime = LuaRuntime()
        evaluate = runtime.load_file(formula)
    for index, level in enumerate(levels):
        want = ref_growth(level)
        if native is not None:
            fields = native[index].split("\\t")
            got = tuple(map(float, fields[1:])) if fields[0] == "OK" else None
        else:
            try:
                got = tuple(runtime.call(evaluate, level).values)
            except LuaAssertionError:
                got = None
        record(bucket, got == want, detail={"level": str(level), "got": got, "want": want})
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


def _eval_impact(runtime, evaluate, case):
    player = {key: case[key] for key in (
        "level", "attack", "physical", "magical", "gain", "tier", "tierRate", "fixed", "penetration")}
    player.update(critical=case["critRating"] + 1, criticalBonus=case["critBonus"],
                  criticalDamage=case["critDamage"], monsterCritical=case["monsterCrit"])
    target = {"armor": case["armor"], "evade": case["evadeRating"] + 1, "damageMinusRate": case["damageMinusRate"]}
    attack = {key: case[key] for key in ("skill", "back", "counter", "air", "broken", "guard", "reduce")}
    net = case["elemNet"]
    attack["elements"] = {} if net is None else {1: {"attack": net, "resistance": 0}}
    rating = {"required": 1, "base": 0, "slope": 1, "lower": 0, "upper": 10}
    tables = {"armor": case["armorBasis"], "critical": rating, "evade": rating}
    result = runtime.call(evaluate, player, target, attack, tables, case["draw"])
    return tuple(result[k] for k in (*IMPACT_METRICS, "critical", "amount"))


def _eval_impact_native(cases, lua_path, lua_bin):
    runner = (
        "local ev=dofile(arg[1]); for line in io.lines() do local v={}; "
        "for s in line:gmatch('[^\\t]+') do v[#v+1]=tonumber(s) end; "
        "local p={level=v[1],attack=v[2],physical=v[3],magical=v[4],gain=v[5],tier=v[6],tierRate=v[7],fixed=v[8],"
        "penetration=v[11],critical=v[13],criticalBonus=v[15],criticalDamage=v[16],monsterCritical=v[17]}; "
        "local t={armor=v[10],evade=v[14],damageMinusRate=v[27]}; local elems={}; if v[19]==1 then elems[1]={attack=v[20],resistance=0} end; "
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
                int(c["back"]), int(c["counter"]), int(c["air"]), int(c["broken"]), int(c["guard"]), int(c["reduce"]), c["damageMinusRate"]]
        rows.append("\t".join(map(str, vals)))
    return _native_rows(lua_bin, runner, lua_path, rows)


def audit_impact(formula_dir, lua_bin):
    bucket = make_bucket(False)
    lua_path = formula_dir / "ZenithImpact.lua"
    cases = _build_impact_cases()
    native_out = _eval_impact_native(cases, lua_path, lua_bin) if lua_bin else None
    if native_out is None:
        runtime = LuaRuntime()
        evaluate = runtime.load_file(lua_path)
    for idx, case in enumerate(cases):
        want = ref_impact_java(case)
        if native_out is not None:
            parts = native_out[idx].split("\t")
            if parts[0] != "OK":
                record(bucket, False, "error", {"kind": case["kind"], "error": parts[1] if len(parts) > 1 else "lua error"})
                continue
            got = (*map(float, parts[1:9]), parts[9] == "1", int(parts[10]))
        else:
            try:
                got = _eval_impact(runtime, evaluate, case)
            except LuaRuntimeError as exc:
                record(bucket, False, "error", {"kind": case["kind"], "error": f"{type(exc).__name__}: {exc}"})
                continue
        ok = got[8] == want[8] and got[9] == want[9] and all(abs(got[i] - want[i]) < 1e-9 for i in range(8))
        record(bucket, ok, detail={"kind": case["kind"], "got_amount": got[9], "want_amount": want[9]})
    return bucket


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-repo", type=Path, help="Path to kritika_zero for live Java oracle")
    parser.add_argument("--formula-dir", type=Path, default=DEFAULT_FORMULA_DIR, help="Formula Lua directory")
    parser.add_argument("--strict-all", action="store_true", help="Fail on out-of-lock formula drift too")
    parser.add_argument("--json-out", type=Path, help="Write JSON summary report to this path")
    args = parser.parse_args(argv)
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
