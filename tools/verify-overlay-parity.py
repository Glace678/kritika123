#!/usr/bin/env python3
# 【模块职责】保留原版公式离线自检，另提供显式选择的实编双端伤害和强化对照。
# 【上游入口与下游输出】从命令行运行；默认只读原始资源，专项模式输出独立的逐条核验数据。
# 【线程模型与不变量】单控制进程逐轮调用 Java、Lua，强化仅用一次性合成角色，不加载真实玩家库。
# 【安全修改指南（供人类与轻量 AI 阅读）】不得以专项替代旧版基线校验，不拿离线镜像声称游戏 UI 已实测。
"""Offline, standard-library verifier for one pinned server / client asset pair.
Pass the untouched Resource directory, not an installed overlay. No DLLs, network,
JVM, writeable database, real accounts, or generated application code are used by the classic check.
The explicit --zenith-impact and --zenith-enhance checks use Java and Lua 5.1.
Only the latter creates fresh disposable SQLite fixtures. Neither touches a player database.
"""

import argparse
import collections
import hashlib
import json
import math
import sqlite3
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from contextlib import closing
from formula_subset import FormulaError, Program

BASE = Path(__file__).resolve().parents[1]
OVERLAY = BASE / "Resource/Common/Script/Formula"
REFERENCE = "3f2a92796166dda5b103bc8a07f8c73a019f7ccb"
SERVER_HASHES = {
    "balance/SoloEconomy": (
        "a7bab31cf425074a2a3118c20dc64749d5f73aadca4425a3ebaa1e2f2bffa9a3",
        "a7bab31cf425074a2a3118c20dc64749d5f73aadca4425a3ebaa1e2f2bffa9a3",
        # CP237: 26,712 complete existing formula oracle + integer-boundary rows,
        # freshly compiled current Java matched actual existing Lua byte for byte.
        "e00e8df3411b6e5cbf851b4ac96b751ad5778bce063a75a28122569a4fed0452",
    ),
    "balance/EnhanceService": (
        "7123a0d970f918c905f620a8147d5996c7fed986287d982ed7ecadb2e4380003",
        "7123a0d970f918c905f620a8147d5996c7fed986287d982ed7ecadb2e4380003",
    ),
    "game/TownShopSync": (
        "b56ddbd37d66db8833f6049528b1d164f5046739bf68d55ff0db278eb99b298a",
        "c2129da600dcc74771a5b26cac75e17adb54b744ac269d2ba91e927087f80aec",
    ),
    "economy/SalvageFormulas": (
        "6dd80efe7062a1d1eb129f5645e35e19f82e3309087cfe30bcb4a76671f90eaa",
        "968b8b9c7e13001a2e86d3fc0c4f2a5bc57abe22eabeaa522eb034efe03835d4",
        "570838b289bcaa271230855fa2d7c4b02e32f7c7f35ee2a164b33e1e0e4c1f08",
    ),
    "economy/DisassembleService": (
        "db7548bf51bb5fbe3450e1a710b3117193003b6b6a2bf71acaf39fdd2376ea31",
        "db7548bf51bb5fbe3450e1a710b3117193003b6b6a2bf71acaf39fdd2376ea31",
    ),
    "combat/DamageFormulaEngine": (
        "3826c1797c46eb0deecaeba128967d074c454e5514df3f5333e75230751a0c5e",
        "ddc64867c2365091e5d19ac0a011593721533efe04a7ca2abaa6a79a65ff0432",
        "4dfe5604f7c500d2f67d625b6b2984628504ce37eb602e04edf3f10595cfcd79",
    ),
}
GOLDEN = "4a1811a89ae582a48d5b16f99bd3ff032f4ef30fcafd94ccfe191ad7054fbc2b"
GRADES = ("LOW", "MIDDLE", "HIGH", "RARE", "RARE1", "RARE2", "RARE3", "LEGENDARY", "MYTH", "HEAVEN")
CATEGORIES = ("COMMON", "CONSUME", "MATERIAL", "EQUIPMENT", "WEAPON", "ARMOR", "ACCESSORY", "", "OTHER")
SQL = """SELECT DISTINCT Id,CAST(ItemLevel AS INTEGER),Grade,InventoryTab,EquipInfo_EquipPart FROM ItemInfo
WHERE InventoryTab='EQUIPMENT_TAB' AND Disassemblable='true' AND COALESCE(EquipInfo_EquipPart,'')<>''
AND COALESCE(Grade,'')<>'' AND CAST(ItemLevel AS INTEGER)>0 ORDER BY ItemLevel,Grade,Id"""
NAMES = ("PriceTable", "GetPrice", "GetDisassembleFee", "GetDisassembleOutputId")


