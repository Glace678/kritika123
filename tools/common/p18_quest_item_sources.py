"""【模块职责】核对 DBList/ItemList 中真实注册的明文道具表，不推断缺少的表。
【上游入口与下游输出】传小型资源包的独立 SHA 和待核实 ID；按精确名、唯一大小写候选分开统计。
【线程模型与不变量】每次只解析一份直接注册的 XML；没有任意文件解包、二进制读取或网络访问。
【安全修改指南】注册、存在、成功解析、出现 ID 分开报告；仅凭字典显示名不能证明可掉落。
"""

from collections import Counter, defaultdict
from contextlib import contextmanager
import hashlib
import io
from pathlib import Path
import re
import tarfile
from xml.etree import ElementTree as ET


PREFIX = "Resource/Common"
DBLIST = PREFIX + "/Database/DBList.xml"
ITEMLIST = PREFIX + "/Database/ItemList.xml"
VALID = re.compile(r"^/Database/(?:[a-zA-Z0-9_-]+/)+[a-zA-Z0-9_-]+[.]xml$")
TYPES = {"Apple::ItemInfo", "Apple::Sdb::ItemInfo"}
MAX_TABLE = 16 * 1024**2


@contextmanager
def members(raw):
    import zstandard

    with zstandard.ZstdDecompressor().stream_reader(io.BytesIO(raw)) as reader:
        with tarfile.open(fileobj=reader, mode="r|") as archive:
            yield archive


def xml(archive, entry):
    if not entry.isfile() or not 0 < entry.size <= MAX_TABLE:
        raise ValueError("unexpected loose XML size/type: " + entry.name)
    data = archive.extractfile(entry).read(entry.size + 1)
    if len(data) != entry.size or b"<!DOCTYPE" in data.upper().replace(b"\x00", b""):
        raise ValueError("not a complete standalone XML: " + entry.name)
    return ET.fromstring(data)


def list_registered(raw):
    tables = {}
    names = set()
    total = 0
    with members(raw) as archive:
        for entry in archive:
            total += max(512, entry.size + 512)
            if total > 1024**3:
                raise ValueError("not the small loose runtime archive")
            if not entry.isfile() or not entry.name.startswith(PREFIX + "/Database/"):
                continue
            if entry.name in names:
                raise ValueError("ambiguous duplicate member: " + entry.name)
            names.add(entry.name)
            if entry.name in (DBLIST, ITEMLIST):
                tables[entry.name] = xml(archive, entry)
    reg = tables[DBLIST].find("DatabaseList/ItemInfoPath")
    if reg is None or reg.get("value") != "/Database/ItemList.xml":
        raise ValueError("native ItemInfoPath does not select ItemList.xml")
    rows = tables[ITEMLIST].find("ItemList")
    if rows is None:
        raise ValueError("no original ItemList group")
    paths = []
    for row in rows:
        name = row.get("value", "")
        if row.tag != "item" or row.get("type") != "resource" or not VALID.fullmatch(name):
            raise ValueError("not a direct registered item XML")
        paths.append(PREFIX + name)
    return paths, names


def resolve(paths, names):
    folded = defaultdict(list)
    for name in names:
        folded[name.casefold()].append(name)
    selected = {}
    absent = []
    ambiguous = []
    for declared in paths:
        if declared in names:
            selected[declared] = ("exact", declared)
            continue
        candidates = folded[declared.casefold()]
        if len(candidates) == 1:
            selected[candidates[0]] = ("case_only", declared)
        elif candidates:
            ambiguous.append(declared)
        else:
            absent.append(declared)
    return selected, absent, ambiguous


def matches(tree, requested, types, other):
    found = set()
    native_items = tree.find("Items")
    if native_items is None:
        return found, False
    for row in native_items:
        kind = row.get("type", "")
        types[kind] += 1
        ident = row.find("Id")
        if ident is None or ident.get("value") not in requested:
            continue
        key = ident.get("value")
        if row.tag == "item" and ident.get("type") == "wstring" and kind in TYPES:
            found.add(key)
        else:
            other.add(key)
    return found, True


def registered(source: Path, expected, requested):
    if source.is_symlink() or not source.is_file() or source.stat().st_size > 64 * 1024**2:
        raise ValueError("a small direct loose runtime-resource archive is required")
    raw = source.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("incorrect independently supplied archive SHA-256")
    paths, names = list_registered(raw)
    selected, absent, ambiguous = resolve(paths, names)
    ids = {"exact": set(), "case_only": set()}
    types = Counter()
    other = set()
    no_group = []
    populated = {}
    with members(raw) as archive:
        for entry in archive:
            if entry.name not in selected:
                continue
            mode, declared = selected[entry.name]
            found, supported = matches(xml(archive, entry), requested, types, other)
            ids[mode].update(found)
            if not supported:
                no_group.append(declared)
            populated[declared.removeprefix(PREFIX)] = {"name_match": mode, "required_ids_found": len(found)}
    report = {
        "registered_entries": len(paths),
        "unique_registered": len(set(paths)),
        "name_matches": dict(Counter(mode for mode, _ in selected.values())),
        "not_in_loose_archive": [n.removeprefix(PREFIX) for n in absent],
        "ambiguous_case": [n.removeprefix(PREFIX) for n in ambiguous],
        "matched_without_items_group": [n.removeprefix(PREFIX) for n in no_group],
        "observed_row_types": dict(sorted(types.items())),
        "needed_ids_with_unrecognized_type": len(other),
        "per_registered_source": populated,
    }
    return ids, report
