# 【模块职责】在本机独立对照原文与实画画面。
# 【上游入口与下游输出】普通 Stage 目录、图册、气象表和浏览器生成证明。
# 【线程模型与不变量】同一轮内串行，外部 15 秒封顶。
# 【安全修改指南】不把示意原文线框称作商业地图或可通行证据。
"""单轮原源坐标、登记、真实城镇时钟及 Chromium 工坊输入见证。只使用本地普通 XML 和项目派生的图册。"""

import argparse
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
import sys
from threading import Thread
import time
import numpy as np
from lxml import etree as E
from PIL import Image
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "model_viewer_upgrade")]
from tools.common.p18_atlas_query import open_atlas, inventory, stage, stages, sector
import p18_stage_atlas_view as route
import p9_workshop


def sha(p):
    return sha256(Path(p).read_bytes()).hexdigest()


MIN_SKY_CHANGE_RATIO = 0.01


def parse_sector_point(raw):
    parts = [v.strip() for v in raw.strip("()").split(",")]
    if len(parts) != 2 or any(not v for v in parts):
        raise ValueError(f"SectorLimitPoints must be 2D coordinate: {raw!r}")
    pt = [float(v) for v in parts]
    if len(pt) != 2 or not all(math.isfinite(v) for v in pt):
        raise ValueError(f"SectorLimitPoints contains non-finite value: {raw!r}")
    return pt


def orig_rows(source):
    paths = {}
    for f in (source / "Database" / "Stage").rglob("*.xml"):
        data = E.parse(
            str(f), E.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
        )
        key = f.relative_to(source).as_posix().casefold()
        for ins, s in enumerate(data.xpath("/allm/Stage/item")):
            for sec, k in enumerate(s.findall("Sectors/item")):
                pts = [
                    parse_sector_point(p)
                    for p in k.xpath("SectorLimitPoints/item/@value")
                ]
                paths[key, ins, sec] = pts
    return paths


def resolution(count):
    if count == 0:
        return "missing"
    if count == 1:
        return "unique"
    return "ambiguous"


def db_proof(a):
    direct = orig_rows(a.source)
    with open_atlas(a.atlas) as db:
        allst = stages(db)
        summary = inventory(db)
        aliases = Counter(x["label"] for x in allst)
        states = Counter()
        examples = {}
        checked = 0
        closed = 0
        for s in allst:
            for sr in stage(db, s["id"])["sectors"]:
                row = sector(db, sr["id"])
                assert (
                    row["points"] == direct[s["resource"], s["ordinal"], sr["ordinal"]]
                )
                checked += len(row["points"])
                closed += bool(row["closed_in_source"])
                for gate in row["gates"]:
                    states["unlinked_positioned_gate"] += not gate["destinations"]
                    for d in gate["destinations"]:
                        count = len(d["matching_sector_rows"])
                        states[resolution(count)] += 1
                        states["different_stage"] += d["stage"] != row["stage_label"]
                        if (
                            row["stage_label"] == "Action01_St01"
                            and row["label"] == "Sector01"
                            and gate["label"] == "Warp01"
                        ):
                            examples = {
                                "source_row": row["id"],
                                "stage_row": row["stage"],
                                "target": d,
                                "source_gate": gate["point"],
                            }
        assert (
            examples
            and checked == summary["original_points"]
            and len(direct) == summary["sectors"]
        )
        lengths = db.execute(
            "select min(json_array_length(pts)),max(json_array_length(pts)) from sector"
        ).fetchone()
        return {
            **summary,
            "compared_points_exact": checked,
            "points_range_per_sector": list(lengths),
            "source_already_closed": closed,
            "duplicate_stage_labels": {k: v for k, v in aliases.items() if v > 1},
            "target_resolution": dict(states),
            "registered_other_xml_refs": summary["registry_entries"]
            - summary["registry_stage_refs"]
            - summary["registry_village_refs"],
            "sample": examples,
        }


def summary_snapshot(path):
    import sqlite3
    from contextlib import closing
    from tools.common.p18_atlas_bake import SQL, FMT

    with closing(sqlite3.connect(path)) as writer:
        writer.execute("pragma journal_mode=WAL")
        writer.executescript(SQL)
        writer.execute("insert into info values('format',?)", (json.dumps(FMT),))
        writer.execute("insert into registry values(1,'/Database/Stage/First.xml')")
        writer.execute("insert into stage values(1,'stage1',0,'First',1)")
        writer.commit()
        with open_atlas(path) as reader:
            first = inventory(reader)
            writer.execute("insert into registry values(2,'/Database/Village/Second.xml')")
            writer.execute("insert into stage values(2,'stage2',0,'Second',1)")
            writer.commit()
            queries = []
            reader.set_trace_callback(queries.append)
            second = inventory(reader)
            assert first == second, "one open atlas read mixed different database generations"
            assert len(queries) == 1, "summary is not one SQLite statement"
        with open_atlas(path) as fresh:
            current = inventory(fresh)
            assert current["definitions"] == 2 and current["registry_entries"] == 2
            assert current["registry_village_refs"] == 1 and current["registry_stage_refs"] == 1
            assert current["sectors"] == 0 and current["original_points"] is None
    return {"frozen": first, "next": current, "summary_queries": len(queries)}


def picture_hash(page, where):
    from io import BytesIO

    data = page.locator(where).screenshot()
    return np.array(Image.open(BytesIO(data)).convert("RGB"))


