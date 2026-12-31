"""阶段证据：独立 XML/SQLite/Java/Lua/Chromium；由工程外的15秒总超时封住整轮。"""

import argparse
from contextlib import closing
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time

from lxml import etree as E
from playwright.sync_api import sync_playwright

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import zenith_impact_parity as impact
from common.p18_economy_lab import GRADES


def sha(p):
    with Path(p).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def atomic_copy(src, dst):
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", dir=dst.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out_fh, Path(src).open("rb") as in_fh:
            shutil.copyfileobj(in_fh, out_fh)
        os.replace(tmp_path, dst)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_text(dst, text):
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", dir=dst.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out_fh:
            out_fh.write(text)
        os.replace(tmp_path, dst)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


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


def level_proof(a, work_dir=None):
    d = a.directory
    if work_dir is None:
        with tempfile.TemporaryDirectory(prefix="p18-economy-level-") as tmpdir:
            return level_proof(a, work_dir=Path(tmpdir))
    curves_path = work_dir / "curves.tsv"
    solo_path = work_dir / "solo.tsv"
    ratios_path = work_dir / "ratios.tsv"
    response = java_cmd(
        a,
        "org.jfzr.feature.zenith.P18EconomyProbe",
        d / "root",
        curves_path,
        solo_path,
        ",".join(GRADES),
        ratios_path,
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
        for line in curves_path.read_text(encoding="utf-8").splitlines()
    ]
    assert len(actual) == 61 and sum(len(x) - 1 for x in actual) == 793
    for lv, *vals in actual:
        assert all(
            struct.pack(">d", v) == struct.pack(">d", n)
            for v, n in zip(vals, original[int(lv)], strict=True)
        )
    caps = ((0.05, 35), (0.10, 10), (0.15, 10), (0.2, 8), (0.5, 2.5))
    err = 0.0
    seen = set()
    for line in ratios_path.read_text(encoding="utf-8").splitlines():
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
        assert fs[-1] == str(abs(lo - hi) >= 5).lower()
    assert len(seen) == 3721 and err < 1e-12
    reject = [x for x in response.splitlines() if x.startswith("rejected ")]
    assert len(reject) == 5
    ratio_digest = sha(ratios_path)
    if getattr(a, "keep_artifacts", False):
        atomic_copy(curves_path, d / "curves.tsv")
        atomic_copy(solo_path, d / "solo.tsv")
        atomic_copy(ratios_path, d / "ratios.tsv")
    return {
        "levels": 61,
        "columns": 13,
        "equal_f64": 793,
        "pairs": len(seen),
        "max_stat_ratio_error": err,
        "rejected_bad_inputs": reject,
        "actual_ratio_sha256": ratio_digest,
    }


