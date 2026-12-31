"""阶段证据：独立 XML/SQLite/Java/Lua/Chromium；由工程外的15秒总超时封住整轮。"""

import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import struct
import subprocess
import sys
import time

from lxml import etree as E
from playwright.sync_api import sync_playwright

TOOLS = Path(__file__).resolve().parents[1]
ROOT = TOOLS.parent
for entry in (str(ROOT), str(TOOLS)):
    if entry not in sys.path:
        sys.path.insert(0, entry)
import zenith_impact_parity as impact
from common.p18_economy_lab import GRADES
from tools.p18_tests.test_l184_diagnostics import (
    WitnessAssertionError,
    assert_eq,
    assert_ge,
    assert_gt,
    assert_lt,
    assert_true,
    emit_failure_diagnostic,
)


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def cmd(args, out=None):
    result = subprocess.run(
        list(map(str, args)), capture_output=True, text=True, check=False, timeout=10
    )
    if result.returncode:
        raise ValueError(result.stderr[-650:] or result.stdout[-650:])
    if out:
        out.write_text(result.stdout)
    return result.stdout


def java_cmd(a, name, *args, out=None):
    cp = os.pathsep.join(
        map(
            str,
            [
                a.directory / "witness-classes",
                a.directory / "server.jar",
                a.server / "app/lib/*",
            ],
        )
    )
    return cmd(
        [a.java, "-XX:ActiveProcessorCount=2", "-Xms24m", "-cp", cp, name, *args], out
    )


def level_proof(a):
    d = a.directory
    response = java_cmd(
        a,
        "org.jfzr.feature.zenith.P18EconomyProbe",
        d / "root",
        d / "curves.tsv",
        d / "solo.tsv",
        ",".join(GRADES),
        d / "ratios.tsv",
        d / "bad",
    )
    root = E.parse(str(d / "stock/StageCorrectSettingInfo.xml"))
    original = {
        int(n.find("key").get("value")): [
            float(x.get("value")) for x in n.xpath("value/item/value")
        ]
        for n in root.xpath("//StageCorrectSettingList/item")
    }
    actual = [
        [float(i) for i in line.split()]
        for line in (d / "curves.tsv").read_text().splitlines()
    ]
    assert_eq(len(actual), 61, check="economy.level_curve_rows")
    assert_eq(
        sum(len(x) - 1 for x in actual), 793, check="economy.level_curve_values"
    )
    for lv, *vals in actual:
        expected_vals = original[int(lv)]
        assert_eq(
            len(vals),
            len(expected_vals),
            check="economy.level_curve_columns",
            case={"level": int(lv)},
        )
        for col_idx, (v, n) in enumerate(zip(vals, expected_vals)):
            assert_true(
                struct.pack(">d", v) == struct.pack(">d", n),
                check="economy.level_curve_f64_exact",
                expected=n,
                actual=v,
                case={"level": int(lv), "col": col_idx},
                message="IEEE-754 double bit pattern mismatch in level curve",
            )
    caps = ((0.05, 35), (0.10, 10), (0.15, 10), (0.2, 8), (0.5, 2.5))
    err = 0.0
    seen = set()
    for line in (d / "ratios.tsv").read_text().splitlines():
        fs = line.split()
        lo, hi = map(int, fs[:2])
        seen.add((lo, hi))
        src, dst = original[lo], original[hi]
        ratios = [
            max(low, min(high, dst[j] / src[j])) for j, (low, high) in enumerate(caps)
        ]
        ratios.extend(
            (
                dst[11] / src[11],
                dst[12] / src[12],
                max(0.35, min(1.5, 1 / math.sqrt(max(0.25, ratios[0])))),
            )
        )
        err = max(
            err, max(abs(x - float(y)) for x, y in zip(ratios, fs[2:10], strict=True))
        )
        assert_eq(
            fs[-1],
            str(abs(lo - hi) >= 5).lower(),
            check="economy.ratio_gap_flag",
            case={"lo": lo, "hi": hi},
        )
    assert_eq(len(seen), 3721, check="economy.ratio_pair_count")
    assert_lt(err, 1e-12, check="economy.max_stat_ratio_error")
    reject = [x for x in response.splitlines() if x.startswith("rejected ")]
    assert_eq(
        len(reject),
        5,
        check="economy.rejected_bad_inputs_count",
        case={"rejected": reject},
    )
    return {
        "levels": 61,
        "columns": 13,
        "equal_f64": 793,
        "pairs": len(seen),
        "max_stat_ratio_error": err,
        "rejected_bad_inputs": reject,
        "actual_ratio_sha256": sha(d / "ratios.tsv"),
    }