def operate(page, port, a, proof):
    page.goto(
        "http://127.0.0.1:" + str(port) + "/zenith/stage-atlas/", wait_until="load"
    )
    expect(page.locator("#status")).to_contain_text("只读图纸", timeout=2500)
    expect(page.locator("#stage option")).to_have_count(proof["definitions"])
    page.locator("#filter").fill("Action01_St01")
    expect(page.locator("#stage option")).to_have_count(1)
    expect(page.locator("#detail")).to_contain_text("Action01_St01 / Sector01")
    initial = picture_hash(page, "#drawing")
    page.locator("#links button").first.click()
    expect(page.locator("#detail")).to_contain_text(proof["sample"]["target"]["sector"])
    second = picture_hash(page, "#drawing")
    page.locator("#detail").scroll_into_view_if_needed()
    page.screenshot(path=str(a.out / "atlas-workshop.png"))
    page.locator("#filter").fill("P18-NoSuchStage-Row")
    expect(page.locator("#status")).to_contain_text("无匹配")
    return int(
        np.count_nonzero(
            np.any(np.abs(initial.astype(int) - second.astype(int)) > 8, axis=2)
        )
    )


def assert_sky_transitions(imgs, weathers, angles, min_ratio=MIN_SKY_CHANGE_RATIO):
    assert len(imgs) == 4 and len(weathers) == 4 and len(angles) == 4, (
        "sky witness requires 4 samples"
    )
    height, width = imgs[0].shape[:2]
    total_pixels = height * width
    assert total_pixels > 0 and all(img.shape[:2] == (height, width) for img in imgs), (
        "sky frames must share non-empty dimensions"
    )
    assert all(math.isfinite(a) and -90.0 <= a <= 90.0 for a in angles), (
        f"invalid sky solar angles: {angles}"
    )
    assert min(angles) < 0.0 < max(angles), (
        f"sky samples must cover both night (<0) and day (>0) angles: {angles}"
    )
    assert all(isinstance(w, str) and bool(w) for w in weathers), (
        f"invalid sky weather labels: {weathers}"
    )
    assert weathers[3] != weathers[2] and len(set(weathers)) >= 2, (
        f"sky samples must distinguish weather at midday: {weathers}"
    )
    changed = [
        int(np.any(np.abs(p.astype(int) - q.astype(int)) > 8, axis=2).sum())
        for p, q in zip(imgs, imgs[1:])
    ]
    ratios = [count / total_pixels for count in changed]
    assert all(ratio >= min_ratio for ratio in ratios), (
        f"sky changed pixel ratios {ratios} below {min_ratio:.2%} threshold "
        f"(changed={changed}, total_pixels={total_pixels})"
    )
    return changed, ratios


def sky(page, ss):
    # 选同一游戏日三个太阳高度 + 一个不同天气但同小时样本；按 Java 真值定位，不给 UI 硬编码颜色。
    first, mid, night = 0, 48, 24
    other = next(i for i in range(48, len(ss), 96) if ss[i][3] != ss[mid][3])
    samples = [first, night, mid, other]
    imgs = []
    cl = page.locator("#clock")
    for i in samples:
        cl.fill(str(i))
        cl.dispatch_event("input")
        imgs.append(picture_hash(page, "#sky"))
    weathers = [ss[i][3] for i in samples]
    angles = [ss[i][2] for i in samples]
    changed, ratios = assert_sky_transitions(imgs, weathers, angles)
    return {
        "selected_rows": samples,
        "actual_weather": weathers,
        "source_angles": angles,
        "changed_pixels": changed,
        "changed_pixel_ratios": ratios,
    }


def browser(a, proof):
    ss = route.almanac(a.almanac)
    app = p9_workshop.server()
    route.attach(app, [a.atlas, a.almanac])
    thread = Thread(target=app.serve_forever, daemon=True)
    thread.start()
    errors = []
    try:
        with sync_playwright() as driver:
            browser = driver.chromium.launch(
                executable_path=str(a.chromium), args=["--disable-gpu"]
            )
            page = browser.new_page(viewport={"width": 790, "height": 760})
            page.on("pageerror", lambda err: errors.append(str(err)))
            board = operate(page, app.server_address[1], a, proof)
            sk = sky(page, ss)
            assert not errors and board > 0
            version = browser.version
            browser.close()
        return {
            "map_changed_pixels": board,
            "sky": sk,
            "version": version,
            "capture_sha256": sha(a.out / "atlas-workshop.png"),
            "errors": errors,
            "java_samples": len(ss),
            "weather_counts": dict(Counter(r[3] for r in ss)),
            "altitude_range": [min(r[2] for r in ss), max(r[2] for r in ss)],
        }
    finally:
        app.shutdown()
        app.server_close()
        thread.join(1)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--summary-snapshot", type=Path)
    p.add_argument("--original-db-proof", action="store_true")
    for k in ("atlas", "source", "almanac", "chromium", "out"):
        p.add_argument("--" + k, type=Path)
    a = p.parse_args()
    if a.summary_snapshot is not None:
        print(json.dumps(summary_snapshot(a.summary_snapshot), ensure_ascii=False))
        return
    if a.original_db_proof:
        print(json.dumps(db_proof(a), ensure_ascii=False))
        return
    if not all((a.atlas, a.source, a.almanac, a.chromium, a.out)):
        p.error("full witness requires atlas, source, almanac, chromium and out")
    start = time.perf_counter()
    proof = db_proof(a)
    screen = browser(a, proof)
    result = {
        "original": proof,
        "workshop": screen,
        "atlas_bytes": a.atlas.stat().st_size,
        "atlas_sha256": sha(a.atlas),
        "almanac_sha256": sha(a.almanac),
        "wall_seconds": time.perf_counter() - start,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
