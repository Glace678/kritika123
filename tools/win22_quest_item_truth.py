"""【职责】从本机全量明文 XML 和无玩家静态库核查任务图、物品引用与前置。
【输入输出】实际只读 Database、静态 SQLite 和生产导出的图 → 可审计的分级逐项清单。
【不变量】不修写原表，不把翻译、路径登记或大小写候选当确切物品，不把未知判作不存在。
【复核】用独立任务 XML 解析与 JVM 逐行比对；明确区分 ItemList 登记、Item 目录和静态库。
"""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from xml.etree import ElementTree as ET
from p18_quest_xml_proof import check_rows

TYPES = {"Apple::ItemInfo", "Apple::Sdb::ItemInfo"}


def opened(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def registered(root):
    ref = ET.parse(root / "DBList.xml").find("DatabaseList/ItemInfoPath")
    if ref is None or ref.get("value") != "/Database/ItemList.xml":
        raise ValueError("wrong ItemList selection")
    group = ET.parse(root / "ItemList.xml").find("ItemList")
    if group is None:
        raise ValueError("missing ItemList group")
    result = set()
    for row in group:
        name = row.get("value", "")
        if not name.startswith("/Database/") or ".." in name.split("/"):
            raise ValueError("nonlocal source in stock registry")
        result.add(name.removeprefix("/Database/"))
    return result


def ids_in_file(path, wanted):
    stack = []
    found = set()
    total = 0
    for event, node in ET.iterparse(path, events=("start", "end")):
        if event == "start":
            stack.append(node.tag)
            continue
        if len(stack) == 3 and stack[-2:] == ["Items", "item"]:
            if node.get("type") in TYPES:
                total += 1
                ident = node.find("Id")
                if ident is not None and ident.get("type") == "wstring":
                    key = ident.get("value")
                    if key in wanted:
                        found.add(key)
            node.clear()
        elif len(stack) == 3:
            node.clear()
        stack.pop()
    return total, found


def inspect_xml(root, wanted):
    declared = registered(root)
    files = {
        p.relative_to(root).as_posix(): p for p in root.rglob("*.xml") if p.is_file() and not p.is_symlink()
    }
    by_fold = defaultdict(list)
    for key in files:
        by_fold[key.casefold()].append(key)
    categories = {key: "nonregistered_Item" for key in files if key.startswith("Item/")}
    missing = []
    for name in sorted(declared):
        if name in files:
            categories[name] = "registered_exact"
        elif len(by_fold[name.casefold()]) == 1:
            categories[by_fold[name.casefold()][0]] = "registered_case_only"
        else:
            missing.append(name)
    result = defaultdict(set)
    evidence = []
    for name, kind in sorted(categories.items()):
        try:
            count, found = ids_in_file(files[name], wanted)
        except (ET.ParseError, UnicodeError) as error:
            evidence.append(dict(file=name, kind=kind, parse_error=str(error)))
            continue
        for ident in found:
            result[ident].add(kind)
        evidence.append(dict(file=name, kind=kind, definition_rows=count, matched_ids=len(found)))
    return result, dict(registrations=len(declared), missing_registrations=missing, files=evidence)


def inspect_static(path, wanted, parents):
    with opened(path) as db:
        values = {row[0] for row in db.execute("SELECT DISTINCT Id FROM ItemInfo WHERE Id IS NOT NULL")}
        columns = {row[1] for row in db.execute("PRAGMA table_info(Quest)")}
        if "Id" not in columns:
            raise ValueError("Quest.Id missing in selected static schema")
        external = {
            p: db.execute("SELECT count(*) FROM Quest WHERE Id=?", (p,)).fetchone()[0] for p in parents
        }
    return wanted & values, external


def audit(root, static, graph, dest):
    with opened(graph) as db:
        parity = check_rows(db, root)
        needs = Counter({k: n for k, n in db.execute("SELECT item,COUNT(*) FROM item_need GROUP BY item")})
        edges = db.execute(
            "SELECT child,relation,parent FROM requirement WHERE parent NOT IN (SELECT id FROM quest) ORDER BY child,relation,parent"
        ).fetchall()
        reach = dict(db.execute("SELECT id,reachable FROM quest"))
    wanted = set(needs)
    xml, inventory = inspect_xml(root, wanted)
    sql, parents = inspect_static(static, wanted, {v[2] for v in edges})
    rows = []
    for key in sorted(wanted):
        sources = sorted(xml[key])
        rows.append(dict(id=key, reference_rows=needs[key], xml=sources, static_exact=key in sql))
    missing = [r for r in rows if not r["xml"] and not r["static_exact"]]
    report = dict(
        quest_parity=parity,
        distinct_required_ids=len(rows),
        reference_rows=sum(needs.values()),
        registered_xml_exact=sum("registered_exact" in r["xml"] for r in rows),
        all_scanned_xml=sum(bool(r["xml"]) for r in rows),
        static_sql_exact=len(sql),
        corroborated_registered_and_sql=sum(
            r["static_exact"] and "registered_exact" in r["xml"] for r in rows
        ),
        missing_both=len(missing),
        missing_reference_rows=sum(r["reference_rows"] for r in missing),
        parent_edges=[
            dict(
                child=a,
                kind=k,
                parent=b,
                child_reachable=bool(reach[a]),
                matching_static_quest_rows=parents[b],
            )
            for a, k, b in edges
        ],
        xml=inventory,
        items=rows,
    )
    with dest.open("x", encoding="utf8") as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
    print({k: v for k, v in report.items() if k not in ("xml", "items")})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("database", "static", "graph", "output"):
        p.add_argument(name, type=Path)
    a = p.parse_args()
    audit(a.database, a.static, a.graph, a.output)