def mirrored(a):
    table = impact.table_values(a.directory / "stock/RequiredValueTable.lua")
    with tempfile.TemporaryDirectory(prefix="p18-economy-parity-") as tmpdir:
        work = Path(tmpdir)
        src = work / "samples.tsv"
        java_out = work / "java.tsv"
        lua_out = work / "lua.tsv"
        with src.open("w", encoding="utf-8") as f:
            for seed in range(6401, 16401):
                f.write("\t".join(map(str, impact.sample(seed, table))) + "\n")
        java_cmd(a, impact.CLASS, a.formula_root, src, java_out)
        cmd([a.lua, TOOLS / "zenith_impact_rows.lua", impact.MIRROR, src], lua_out)
        maxima = [0.0] * 8
        between = [0.0] * 8
        for i, (s, j, l) in enumerate(
            zip(
                *(
                    p.read_text(encoding="utf-8").splitlines()
                    for p in (src, java_out, lua_out)
                ),
                strict=True,
            )
        ):
            row = [float(v) for v in s.split()]
            row[20] = int(row[20])
            expected = impact.reference(row)
            impact.compare(j.split(), expected, 6401 + i, maxima)
            impact.compare(l.split(), expected, 6401 + i, maxima)
            impact.cross_check(j.split(), l.split(), 6401 + i, between)
        impact_digest = sha(java_out)
        if getattr(a, "keep_artifacts", False):
            parity_dir = a.directory / "parity"
            atomic_copy(src, parity_dir / "samples.tsv")
            atomic_copy(java_out, parity_dir / "java.tsv")
            atomic_copy(lua_out, parity_dir / "lua.tsv")
    return {
        "rows": 10_000,
        "components": 8,
        "flags_and_damage_exact": 10_000,
        "max_abs_to_python": max(maxima),
        "max_java_lua_abs": max(between),
        "impact_actual_sha256": impact_digest,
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
    assert jgrow == lgrow and len(jgrow.splitlines()) == 150
    return {
        "growth_rows": 150,
        "growth_integer_values": 300,
        "sha256": hashlib.sha256(jgrow.encode()).hexdigest(),
    }


def sql_proof(a, work_dir=None):
    d = a.directory
    if work_dir is None:
        with tempfile.TemporaryDirectory(prefix="p18-economy-sql-") as tmpdir:
            return sql_proof(a, work_dir=Path(tmpdir))
    db_path = work_dir / "study.sqlite"
    html_path = work_dir / "economy.html"
    solo_path = work_dir / "solo.tsv"
    if not solo_path.exists():
        solo_path = d / "solo.tsv"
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
                db_path,
            ]
        )
    )
    with closing(
        sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        known = {
            (n, g, s): (c, e, f)
            for n, g, s, c, e, f in db.execute(
                "SELECT level,grade,step,common,equip,enhance FROM native"
            )
        }
        assert len(known) == 4500
        same = [0, 0, 0]
        maxdiff = [0, 0, 0]
        count = 0
        with solo_path.open(encoding="utf-8") as fh:
            for n, g, s, *nums in csv.reader(fh, delimiter="\t"):
                actual = known[int(n), g, int(s)]
                count += 1
                for i, (x, y) in enumerate(zip(actual, map(int, nums), strict=True)):
                    same[i] += x == y
                    maxdiff[i] = max(maxdiff[i], abs(x - y))
        assert count == 4500
        ledgers = {}
        xml_gold = E.parse(str(a.quests)).xpath(
            "/allm/Quests/item/CompleteReward/Gold/@value"
        )
        for scenario in ("reference", "drop_stress"):
            args = ["--html", html_path] if scenario == "reference" else []
            info = json.loads(
                cmd(
                    [
                        sys.executable,
                        TOOLS / "kritika_ctl.py",
                        "economy-lab",
                        "--database",
                        db_path,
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
            assert len(rows) == 365 and all(
                op + q + dr + v - f == cl
                for _, op, q, dr, v, f, _, _, cl, _ in rows
            )
            assert all(left[8] == right[1] for left, right in zip(rows, rows[1:]))
            assert sum(x[2] for x in rows) == 24 * sum(map(int, xml_gold))
            assert all(0 <= x[9] < 3 for x in rows) and info["last"]["turnover"] > 0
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
    if getattr(a, "keep_artifacts", False):
        atomic_copy(db_path, d / "study.sqlite")
        if html_path.exists():
            atomic_copy(html_path, d / "economy.html")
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


def page(a, work_dir=None):
    if work_dir is None:
        with tempfile.TemporaryDirectory(prefix="p18-economy-page-") as tmpdir:
            return page(a, work_dir=Path(tmpdir))
    html_path = work_dir / "economy.html"
    if not html_path.exists():
        html_path = a.directory / "economy.html"
    png_path = work_dir / "economy.png"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=str(a.chromium), args=["--no-sandbox", "--disable-gpu"]
        )
        try:
            context = browser.new_context(
                viewport={"width": 820, "height": 700}, offline=True
            )
            tab = context.new_page()
            tab.goto(html_path.resolve().as_uri(), wait_until="load")
            graph = tab.locator("svg polyline").get_attribute("points").split()
            tab.locator("summary").click()
            n = tab.locator("tbody tr").count()
            assert (
                len(graph) == 365
                and n == 365
                and tab.locator("tbody tr").first.is_visible()
            )
            tab.locator("summary").click()
            tab.screenshot(path=str(png_path))
            version = browser.version
        finally:
            browser.close()
    png_digest = sha(png_path)
    if getattr(a, "keep_artifacts", False):
        atomic_copy(png_path, a.directory / "economy.png")
    return {
        "offline_browser": version,
        "chart_vertices": len(graph),
        "expanded_rows": n,
        "screenshot_sha256": png_digest,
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
    p.add_argument(
        "--keep-artifacts",
        action="store_true",
        help="显式将中间产物原子复制到 --directory",
    )
    a = p.parse_args()
    start = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="p18-economy-") as tmpdir:
        work_dir = Path(tmpdir)
        result = {
            "level_curve": level_proof(a, work_dir=work_dir),
            "growth": growth(a),
            "mirror": mirrored(a)
            if a.full_impact
            else {"ran": False, "reason": "historical 10000-row minimum"},
            "econ": sql_proof(a, work_dir=work_dir),
            "page": page(a, work_dir=work_dir),
        }
    result["smoke_seconds"] = time.perf_counter() - start
    atomic_write_text(
        a.directory / "proof.json",
        json.dumps(result, indent=2, allow_nan=False) + "\n",
    )
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