def require(ok, why):
    if not ok:
        raise ValueError(why)


def check(got, want, kind, args=()):
    if got != want:
        raise ValueError(f"{kind} drift at {args!r}: client={got!r}, pinned server={want!r}")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def read(p):
    require(p.is_file() and p.stat().st_size <= 1 << 20, "missing/oversize formula " + p.name)
    return p.read_bytes().decode("latin1")


def clamp(v, a, b):
    return max(a, min(b, v))


def price(level, grade, category):
    g = dict(zip(GRADES, (1, 2, 3, 4, 4, 4, 4, 5, 6, 7))).get((grade or "").upper(), 1)
    cat = (category or "").upper()
    if cat in CATEGORIES[:3]:
        k = 1
    else:
        if cat in CATEGORIES[3:7]:
            k = 2
        else:
            k = 0
    return k * clamp(level, 1, 150) * g


def economy(override=None):
    scripts = [
        (n, str(override[n]) if override and n in override else read(OVERLAY / (n + ".lua")))
        for n in ("GetPrice", "Enhance")
    ]
    prog = Program(scripts)
    tot = collections.Counter()
    for level in (*range(1, 151), -20, 0, 151, 200):
        for grade in (*GRADES, "rare", None, "UNKNOWN"):
            for cat in (*CATEGORIES, "equipment", None):
                args = (level, grade, cat)
                check(prog.runtime().call("GetSellPrice", args), price(*args), "sell", args)
                tot["sell_fallback"] += 1
        for e in range(-1, 22):
            item = {"GetLevel": level, "GetEnhanceLevel": e}
            want = 10 + 2 * clamp(level, 1, 150) + 5 * clamp(e, 0, 20) ** 2
            for n in ("GetEnhanceFee", "GetLightEnhanceFee"):
                check(prog.runtime().call(n, [item]), want, n, (level, e))
                tot["enhancement_fee"] += 1
    for e in range(-2, 24):
        for misses in range(-2, 14):
            check(
                prog.runtime().call("SoloEnhanceChanceBasisPoints", [e, misses]),
                clamp(10000 - 420 * clamp(e, 0, 20) + 1000 * clamp(misses, 0, 10), 1800, 10000),
                "enhancement chance",
                (e, misses),
            )
            tot["enhancement_chance"] += 1
    return dict(tot)


def base_checks(server):
    for cls, h in SERVER_HASHES.items():
        p = server / "server-source/src/main/java/org/jfzr" / (cls + ".java")
        require(
            sha(p.read_bytes().replace(b"\r\n", b"\n")) in (h if isinstance(h, tuple) else (h,)),
            f"{cls} changed: review and re-certify the oracle before accepting new results",
        )


def programs(folder):
    native = Program([(n, read(folder / (n + ".lua"))) for n in NAMES])

    def effective(n):
        p = OVERLAY / (n + ".lua")
        return read(p if p.exists() else folder / (n + ".lua"))

    installed = Program([(n, effective(n)) for n in NAMES])
    return native, installed


def quote(p, row, roll):
    r = p.runtime(roll)
    k = r.call("GetDisassembleOutputId", row)
    v = r.call("GetDisassembleFee", row[:3])
    require(
        isinstance(k, str) and bool(k) and math.isfinite(v) and v >= 0,
        "invalid output from salvage evaluator",
    )
    return k, max(1, math.floor(v))


