"""【模块职责】用独立 XML 遍历逐行核对 JVM 生成的图，注入两项派生缓存错误后验证无损恢复。
【上游入口与下游输出】仅使用机主给的明文 XML、独立生成索引与临时数据，复核结果不含原表正文。
【线程模型与不变量】原 XML、正确索引和受损副本都不被修复流程改写，不接触真实角色。
【安全修改指南】不能删除原表未闭合前置，不应把本地 Items 缺少一项概括为游戏道具不存在。
"""

import argparse
from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
from types import SimpleNamespace
from xml.etree import ElementTree as XML

from common.p18_quest_codex import codex, digest, heal, open_graph


def value(node, name):
    target = node.find(name)
    if target is None:
        return ""
    return target.get("value", "")


def canonical_definitions(root, wanted):
    table = {}
    all_definitions = set()
    item_ids = set()
    by_name = {}
    rows = 0
    for path in sorted((root / "Quest").glob("*.xml")):
        group = XML.parse(path).getroot()[0]
        name = "Quest/" + path.name
        if group.tag == "Items":
            item_ids.update(value(q, "Id") for q in group)
        if group.tag == "Quests":
            all_definitions.update(value(q, "Id") for q in group)
        if name in wanted:
            by_name[name] = list(group)
    for source in sorted(wanted, key=lambda name: not name.endswith("_CN.xml")):
        for node in by_name[source]:
            rows += 1
            table.setdefault(value(node, "Id"), (source, node))
    return table, all_definitions, item_ids, rows


def read_truth(root):
    idx = XML.parse(root / "QuestList.xml").getroot()[0]
    wanted = [n.attrib["value"].removeprefix("/Database/") for n in idx]
    table, all_definitions, item_ids, occurrences = canonical_definitions(root, wanted)
    gates = defaultdict(lambda: {"AND": set(), "OR": set()})
    edges = set()
    items = set()
    for ident, (_, node) in table.items():
        for relation, tag in (("AND", "PrecedingQuests"), ("OR", "PrecedingQuestsTypeOr")):
            names = {n.attrib["value"] for n in node.findall("AcceptCondition/" + tag + "/item")}
            gates[ident][relation] = names
            edges.update((ident, relation, parent) for parent in names)
        for need in node.findall("CompleteCondition/Items/item"):
            key = value(need, "key")
            items.add((ident, key, int(value(need, "value")), int(key in item_ids)))
    reached = set()
    while True:
        expanded = {n for n, g in gates.items() if g["AND"] <= reached and (not g["OR"] or g["OR"] & reached)}
        if expanded == reached:
            break
        reached = expanded
    quests = {
        (n, src, value(q, "Category"), int(value(q, "Level") or 1), int(n in reached))
        for n, (src, q) in table.items()
    }
    absent = sorted({parent for _, _, parent in edges} - set(table))
    return quests, edges, items, absent, set(absent) & all_definitions, occurrences


def check_rows(db, root):
    quests, edges, items, absent, inactive, occurrences = read_truth(root)
    actual = {
        "quest": set(db.execute("SELECT id,source,category,level,reachable FROM quest")),
        "requirement": set(db.execute("SELECT child,relation,parent FROM requirement")),
        "item_need": set(db.execute("SELECT quest,item,qty,seen_in_quest_items FROM item_need")),
    }
    for name, expected in (("quest", quests), ("requirement", edges), ("item_need", items)):
        if actual[name] != expected:
            raise ValueError("JVM projection differs from independent original XML decode: " + name)
    return {
        "full_row_parity": {k: len(v) for k, v in actual.items()},
        "rows_in_listed_quest_tables": occurrences,
        "missing_parent_count": len(absent),
        "missing_found_in_inactive_quest_tables": len(inactive),
    }


def corrupt_copy(canonical, damaged):
    shutil.copyfile(canonical, damaged)
    with closing(sqlite3.connect(damaged)) as db:
        row = db.execute(
            "SELECT child,relation,parent FROM requirement WHERE relation='AND' ORDER BY child,parent LIMIT 1"
        ).fetchone()
        db.execute("DELETE FROM requirement WHERE child=? AND relation=? AND parent=?", row)
        db.execute(
            "UPDATE quest SET reachable=0 WHERE id=(SELECT id FROM quest WHERE reachable=1 ORDER BY id LIMIT 1)"
        )
        db.commit()


def exercise_repair(index, work):
    canonical_before = digest(index)
    bad = work / "damaged.sqlite"
    fresh = work / "new.sqlite"
    corrupt_copy(index, bad)
    bad_before = digest(bad)
    result = heal(SimpleNamespace(canonical=index, damaged=bad, output=fresh, expect_sha256=canonical_before))
    change = result["differences"]
    if change["requirement"] != {"missing_or_changed": 1, "extra_or_changed": 0}:
        raise ValueError("dropped authentic AND edge was not diagnosed")
    if change["quest"] != {"missing_or_changed": 1, "extra_or_changed": 1}:
        raise ValueError("altered structural reachability was not diagnosed")
    if digest(index) != canonical_before or digest(fresh) != canonical_before or digest(bad) != bad_before:
        raise ValueError("unexpected change to input or inexact recovery")
    return {"new_index_exact_sha256": canonical_before, "damaged_untouched": True, "diff": change}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with closing(open_graph(args.index)) as db:
        evidence = check_rows(db, args.database)
    with tempfile.TemporaryDirectory() as temporary:
        evidence["derived_recovery"] = exercise_repair(args.index, Path(temporary))
    evidence["production_projection"] = codex(SimpleNamespace(index=args.index, quest=None))
    evidence["scope"] = "loose XML and generated index; no game runtime, actor records, or binary catalog"
    with args.output.open("x", encoding="utf8") as out:
        out.write(json.dumps(evidence, indent=2) + "\n")
    print(json.dumps(evidence, ensure_ascii=False))


if __name__ == "__main__":
    main()
