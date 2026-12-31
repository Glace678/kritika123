#!/usr/bin/env python3
# 【模块职责】强化公式发布门禁：锁死 +0..+14 零偏差与费用正整数不变量，红灯拦截 +15..+19 三方漂移。
# 【上游入口与下游输出】发布流水线与单测调用本模块；只读扫描 Enhance.lua 与服务端 Java 源码并输出结构化诊断。
# 【线程模型与不变量】无共享可变状态，隔离临时目录编译 JDK 21 探针；严禁篡改原版公式或掩盖高阶漂移。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅在完成跨仓对齐后方可调整门禁基线；改动后运行 test_l197_formula_parity_gate.py。
"""L197 release gate for Enhance.lua vs SoloEconomy.java vs EnhanceService.java parity."""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from formula_subset import Program  # noqa: E402

DEFAULT_ENHANCE_LUA = REPO_ROOT / "Resource/Common/Script/Formula/Enhance.lua"
DEFAULT_SERVER_REPO = REPO_ROOT.parent / "kritika_zero"

MISS_TIERS = (0, 1, 2, 3, 5, 10, 20, 40, 75, 100)
LOW_TIER_LEVELS = tuple(range(0, 15))
HIGH_TIER_LEVELS = tuple(range(15, 20))
ALL_ENHANCE_LEVELS = tuple(range(0, 20))

FEE_ITEM_LEVELS = (1, 10, 20, 30, 45, 60, 65, 70, 100, 150)
FEE_ENHANCE_LEVELS = (0, 1, 2, 3, 5, 7, 9, 10, 12, 14, 15, 18, 20)
FEE_GRADES = ("LOW", "MIDDLE", "HIGH", "RARE", "LEGENDARY", "MYTH", "HEAVEN")
FEE_EDGE_PROBES = ((None, None), (0, 0), (-10, -5), (1, 0), (150, 20), (999, 50))
INT32_MAX = 2_147_483_647
FLOAT_TOLERANCE = 1e-9

JAVA_PROBE_SOURCE = r"""
import org.jfzr.balance.EnhanceService;
import org.jfzr.balance.SoloEconomy;
import org.jfzr.economy.zenith.EnhancementPrd;

public final class L197FormulaParityProbe {
  private static final int[] MISS_TIERS = {0, 1, 2, 3, 5, 10, 20, 40, 75, 100};
  private static final int[] FEE_ITEM_LEVELS = {1, 10, 20, 30, 45, 60, 65, 70, 100, 150};
  private static final int[] FEE_ENHANCE_LEVELS = {0, 1, 2, 3, 5, 7, 9, 10, 12, 14, 15, 18, 20};

  public static void main(String[] args) {
    for (int itemLevel : FEE_ITEM_LEVELS) {
      for (int enhLevel : FEE_ENHANCE_LEVELS) {
        int fee = SoloEconomy.enhanceFee(itemLevel, enhLevel);
        System.out.printf("FEE\t%d\t%d\t%d%n", itemLevel, enhLevel, fee);
      }
    }
    for (int level = 0; level < 20; level++) {
      for (int misses : MISS_TIERS) {
        double prdChance = level < 15 ? EnhancementPrd.profile(level).chance(misses) : -1.0;
        int soloBps = SoloEconomy.enhanceChance(level, misses);
        int servicePrdBps = EnhanceService.resolveSoloEnhanceChanceBps(level, misses, 0, true);
        int serviceLegacyBps = EnhanceService.resolveSoloEnhanceChanceBps(level, misses, 0, false);
        System.out.printf(
            "CHANCE\t%d\t%d\t%.17g\t%d\t%d\t%d%n",
            level, misses, prdChance, soloBps, servicePrdBps, serviceLegacyBps);
      }
    }
  }
}
"""