def salvage(native, installed, db):
    digest = hashlib.sha256()
    n = 0
    for row in db.execute(SQL):
        for roll in (0.0125, 0.9375):
            a = quote(installed, row, roll)
            b = quote(native, row, roll)
            check(a, b, "salvage", (row[0], roll))
            if n:
                digest.update(b"\n")
            digest.update(f"{a[0]}\t{a[1]}".encode())
            n += 1
    require(
        n == 42750 and digest.hexdigest() == GOLDEN,
        "reference catalog/output drift; not the pinned Java + native Lua vector corpus",
    )

    def event_treasure_boxes():
        result = []
        for b in (15, 30, 40, 50, 60):
            for i in range(1, 6):
                result.append("Event_Halloween_TreasureBox_" + str(b) + "_" + str(i))
        return result

    special = event_treasure_boxes()
    special += [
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
    extra = 0
    for idx in special:
        for lvl in (1, 64, 65, 70, 75):
            for grade in GRADES:
                args = [idx, lvl, grade]
                check(
                    installed.runtime().call("GetDisassembleFee", args),
                    max(1, math.floor(native.runtime().call("GetDisassembleFee", args))),
                    "special fee",
                    (idx, lvl, grade),
                )
                extra += 1
    return {"equipment_quotes": n, "sha256": digest.hexdigest(), "special_fee_cases": extra}


def native_catalog_offers(xmlroot, source, value):
    path = (xmlroot / source).resolve()
    require(xmlroot in path.parents and path.stat().st_size < 64 << 20, "bad catalog path/size")
    data = collections.defaultdict(set)
    for s in ET.parse(path).getroot().findall(".//ShopInfos/item"):
        for sale in s.findall("./SellItems/item"):
            gold = value(sale, "Price/Gold", "0")
            if int(gold or "0") > 0:
                data[value(s, "Id"), value(sale, "Id"), value(sale, "OutputItemId")].add(
                    (int(gold), int(value(sale, "OutputItemStackCount", "1") or "1") or 1)
                )
    return data


def offers(resource, db):
    # Compare native XML to the authoritative gold prices imported into SQLite. A
    # valid offer price is not necessarily an eligible offer for a particular role.
    xmlroot = (resource / "Common/Database").resolve()
    by_file = {}
    n = 0

    def value(e, path, default=""):
        k = e.find(path)
        return k.get("value", default) if k is not None else default

    for (
        source,
        shop,
        id_,
        item,
        amount,
        stack,
    ) in db.execute(
        """SELECT sh.src_file,sh.Id,si.Id,si.OutputItemId,CAST(si.Price_Gold AS INTEGER),
        COALESCE(NULLIF(CAST(si.OutputItemStackCount AS INTEGER),0),1)
        FROM SellItem si JOIN ShopInfo sh ON sh.row_id=si.Shop_row_id
        WHERE sh.IsCanonical=1 AND si.RowKind='GOODS' AND CAST(si.Price_Gold AS INTEGER)>0
        ORDER BY sh.row_id,si.row_id"""
    ):
        if source not in by_file:
            by_file[source] = native_catalog_offers(xmlroot, source, value)
        want = by_file[source].get((shop, id_, item), set())
        require(want == {(amount, stack)}, f"catalog buy-price/stack drift at {shop}:{id_}")
        n += 1
    require(n > 0, "no canonical gold offers")
    return n


def disassembly_catalog(root, db):
    native = collections.defaultdict(list)
    indexed = collections.defaultdict(list)
    for entry in ET.parse(root / "ItemDisassemblyInfo.xml").getroot().findall("./ItemDisassemblyInfos/item"):
        key = entry.find("Id").get("value")
        native.setdefault(key, [])
        for child in entry.findall("./DisassemblyOutputs/item"):
            native[key].append((child.find("ItemId").get("value"), child.find("QuantityRange").get("value")))
    for key, item, quantity in db.execute(
        """SELECT i.Id,d.ItemId,d.QuantityRange FROM ItemDisassemblyInfo i LEFT JOIN DisassemblyOutput d
        ON d._parent_table='ItemDisassemblyInfo' AND CAST(d._parent_row_id AS INTEGER)=i.row_id
        ORDER BY i.row_id,CAST(d._ordinal AS INTEGER),d.row_id"""
    ):
        indexed.setdefault(key, [])
        if item is not None:
            indexed[key].append((item, quantity))
    require(native == indexed, "disassembly catalog output item/range drift")
    return native


def explicit_xml_prices(source):
    require(source.stat().st_size < 192 << 20, "oversized item catalog")
    available = collections.Counter()
    for _, entry in ET.iterparse(source, events=("end",)):
        if entry.tag != "item":
            continue
        item = entry.find("Id")
        price = entry.find("SellPrice")
        if item is None or price is None:
            entry.clear()
            continue
        value = price.get("value")
        if value is None:
            entry.clear()
            continue
        amount = int(value)
        if amount >= 0:
            available[item.get("value"), amount] += 1
        entry.clear()
    return available


def explicit_sell_prices(root, db):
    checked = unavailable = 0
    for name, count in db.execute(
        """SELECT src_file,count(*) FROM ItemInfo WHERE SellPrice IS NOT NULL AND CAST(SellPrice AS INTEGER)>=0 GROUP BY src_file"""
    ):
        source = (root / name).resolve()
        require(root in source.parents and source.suffix.lower() == ".xml", "invalid catalog file")
        if not source.exists():
            unavailable += count
            continue
        available = explicit_xml_prices(source)
        indexed = collections.Counter(
            db.execute(
                "SELECT Id,CAST(SellPrice AS INTEGER) FROM ItemInfo WHERE src_file=? AND SellPrice IS NOT NULL AND CAST(SellPrice AS INTEGER)>=0",
                (name,),
            )
        )
        require(available == indexed, "explicit sell-price drift in " + name)
        checked += count
    return checked, unavailable


def catalog_detail(resource, db):
    """Audit visible explicit sell overrides and complete ordered material/range rows."""
    root = (resource / "Common/Database").resolve()
    native = disassembly_catalog(root, db)
    checked, unavailable = explicit_sell_prices(root, db)
    return {
        "disassembly_catalog_keys": len(native),
        "disassembly_material_ranges": sum(map(len, native.values())),
        "explicit_sell_prices_xml_checked": checked,
        "explicit_sell_prices_xml_unavailable": unavailable,
    }


def selftest():
    counts = economy()
    p = Program(
        [
            (
                "fixture",
                "T={}; T[1]=3; function F(n) local a=0; if n==0 then return a or 7 else return T[1] end end",
            )
        ]
    )
    check(p.runtime().call("F", [0]), 0, "Lua zero is true")
    check(p.runtime().call("F", [1]), 3, "index")
    try:
        economy({"Enhance": read(OVERLAY / "Enhance.lua").replace("10 + 2 * lv", "11 + 2 * lv")})
    except ValueError as refusal:
        require(str(refusal).startswith("GetEnhanceFee drift at "),
                "changed fee failed for the wrong reason: " + str(refusal))
    else:
        raise AssertionError("changed fee was not detected")
    try:
        Program([("fixture", 'function F() return os.execute("x") end')]).runtime().call("F", [])
    except FormulaError as refusal:
        require(str(refusal) == "unsupported/recursive call: os.execute",
                "unknown builtin failed for the wrong reason: " + str(refusal))
    else:
        raise AssertionError("unknown builtin was accepted")
    return {"self_test": True, **counts}


def classic(resource_root, server_repo, database):
    base_checks(server_repo)
    folder = resource_root / "Common/Script/Formula"
    expected = json.loads((BASE / "tools/formula-source-sha256.json").read_text(encoding="utf-8"))
    require(set(expected) == {f.name for f in folder.glob("*.lua")}, "original 19-script inventory drift")
    for name, digest in expected.items():
        source = folder / name
        require(source.stat().st_size <= 1 << 20 and sha(source.read_bytes()) == digest,
                "original formula changed: " + name)
    native, installed = programs(folder)
    database = (database or resource_root.parent / "jfzr.db").resolve()
    require(database.is_file(), "supply offline SQLite catalog with --db")
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        conn.execute("PRAGMA temp_store=MEMORY")
        return {
            "reference": REFERENCE,
            "formula_count": len(list(folder.glob("*.lua"))),
            **economy(),
            **salvage(native, installed, conn),
            "canonical_xml_buy_offers": offers(resource_root, conn),
            **catalog_detail(resource_root, conn),
        }


def main():
    if sys.argv[1:2] == ["--zenith-enhance"]:
        from zenith_enhance_parity import command

        command(sys.argv[2:])
        return
    if sys.argv[1:2] == ["--zenith-impact"]:
        from zenith_impact_parity import command

        command(sys.argv[2:])
        return
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--resource-root", type=Path)
    p.add_argument("--server-repo", type=Path)
    p.add_argument("--db", type=Path)
    a = p.parse_args()
    if bool(a.resource_root) != bool(a.server_repo) or not (a.self_test or a.resource_root):
        p.error("use --self-test or both --resource-root and --server-repo")
    out = {}
    try:
        if a.self_test:
            out.update(selftest())
        if a.resource_root:
            out.update(classic(a.resource_root, a.server_repo, a.db))
        print(json.dumps(out, indent=2))
    except (
        OSError,
        ValueError,
        TypeError,
        ArithmeticError,
        sqlite3.Error,
        ET.ParseError,
        RecursionError,
    ) as ex:
        p.exit(1, "parity refused: " + str(ex) + "\n")


if __name__ == "__main__":
    main()