def mirrored(a):
    d = a.directory / "parity"
    src = d / "samples.tsv"
    table = impact.table_values(a.directory / "stock/RequiredValueTable.lua")
    with src.open("x") as f:
        for seed in range(6401, 16401):
            f.write("\t".join(map(str, impact.sample(seed, table))) + "\n")
    java_cmd(a, impact.CLASS, a.formula_root, src, d / "java.tsv")
    cmd([a.lua, TOOLS / "zenith_impact_rows.lua", impact.MIRROR, src], d / "lua.tsv")
    maxima = [0.0] * 8
    between = [0.0] * 8
    for i, (s, j, l) in enumerate(
        zip(
            *(p.read_text().splitlines() for p in (src, d / "java.tsv", d / "lua.tsv")),
            strict=True,
        )
    ):
        row = [float(v) for v in s.split()]
        row[20] = int(row[20])
        expected = impact.reference(row)
        impact.compare(j.split(), expected, 6401 + i, maxima)
        impact.compare(l.split(), expected, 6401 + i, maxima)
        impact.cross_check(j.split(), l.split(), 6401 + i, between)
    return {
        "rows": 10_000,
        "components": 8,
        "flags_and_damage_exact": 10_000,
        "max_abs_to_python": max(maxima),
        "max_java_lua_abs": max(between),
        "impact_actual_sha256": sha(d / "java.tsv"),
        "scope": "opt-in Zenith mirror, not the 18 native formulas",
    }


def growth(a):
    jgrow = java_cmd(a, "org.jfzr.game.ZenithGrowthRegression")
    lgrow = cmd(
        [
            a.lua,
            TOOLS / "zenith_growth_rows.lua",
            TOOLS.parent / "Resource/Common/Script/Formula/ZenithGrowth.lua",
        ]
    )
    assert_eq(jgrow, lgrow, check="economy.growth_java_lua_parity")
    assert_eq(len(jgrow.splitlines()), 150, check="economy.growth_row_count")
    return {
        "growth_rows": 150,
        "growth_integer_values": 300,
        "sha256": hashlib.sha256(jgrow.encode()).hexdigest(),
    }


