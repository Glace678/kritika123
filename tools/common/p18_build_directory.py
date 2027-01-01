"""【模块职责】从现成的明文 Database 目录流式生成攻略所需的登记数据，和只读静态库核账。
【上下游】build-book 复用 DBList 与单行投影；输入是 XML 目录和 ItemInfo 等原表，输出是新私库。
【线程模型与不变量】不拷贝整表；每份输入按实际消费字节留摘要，职业、来源和多义行分别核对。
【安全修改指南（供人类与轻量 AI 阅读）】不可把被其他登记冠名的技能或空 ID 纳入职业证明。
"""
from collections import Counter
from contextlib import closing
import hashlib
import json
import sqlite3
from xml.etree import ElementTree as ET

from .p18_build_rows import GROUPS, visit_record
from .p18_build_sources import DIRECT, LISTS, ROOT, registration_plan

TABLES = {
    "native_class": ("class", "ClassInfo"), "skill": ("skill", "Skill"),
    "item": ("item", "ItemInfo"), "native_set": ("set", "EquipmentSetInfo"),
    "imprint": ("imprint", "ImprintingInfo"),
}


class SourceBytes:
    def __init__(self, stream):
        self.stream = stream
        self.digest = hashlib.sha256()
        self.count = 0
        self.tail = b""

    def read(self, size=-1):
        data = self.stream.read(size)
        self.count += len(data)
        self.digest.update(data)
        marker = self.tail + data.upper().replace(bytes(1), b"")
        if b"<!DOCTYPE" in marker:
            raise ValueError("expected standalone registered XML")
        self.tail = marker[-8:]
        return data


def take_record(db, kind, name, node, types):
    if kind not in ("souls", "chaos"):
        return visit_record(db, kind, name, node, types)
    db.execute("INSERT INTO support VALUES(?,?,?,?)", (kind, name, node.tag, len(node)))
    return 1


def stream_records(db, source, kind, name, group, types):
    stack = []
    count = 0
    seen = False
    for event, node in ET.iterparse(source, events=("start", "end")):
        if event == "start":
            stack.append(node)
            if len(stack) == 2 and node.tag == group:
                seen = True
            continue
        if len(stack) == 3:
            parent = stack[-2]
            if parent.tag == group:
                count += take_record(db, kind, name, node, types)
            parent.remove(node)
        stack.pop()
    if not seen:
        raise ValueError(f"missing stock group {group} in {name}")
    return count


def record_source(db, path, kind, name, declared, match):
    if kind in ("souls", "chaos"):
        group, types = DIRECT[kind][2], ()
    else:
        group, types = GROUPS[kind]
    with path.open("rb") as raw:
        source = SourceBytes(raw)
        count = stream_records(db, source, kind, name, group, types)
    db.execute("INSERT INTO source VALUES(?,?,?,?,?,?,?)",
               (kind, declared, name, match, source.count, source.digest.hexdigest(), count))


def directory_rows(root, db):
    root = root.resolve(strict=True)
    paths = {"/Database/" + p.relative_to(root).as_posix(): p for p in root.rglob("*")
             if p.is_file() and p.suffix.lower() == ".xml"}
    anchor_names = sorted({ROOT, *(entry[1] for entry in LISTS.values())})
    anchors = {}
    for name in anchor_names:
        file = paths.get(name)
        if file is None or not file.resolve(strict=True).is_relative_to(root):
            raise ValueError("missing registered local anchor: " + name)
        with file.open("rb") as raw:
            anchors[name] = SourceBytes(raw).read()
    plan = registration_plan(anchors, paths, db)
    for name, (kind, declared, match) in sorted(plan.items()):
        path = paths[name]
        if not path.resolve(strict=True).is_relative_to(root):
            raise ValueError("registered XML outside the selected directory: " + name)
        try:
            record_source(db, path, kind, name, declared, match)
        except (OSError, ET.ParseError, ValueError) as cause:
            raise ValueError(f"{name}: {cause}") from cause
    stamp = hashlib.sha256()
    for query in ("SELECT path,sha256 FROM anchor ORDER BY path",
                  "SELECT kind,declared,actual,match,sha256 FROM source ORDER BY kind,declared"):
        for row in db.execute(query):
            stamp.update((json.dumps(row, ensure_ascii=False) + "\n").encode("utf8"))
    return stamp.hexdigest()


def used_ids(db):
    used = {key: set() for key in TABLES}
    for role, raw in db.execute("SELECT role,card FROM preset"):
        used["native_class"].add(role)
        for _, skills, items, marks, sets in json.loads(raw)[3]:
            used["skill"].update(key for key, _ in skills)
            used["item"].update(items)
            used["imprint"].update(marks)
            used["native_set"].update(sets)
    return used


def stock_rows(other, native, registered):
    query = "SELECT Id,src_file FROM " + native + " WHERE Id IS NOT NULL AND Id<>''"
    for key, source in other.execute(query):
        canonical = "/database/" + str(source).replace("\\", "/").casefold()
        path = registered.get(canonical)
        if path is not None:
            yield str(key), path


def verify_preset_rows(table, selected, xml, stock):
    matches = {key: [] for key in selected}
    for pair, copies in xml.items():
        if pair[0] in matches:
            matches[pair[0]].append((copies, stock[pair]))
    totals = Counter()
    for (key, _), copies in stock.items():
        if key in matches:
            totals[key] += copies
    bad = [key for key, rows in matches.items() if rows != [(1, 1)] or totals[key] != 1]
    if bad:
        raise ValueError(f"{table}: {len(bad)} preset IDs lack a unique matching static row")


def compare_table(db, other, table, kind, native, selected):
    source_query = "SELECT actual FROM source WHERE kind=? AND actual IS NOT NULL"
    paths = {name: name.casefold() for (name,) in db.execute(source_query, (kind,))}
    registered = {lower: lower for lower in paths.values()}
    missing = Counter()
    for key, path in db.execute("SELECT id,src FROM " + table):
        canonical = paths.get(path)
        if canonical is None:
            canonical = path.casefold()
        missing[str(key), canonical] += 1
    xml_rows = sum(missing.values())
    preset_xml = {pair: count for pair, count in missing.items() if pair[0] in selected}
    preset_stock = Counter()
    static_rows = extra = 0
    for pair in stock_rows(other, native, registered):
        static_rows += 1
        if pair[0] in selected:
            preset_stock[pair] += 1
        copies = missing.get(pair, 0)
        if copies == 0:
            extra += 1
        elif copies == 1:
            del missing[pair]
        else:
            missing[pair] = copies - 1
    verify_preset_rows(table, selected, preset_xml, preset_stock)
    return {"registered_xml_rows": xml_rows, "registered_static_rows": static_rows,
            "xml_only_rows": sum(missing.values()), "static_only_rows": extra,
            "verified_distinct_preset_ids": len(selected)}


def static_check(db, static):
    reference = static.resolve(strict=True).as_uri() + "?mode=ro"
    used = used_ids(db)
    with closing(sqlite3.connect(reference, uri=True)) as other:
        other.execute("PRAGMA query_only=ON")
        other.execute("BEGIN")
        return {table: compare_table(db, other, table, kind, native, used[table])
                for table, (kind, native) in TABLES.items()}
