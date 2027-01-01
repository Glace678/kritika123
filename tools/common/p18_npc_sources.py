"""【模块职责】分两遍只读取小型明文资源包中的原版 NPC 注册和决策表。
【上下游】DBList 明确选择目录，目录明确选择 NPC 明表，原版行动只核对注册和明文存在性。
【不变量】不遍历用户磁盘、不解包、不运行 AI 脚本；大小写候选不冒认成原路径。
【修改指南】增加表时在固定的 DBList 入口列出并注明原版对象类型。
"""

from collections import Counter, defaultdict
import hashlib
import re
from pathlib import Path
from xml.etree import ElementTree as ET

from .p18_quest_item_sources import MAX_TABLE, PREFIX, members

ROOT = "/Database/DBList.xml"
TABLES = {
    "NpcListFilePath": "/Database/NpcList.xml",
    "NamedNpcListFilePath": "/Database/NamedNpcList.xml",
    "ActionListFilePath": "/Database/ActionList.xml",
    "SkillListFilePath": "/Database/SkillList.xml",
    "AoeVisualInfoPath": "/Database/AoeVisualInfo.xml",
    "ArmorGaugeInfoPath": "/Database/ArmorGaugeInfo.xml",
    "ToughnessGaugeInfoPath": "/Database/ToughnessGaugeInfo.xml",
}
NPC = re.compile(r"^/Database/NpcList/(?:[^/|.]+/)+[^/|.]+[.]xml$")
NATIVE = {
    "NpcListFilePath": "NpcList",
    "NamedNpcListFilePath": "NamedNpcList",
    "ActionListFilePath": "ActionList",
    "SkillListFilePath": "SkillList",
}
SIGNALS = {
    "AoeVisualInfoPath": "Apple::Sdb::AoeVisualInfo::AoeVisualElement",
    "ArmorGaugeInfoPath": "Apple::Sdb::ArmorGaugeInfo",
    "ToughnessGaugeInfoPath": "Apple::Sdb::ToughnessGaugeInfo",
}


def source_bytes(path, expected):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024**2:
        raise ValueError("expected a small standalone loose-resource archive")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("archive differs from the independently supplied SHA-256")
    return raw


def catalog_input_options(parser):
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path)
    source.add_argument("--database-dir", type=Path, help="原版明文 Common/Database；只读精确登记的表")
    parser.add_argument("--expect-archive-sha256", help="归档模式必须提供独立 SHA-256")


def selected_catalog(args, names, read_archive):
    if args.database_dir is None:
        if not args.expect_archive_sha256:
            raise ValueError("--archive requires --expect-archive-sha256")
        return read_archive(source_bytes(args.archive, args.expect_archive_sha256))
    if args.expect_archive_sha256 is not None:
        raise ValueError("--expect-archive-sha256 goes with --archive, not a directory")
    base = args.database_dir.resolve(strict=True)
    listings = {}
    result = {}
    for name in sorted(names):
        path = base
        for part in name.removeprefix("/Database/").split("/"):
            if path not in listings:
                if path.is_symlink() or not path.resolve(strict=True).is_relative_to(base):
                    raise ValueError("registered catalog directory outside selected tree")
                listings[path] = {entry.name: entry for entry in path.iterdir()}
            if part not in listings[path]:
                raise ValueError("missing exact registered XML: " + name)
            path = listings[path][part]
        result[name] = read_loose_xml(path, base)
    return result


def read_loose_xml(path, base):
    real = path.resolve(strict=True)
    if not real.is_relative_to(base) or path.is_symlink() or not path.is_file():
        raise ValueError("catalog source outside selected tree")
    size = path.stat().st_size
    if not 0 < size <= MAX_TABLE:
        raise ValueError("invalid size: " + path.name)
    data = path.read_bytes()
    if len(data) != size or b"<!DOCTYPE" in data.upper().replace(b"\0", b""):
        raise ValueError("expected standalone XML: " + path.name)
    return data