def sql_proof(a):
    d = a.directory
    bake = json.loads(
        cmd(
            [
                sys.executable,
                TOOLS / "kritika_ctl.py",
                "economy-bake",
                "--formulas",
                d / "stock",
                "--quests",
                a.quests,
                "--lua",
                a.lua,
                "--rules",
                d / "stock",
                "--output",
                d / "study.sqlite",
            ]
        )
    )
    db = sqlite3.connect((d / "study.sqlite").resolve().as_uri() + "?mode=ro", uri=True)
    known = {
        (n, g, s): (c, e, f)
        for n, g, s, c, e, f in db.execute(
            "SELECT level,grade,step,common,equip,enhance FROM native"
        )
    }
    assert_eq(len(known), 4500, check="economy.sqlite_native_rows")
    same = [0, 0, 0]
    maxdiff = [0, 0, 0]
    count = 0
    for n, g, s, *nums in csv.reader((d / "solo.tsv").open(), delimiter="\t"):
        actual = known[int(n), g, int(s)]
        count += 1
        for i, (x, y) in enumerate(zip(actual, map(int, nums), strict=True)):
            same[i] += x == y
            maxdiff[i] = max(maxdiff[i], abs(x - y))
    assert_eq(count, 4500, check="economy.solo_tsv_rows")
    ledgers = {}
    xml_gold = E.parse(str(a.quests)).xpath(
        "/allm/Quests/item/CompleteReward/Gold/@value"
    )
    for scenario in ("reference", "drop_stress"):
        args = ["--html", d / "economy.html"] if scenario == "reference" else []
        info = json.loads(
            cmd(
                [
                    sys.executable,
                    TOOLS / "kritika_ctl.py",
                    "economy-lab",
                    "--database",
                    d / "study.sqlite",
                    "--scenario",
                    scenario,
                    "--rule-group",
                    "EQUIPMENT",
                    *args,
                ]
            )
        )
        rows = db.execute(
            "SELECT day,opening,quest,drops,vendor,fees,trades,turnover,closing,carry FROM daily "
            "WHERE scenario=? ORDER BY day",
            (scenario,),
        ).fetchall()
        assert_eq(
            len(rows), 365, check="economy.ledger_days", case={"scenario": scenario}
        )
        for day, op, q, dr, v, f, _, _, cl, carry in rows:
            assert_eq(
                cl,
                op + q + dr + v - f,
                check="economy.ledger_daily_balance",
                case={"scenario": scenario, "day": day},
            )
            assert_ge(
                carry,
                0,
                check="economy.ledger_carry_lower",
                case={"scenario": scenario, "day": day},
            )
            assert_lt(
                carry,
                3,
                check="economy.ledger_carry_upper",
                case={"scenario": scenario, "day": day},
            )
        for left, right in zip(rows, rows[1:]):
            assert_eq(
                right[1],
                left[8],
                check="economy.ledger_carryover_continuity",
                case={"scenario": scenario, "day": right[0]},
            )
        assert_eq(
            sum(x[2] for x in rows),
            24 * sum(map(int, xml_gold)),
            check="economy.ledger_quest_gold_total",
            case={"scenario": scenario},
        )
        assert_gt(
            info["last"]["turnover"],
            0,
            check="economy.ledger_last_turnover",
            case={"scenario": scenario},
        )
        ledgers[scenario] = {
            "observed_cpi": [info["cpi_low"], info["cpi_high"], info["last"]["cpi"]],
            "outside_band": info["outside_12pct_days"],
            "opening": rows[0][1],
            "closing": rows[-1][8],
            "quest": sum(x[2] for x in rows),
            "drops": sum(x[3] for x in rows),
            "vendor": sum(x[4] for x in rows),
            "fees": sum(x[5] for x in rows),
            "trades": sum(x[6] for x in rows),
            "turnover": sum(x[7] for x in rows),
            "untraded_basket_days": sum(x[9] for x in rows),
        }
    q = db.execute("SELECT COUNT(*),sum(gold) FROM quest_gold").fetchone()
    db.close()
    return {
        "bake": bake,
        "stock_vs_solo": {
            "columns": ["common", "equipment", "enhance"],
            "matched_of_4500": same,
            "max_abs_difference": maxdiff,
        },
        "registered_quest_rows_gold": q,
        "ledgers": ledgers,
    }


def page(a):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=str(a.chromium), args=["--no-sandbox", "--disable-gpu"]
        )
        context = browser.new_context(
            viewport={"width": 820, "height": 700}, offline=True
        )
        tab = context.new_page()
        tab.goto((a.directory / "economy.html").resolve().as_uri(), wait_until="load")
        graph = tab.locator("svg polyline").get_attribute("points").split()
        tab.locator("summary").click()
        n = tab.locator("tbody tr").count()
        assert_eq(len(graph), 365, check="economy.page_chart_vertices")
        assert_eq(n, 365, check="economy.page_expanded_rows")
        assert_true(
            tab.locator("tbody tr").first.is_visible(),
            check="economy.page_first_row_visible",
        )
        tab.locator("summary").click()
        tab.screenshot(path=str(a.directory / "economy.png"))
        version = browser.version
        browser.close()
    return {
        "offline_browser": version,
        "chart_vertices": len(graph),
        "expanded_rows": n,
        "screenshot_sha256": sha(a.directory / "economy.png"),
    }


def main():
    p = argparse.ArgumentParser()
    for k in (
        "directory",
        "server",
        "java",
        "lua",
        "formula-root",
        "quests",
        "chromium",
    ):
        p.add_argument("--" + k, required=True, type=Path)
    p.add_argument(
        "--full-impact",
        action="store_true",
        help="只在统一阶段三跑既有 10000 行 Java/Lua 实际门槛；轻量默认不冒充",
    )
    a = p.parse_args()
    start = time.perf_counter()
    result = {}
    try:
        result["level_curve"] = level_proof(a)
        result["growth"] = growth(a)
        result["mirror"] = (
            mirrored(a)
            if a.full_impact
            else {"ran": False, "reason": "historical 10000-row minimum"}
        )
        result["econ"] = sql_proof(a)
        result["page"] = page(a)
    except WitnessAssertionError as exc:
        result["smoke_seconds"] = time.perf_counter() - start
        emit_failure_diagnostic(
            exc,
            proof_path=a.directory / "proof.json",
            partial_proof=result,
            check="economy_witness",
        )
        sys.exit(1)
    result["smoke_seconds"] = time.perf_counter() - start
    (a.directory / "proof.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n"
    )
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