def is_valid_positive_int32(value: Any) -> bool:
    """Return True iff value is a finite exact integer within [1, INT32_MAX]."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if not math.isfinite(value) or math.floor(value) != value:
        return False
    int_val = int(value)
    return 1 <= int_val <= INT32_MAX


def _build_java_classpath(server_repo: Path) -> tuple[str, bool]:
    lib_dir = server_repo / "app/lib"
    if not lib_dir.is_dir():
        raise FileNotFoundError(f"Missing server app/lib directory: {lib_dir}")
    lib_glob = str(lib_dir / "*")
    server_jar = server_repo / "server-source/build/server.jar"
    if server_jar.is_file():
        return os.pathsep.join((str(server_jar), lib_glob)), True
    src_root = server_repo / "server-source/src/main/java"
    for rel in (
        "org/jfzr/balance/SoloEconomy.java",
        "org/jfzr/balance/EnhanceService.java",
        "org/jfzr/economy/zenith/EnhancementPrd.java",
    ):
        if not (src_root / rel).is_file():
            raise FileNotFoundError(f"Missing server formula source: {src_root / rel}")
    return lib_glob, False


def _parse_probe_output(stdout: str) -> dict[str, Any]:
    fees: dict[tuple[int, int], int] = {}
    chances: dict[tuple[int, int], dict[str, Any]] = {}
    for line in stdout.strip().splitlines():
        parts = line.split("\t")
        if parts[0] == "FEE":
            fees[(int(parts[1]), int(parts[2]))] = int(parts[3])
        elif parts[0] == "CHANCE":
            key = (int(parts[1]), int(parts[2]))
            chances[key] = {
                "prd_chance": float(parts[3]),
                "solo_economy_bps": int(parts[4]),
                "enhance_service_bps": int(parts[5]),
                "enhance_service_legacy_bps": int(parts[6]),
            }
    return {"fees": fees, "chances": chances}


def load_server_snapshot(server_repo: Path) -> dict[str, Any]:
    """Compile and run JDK 21 probe against real SoloEconomy and EnhanceService."""
    repo = server_repo.resolve()
    classpath, has_jar = _build_java_classpath(repo)
    with TemporaryDirectory(prefix="l197-probe-") as tmp_str:
        tmp_dir = Path(tmp_str)
        probe_src = tmp_dir / "L197FormulaParityProbe.java"
        probe_src.write_text(JAVA_PROBE_SOURCE, encoding="utf-8")
        compile_cmd = [
            "javac", "-J-Xmx2g", "--release", "21", "-encoding", "UTF-8",
            "-cp", classpath, "-d", str(tmp_dir), str(probe_src),
        ]
        if not has_jar:
            src_root = repo / "server-source/src/main/java"
            compile_cmd[6:6] = ["-sourcepath", str(src_root)]
        res = subprocess.run(compile_cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"javac failed ({res.returncode}): {res.stderr.strip()}")
        run_cp = os.pathsep.join((str(tmp_dir), classpath))
        run_res = subprocess.run(
            ["java", "-Xmx512m", "-cp", run_cp, "L197FormulaParityProbe"],
            capture_output=True, text=True, check=False,
        )
        if run_res.returncode != 0:
            raise RuntimeError(f"java probe failed ({run_res.returncode}): {run_res.stderr.strip()}")
        return _parse_probe_output(run_res.stdout)


def _drift_record(
    formula_name: str, input_data: dict[str, Any], lua_bps: int | None,
    solo_economy_bps: int | None, enhance_service_bps: int | None,
    drift_category: str, detail: str,
) -> dict[str, Any]:
    return {
        "formula_name": formula_name, "input": input_data, "lua_bps": lua_bps,
        "solo_economy_bps": solo_economy_bps, "enhance_service_bps": enhance_service_bps,
        "drift_category": drift_category, "detail": detail,
    }


def _check_fee_samples(program: Program, server_fees: dict[tuple[int, int], int]) -> dict[str, Any]:
    drifts: list[dict[str, Any]] = []
    matched = 0
    total = 0
    for idx_lv, item_level in enumerate(FEE_ITEM_LEVELS):
        for idx_en, enh_level in enumerate(FEE_ENHANCE_LEVELS):
            total += 1
            grade = FEE_GRADES[(idx_lv + idx_en) % len(FEE_GRADES)]
            item = {"GetLevel": item_level, "GetEnhanceLevel": enh_level}
            lua_fee = program.runtime().call("GetEnhanceFee", [item])
            lua_light = program.runtime().call("GetLightEnhanceFee", [item])
            java_fee = server_fees[(item_level, enh_level)]
            inp = {"item_level": item_level, "grade": grade, "enhance_level": enh_level}
            row_ok = _verify_fee_row(inp, lua_fee, lua_light, java_fee, drifts)
            if row_ok:
                matched += 1
    edge_failures = _check_fee_edge_invariants(program, drifts)
    return {
        "status": "PASS" if not drifts else "FAIL", "total": total, "matched": matched,
        "drift_count": len(drifts), "edge_probe_count": len(FEE_EDGE_PROBES),
        "edge_invariant_failures": edge_failures, "drifts": drifts,
    }


def _verify_fee_row(
    inp: dict[str, Any], lua_fee: Any, lua_light: Any, java_fee: int, drifts: list[dict[str, Any]],
) -> bool:
    row_ok = True
    for fn_name, raw_val in (("GetEnhanceFee", lua_fee), ("GetLightEnhanceFee", lua_light)):
        if not is_valid_positive_int32(raw_val):
            drifts.append(_drift_record(
                f"Enhance.lua:{fn_name}", inp, None, java_fee, java_fee,
                "enhance_fee_invariant_violation",
                f"Fee must be positive int32 [1..{INT32_MAX}], got {raw_val!r}",
            ))
            row_ok = False
        elif int(raw_val) != java_fee:
            got = int(raw_val)
            drifts.append(_drift_record(
                f"Enhance.lua:{fn_name}", inp, got, java_fee, java_fee,
                "enhance_fee_drift",
                f"Fee mismatch: Lua={got}, SoloEconomy/EnhanceService={java_fee}",
            ))
            row_ok = False
    if not is_valid_positive_int32(java_fee):
        drifts.append(_drift_record(
            "SoloEconomy.java:enhanceFee", inp, None, java_fee, java_fee,
            "enhance_fee_invariant_violation",
            f"Server fee out of positive int32 range: {java_fee!r}",
        ))
        row_ok = False
    return row_ok


def _check_fee_edge_invariants(program: Program, drifts: list[dict[str, Any]]) -> int:
    failures = 0
    for lv, enh in FEE_EDGE_PROBES:
        item = None if lv is None else {"GetLevel": lv, "GetEnhanceLevel": enh}
        inp = {"item_level": lv, "enhance_level": enh, "edge_probe": True}
        for fn_name in ("GetEnhanceFee", "GetLightEnhanceFee"):
            val = program.runtime().call(fn_name, [item])
            if not is_valid_positive_int32(val):
                failures += 1
                drifts.append(_drift_record(
                    f"Enhance.lua:{fn_name}", inp, None, None, None,
                    "enhance_fee_invariant_violation",
                    f"Edge probe fee invalid (not positive int32): {val!r}",
                ))
    return failures


def _as_int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or math.floor(value) != value:
        return None
    return int(value)


def _check_low_tier(program: Program, server_chances: dict[tuple[int, int], dict[str, Any]]) -> dict[str, Any]:
    drifts: list[dict[str, Any]] = []
    max_float_err = 0.0
    matched = 0
    total = 0
    for level in LOW_TIER_LEVELS:
        for misses in MISS_TIERS:
            total += 1
            srv = server_chances[(level, misses)]
            row_ok, float_err = _verify_low_tier_point(program, level, misses, srv, drifts)
            max_float_err = max(max_float_err, float_err)
            if row_ok:
                matched += 1
    return {
        "status": "PASS" if not drifts else "FAIL", "range": "+0..+14", "total": total,
        "matched": matched, "drift_count": len(drifts), "max_float_error": max_float_err,
        "float_tolerance": FLOAT_TOLERANCE, "drifts": drifts,
    }


def _verify_low_tier_point(
    program: Program, level: int, misses: int, srv: dict[str, Any], drifts: list[dict[str, Any]],
) -> tuple[bool, float]:
    inp = {"level": level, "misses": misses}
    lua_chance = program.runtime().call("SoloZenithEnhanceChance", [level, misses])
    lua_prd_bps = _as_int_or_none(program.runtime().call("SoloEnhanceChanceBasisPoints", [level, misses, True]))
    lua_legacy_bps = _as_int_or_none(program.runtime().call("SoloEnhanceChanceBasisPoints", [level, misses, False]))
    solo_bps = srv["solo_economy_bps"]
    es_prd_bps = srv["enhance_service_bps"]
    es_legacy_bps = srv["enhance_service_legacy_bps"]

    row_ok = True
    float_err = 0.0
    if isinstance(lua_chance, bool) or not isinstance(lua_chance, (int, float)) or not math.isfinite(lua_chance):
        row_ok = False
        drifts.append(_drift_record(
            "Enhance.lua:SoloZenithEnhanceChance", inp, lua_prd_bps, solo_bps, es_prd_bps,
            "low_tier_prd_float_drift", f"Non-finite Lua PRD chance: {lua_chance!r}",
        ))
    else:
        float_err = abs(float(lua_chance) - srv["prd_chance"])
        if float_err >= FLOAT_TOLERANCE:
            row_ok = False
            drifts.append(_drift_record(
                "Enhance.lua:SoloZenithEnhanceChance", inp, lua_prd_bps, solo_bps, es_prd_bps,
                "low_tier_prd_float_drift",
                f"Float error {float_err:.3e} >= {FLOAT_TOLERANCE:.1e}",
            ))
    if lua_prd_bps != es_prd_bps:
        row_ok = False
        drifts.append(_drift_record(
            "Enhance.lua:SoloEnhanceChanceBasisPoints", inp, lua_prd_bps, solo_bps, es_prd_bps,
            "low_tier_prd_bps_drift",
            f"+0..+14 PRD bps mismatch: Lua={lua_prd_bps}, EnhanceService={es_prd_bps}",
        ))
    if lua_legacy_bps != solo_bps or solo_bps != es_legacy_bps:
        row_ok = False
        drifts.append(_drift_record(
            "Enhance.lua:SoloEnhanceChanceBasisPoints(legacy)", inp, lua_legacy_bps, solo_bps, es_legacy_bps,
            "low_tier_legacy_bps_drift",
            f"+0..+14 legacy bps mismatch: Lua={lua_legacy_bps}, SoloEconomy={solo_bps}, EnhanceService={es_legacy_bps}",
        ))
    return row_ok, float_err


def _check_high_tier(program: Program, server_chances: dict[tuple[int, int], dict[str, Any]]) -> dict[str, Any]:
    drifts: list[dict[str, Any]] = []
    counts = {"lua_vs_solo_economy": 0, "lua_vs_enhance_service": 0, "solo_economy_vs_enhance_service": 0}
    total = 0
    for level in HIGH_TIER_LEVELS:
        for misses in MISS_TIERS:
            total += 1
            srv = server_chances[(level, misses)]
            lua_bps = _as_int_or_none(program.runtime().call("SoloEnhanceChanceBasisPoints", [level, misses, True]))
            solo_bps = srv["solo_economy_bps"]
            es_bps = srv["enhance_service_bps"]
            lua_se_diff = lua_bps != solo_bps
            lua_es_diff = lua_bps != es_bps
            se_es_diff = solo_bps != es_bps
            counts["lua_vs_solo_economy"] += int(lua_se_diff)
            counts["lua_vs_enhance_service"] += int(lua_es_diff)
            counts["solo_economy_vs_enhance_service"] += int(se_es_diff)
            if lua_se_diff or lua_es_diff or se_es_diff:
                drifts.append(_drift_record(
                    "Enhance.lua:SoloEnhanceChanceBasisPoints",
                    {"level": level, "misses": misses},
                    lua_bps, solo_bps, es_bps,
                    "high_tier_tri_way_drift",
                    f"Tri-way drift at (+{level}, misses={misses}): "
                    f"Lua={lua_bps}, SoloEconomy={solo_bps}, EnhanceService={es_bps}",
                ))
    return {
        "status": "PASS" if not drifts else "FAIL", "range": "+15..+19", "total": total,
        "matched": total - len(drifts), "drift_count": len(drifts),
        "pairwise_drift_counts": counts, "drifts": drifts,
    }


def run_gate(
    server_repo: Path = DEFAULT_SERVER_REPO,
    enhance_lua: Path = DEFAULT_ENHANCE_LUA,
    server_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run full L197 enhancement formula parity gate and return structured report."""
    lua_path = enhance_lua.resolve()
    if not lua_path.is_file():
        raise FileNotFoundError(f"Missing Enhance.lua: {lua_path}")
    lua_source = lua_path.read_text(encoding="utf-8")
    program = Program([("Enhance.lua", lua_source)])
    snapshot = server_snapshot if server_snapshot is not None else load_server_snapshot(server_repo)

    fee_section = _check_fee_samples(program, snapshot["fees"])
    low_section = _check_low_tier(program, snapshot["chances"])
    high_section = _check_high_tier(program, snapshot["chances"])

    all_drifts = fee_section["drifts"] + low_section["drifts"] + high_section["drifts"]
    passed = len(all_drifts) == 0
    return {
        "gate": "l197_enhance_formula_parity_gate",
        "status": "PASS" if passed else "FAIL",
        "passed": passed,
        "enhance_lua": str(lua_path),
        "server_repo": str(server_repo.resolve()),
        "miss_tiers": list(MISS_TIERS),
        "fees": fee_section,
        "low_tier": low_section,
        "high_tier": high_section,
        "total_drifts": len(all_drifts),
        "drifts": all_drifts,
    }


