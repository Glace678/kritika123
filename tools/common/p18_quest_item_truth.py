"""【职责】对照原始 DBList/ItemList、任务明文和 SQLite，核实任务物品与前置条件。
【上下游】codex-items 目录模式与历史脚本共用此实现；只公布独立可读的证据和真正缺项。
【不变量】精确注册、仅大小写匹配、未注册 XML、静态 SQL 分开记账；不能替游戏发物品。
【修改指南】目录只读，拒覆盖已有报告；调整查询时用原始任务索引与完整物品目录复验。
"""
from collections import Counter, defaultdict
from contextlib import closing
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


class ItemIds:
    """Watch only the direct Items/item/Id path; no XML tree needs to outlive an event."""

    def __init__(self, wanted):
        self.wanted = wanted
        self.found = set()
        self.total = 0
        self.depth = 0
        self.in_items = False
        self.need_id = False

    def start(self, tag, attrs):
        self.depth += 1
        if self.depth == 2:
            self.in_items = tag == "Items"
        elif self.depth == 3:
            self.need_id = self.in_items and tag == "item" and attrs.get("type") in TYPES
            if self.need_id:
                self.total += 1
        elif self.depth == 4 and self.need_id and tag == "Id":
            self.need_id = False  # The original .find("Id") selects only the first direct Id.
            key = attrs.get("value")
            if attrs.get("type") == "wstring" and key in self.wanted:
                self.found.add(key)

    def end(self, tag):
        self.depth -= 1

    def close(self):
        return self.total, self.found


def ids_in_file(path, wanted):
    parser = ET.XMLParser(target=ItemIds(wanted))
    with path.open("rb") as source:
        while chunk := source.read(256 * 1024):
            parser.feed(chunk)
    return parser.close()


def inspect_xml(root, wanted):
    declared = registered(root)
    # Visit the Item tree and the exact declared parent directories, not 4,653 unrelated XMLs.
    base = root.resolve(strict=True)
    paths = set()
    item = root / "Item"
    if item.is_dir() and not item.is_symlink():
        paths.update(item.rglob("*.xml"))
    for parent in {Path(name).parent for name in declared}:
        folder = root / parent
        if folder.is_dir() and not folder.is_symlink() and folder.resolve(strict=True).is_relative_to(base):
            paths.update(folder.glob("*.xml"))
    files = {
        p.relative_to(root).as_posix(): p for p in paths
        if p.is_file() and not p.is_symlink() and p.resolve(strict=True).is_relative_to(base)
    }
    by_fold = defaultdict(list)
    for key in files:
        by_fold[key.casefold()].append(key)
    categories = {key: "nonregistered_Item" for key in files if key.startswith("Item/")}
    missing = []
    for name in sorted(declared):
        if name in files:
            categories[name] = "registered_exact"
            continue
        near = by_fold[name.casefold()]
        if len(near) != 1:
            missing.append(name)
        elif categories.get(near[0]) != "registered_exact":
            categories[near[0]] = "registered_case_only"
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
        # Bound each request below SQLite's historical variable limit. BINARY is the exact XML spelling.
        values = set()
        keys = sorted(wanted)
        for start in range(0, len(keys), 400):
            batch = keys[start:start + 400]
            placeholders = ",".join("?" for _ in batch)
            query = "SELECT Id FROM ItemInfo WHERE Id COLLATE BINARY IN (" + placeholders + ")"
            values.update(key for key, in db.execute(query, batch))
        columns = {row[1] for row in db.execute("PRAGMA table_info(Quest)")}
        if "Id" not in columns:
            raise ValueError("Quest.Id missing in selected static schema")
        external = {
            p: db.execute("SELECT count(*) FROM Quest WHERE Id=?", (p,)).fetchone()[0] for p in parents
        }
    return values, external


def audit(root, static, graph, dest):
    if dest.exists() or dest.is_symlink() or dest.resolve().is_relative_to(root.resolve(strict=True)):
        raise ValueError("choose a new report outside the read-only database directory")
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
    from .p18_quest_item_audit import publish

    publish(dest, report, newline=False)
    return {key: value for key, value in report.items() if key not in ("xml", "items")}