def payload(table, row):
    if not row.isfile() or not 0 < row.size <= MAX_TABLE:
        raise ValueError("unexpected registered XML size/type: " + row.name)
    blob = table.extractfile(row).read(row.size + 1)
    if len(blob) != row.size or b"<!DOCTYPE" in blob.upper().replace(b"\x00", b""):
        raise ValueError("expected one standalone XML: " + row.name)
    return blob


def inventory(raw):
    paths = set()
    anchors = {}
    wanted = {ROOT, *TABLES.values()}
    total = 0
    with members(raw) as archive:
        for row in archive:
            total += max(512, row.size + 512)
            if total > 1024**3:
                raise ValueError("loose archive exceeds the expansion bound")
            if not row.isfile() or not row.name.startswith(PREFIX + "/Database/"):
                continue
            path = row.name.removeprefix(PREFIX)
            if path in paths:
                raise ValueError("ambiguous archive member: " + path)
            paths.add(path)
            if path in wanted:
                anchors[path] = payload(archive, row)
    if set(anchors) != wanted:
        raise ValueError("some DBList anchor tables are not directly available")
    return anchors, paths


def native_values(tree, group):
    items = tree.find(group)
    if items is None:
        raise ValueError("missing native list " + group)
    result = []
    for row in items:
        value = row.get("value", "")
        if row.tag != "item" or row.get("type") != "resource" or not value.startswith("/Database/"):
            raise ValueError("unexpected resource list entry")
        result.append(value)
    return result


def index_anchors(db, blobs, names):
    manifests = ET.fromstring(blobs[ROOT]).findall("DatabaseList")
    if len(manifests) != 1:
        raise ValueError("DBList must select exactly one DatabaseList")
    doc = manifests[0]
    expected = set()
    for field, path in TABLES.items():
        selected = doc.findall(field)
        if len(selected) != 1 or selected[0].get("value") != path:
            raise ValueError("DBList does not select expected table: " + field)
        tree = ET.fromstring(blobs[path])
        if field in NATIVE:
            values = native_values(tree, NATIVE[field])
            insert_refs(db, field, values, names)
            if field in ("NpcListFilePath", "NamedNpcListFilePath"):
                expected.update(values)
        else:
            insert_signals(db, field, tree)
    if not all(NPC.fullmatch(name) for name in expected):
        raise ValueError("NPC list selected a non-direct NPC XML")
    return expected


def insert_refs(db, field, values, names):
    from pathlib import PurePosixPath

    for ordinal, value in enumerate(values):
        path, _, alias = value.partition("|")
        stem = PurePosixPath(path).stem
        db.execute(
            "INSERT INTO registry VALUES(?,?,?,?,?,?)",
            (field, ordinal, path, alias, stem, int(path in names)),
        )


def insert_signals(db, field, tree):
    for ordinal, node in enumerate(tree.iter("item")):
        if node.get("type") == SIGNALS[field]:
            key = node.find("Id")
            if key is None or key.get("type") != "wstring" or not key.get("value"):
                raise ValueError("missing stock signal identity")
            db.execute("INSERT INTO signal VALUES(?,?,?)", (field, ordinal, key.get("value")))


def register_sources(db, expected, names):
    folded = defaultdict(list)
    for item in names:
        folded[item.casefold()].append(item)
    counts = Counter()
    for path in sorted(expected):
        mode, actual = matching(path, names, folded)
        counts[mode] += 1
        db.execute("INSERT INTO source(path,actual,match) VALUES(?,?,?)", (path, actual, mode))
    return dict(counts)


def matching(path, names, folded):
    if path in names:
        return "exact", path
    near = folded[path.casefold()]
    if len(near) == 1:
        return "case_only", near[0]
    if near:
        return "ambiguous_case", None
    return "not_present", None


def materialize(db, raw, exact):
    from .p18_npc_rows import insert_table

    with members(raw) as archive:
        for entry in archive:
            path = entry.name.removeprefix(PREFIX)
            if path in exact and entry.name.startswith(PREFIX + "/Database/NpcList/"):
                insert_table(db, path, payload(archive, entry))