def format_report_text(report: dict[str, Any]) -> str:
    """Format a concise human-readable release gate summary with drift diagnostics."""
    fees = report["fees"]
    low = report["low_tier"]
    high = report["high_tier"]
    pw = high["pairwise_drift_counts"]
    lines = [
        f"[L197 Formula Parity Gate] Overall: {report['status']}",
        f"  Enhance.lua : {report['enhance_lua']}",
        f"  Server repo : {report['server_repo']}",
        f"  Fees        : {fees['status']} ({fees['matched']}/{fees['total']} matched, "
        f"drifts={fees['drift_count']}, edge_failures={fees['edge_invariant_failures']})",
        f"  +0..+14 PRD : {low['status']} ({low['matched']}/{low['total']} matched, "
        f"drifts={low['drift_count']}, max_float_err={low['max_float_error']:.3e})",
        f"  +15..+19    : {high['status']} ({high['matched']}/{high['total']} matched, "
        f"drifts={high['drift_count']}, lua_vs_solo_economy={pw['lua_vs_solo_economy']}, "
        f"lua_vs_enhance_service={pw['lua_vs_enhance_service']}, "
        f"solo_economy_vs_enhance_service={pw['solo_economy_vs_enhance_service']})",
    ]
    for item in report["drifts"]:
        lines.append(
            f"  [DRIFT:{item['drift_category']}] {item['formula_name']} input={item['input']} "
            f"lua_bps={item['lua_bps']} solo_economy_bps={item['solo_economy_bps']} "
            f"enhance_service_bps={item['enhance_service_bps']} | {item['detail']}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L197 Enhance formula tri-way parity release gate.")
    parser.add_argument("--server-repo", type=Path, default=DEFAULT_SERVER_REPO, help="Path to kritika_zero repo.")
    parser.add_argument("--enhance-lua", type=Path, default=DEFAULT_ENHANCE_LUA, help="Path to Enhance.lua.")
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON report output path.")
    parser.add_argument("--format", choices=("text", "json"), default="text", help="Stdout output format.")
    args = parser.parse_args(argv)

    report = run_gate(server_repo=args.server_repo, enhance_lua=args.enhance_lua)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report_text(report))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
