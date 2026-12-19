"""【模块职责】定位国服缺失静态目录与三件任务奖励的真实 XML 定义，输出元数据。
【上游入口与下游输出】find_zenith_cn_settlement.py 的显式选项，使用同一直接文件检查。
【线程模型与不变量】只读固定清单及其受限松散 XML；无网络、解包、枚举存档或写入。
【安全修改指南】本地声明不等于原版真实性；缺文件时不能断言条目不在其他资料中。
"""
import hashlib
import re
from xml.etree import ElementTree


DB_LIST = "DBList.xml"
ITEM_LIST = "ItemList.xml"
CATEGORY = "Item/CategoryDropInfo_CN.xml"
IDS = ("CN_Box_72x_Spec_EStone_Box_01_Bind", "CN_BundleBox_Reid_Reas_03_Bind", "Rg09_EnhnaceStone10_Bind")
REFERENCE_DB = "f945c5e7502c987f01f3d60ecde2911667728c14ba41bee1e7014e4b03aaeb3e"
REFERENCE_ITEMS = "3dd0d06dbc592851f21116959601503fb37da21590fdd6524f317763680e7184"
ITEM_INCLUDE = re.compile(r"/Database/((?:Item|Quest)/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.xml)")
MANIFEST_LIMIT = 2 << 20
# 完整国服 ItemList 的 76 个启用成员约 507 MiB；逐文件流式解析。
TOTAL_LIMIT = 768 << 20
READ_BLOCK = 1 << 16
INCLUDE_LIMIT = 256
MAX_DEPTH = 64


def expect(condition, issue):
    if not condition:
        raise ValueError(issue)


def metadata(path, size, digest):
    return dict(name=path, size=size, sha256=digest)


def read_manifest(root, name, regular):
    path, size = regular(root, name)
    expect(size <= MANIFEST_LIMIT, "manifest_size_limit")
    with path.open("rb") as source:
        raw = source.read(MANIFEST_LIMIT + 1)
    expect(len(raw) == size, "size_changed_while_reading")
    expect(b"<!DOCTYPE" not in raw.replace(b"\0", b""), "dtd_not_supported")
    document = ElementTree.fromstring(raw)
    expect(document.tag == "allm", "unexpected_xml_root")
    return document, metadata(name, size, hashlib.sha256(raw).hexdigest())


def resource_field(root, key):
    entries = root.findall("./DatabaseList/" + key)
    expect(len(entries) == 1 and entries[0].get("type") == "resource", "invalid_database_manifest_field")
    return entries[0].get("value")


def manifest_files(items):
    list_nodes = items.findall("./ItemList")
    expect(len(list_nodes) == 1 and list_nodes[0].get("type") == "array", "invalid_item_list")
    entries = list(list_nodes[0])
    expect(0 < len(entries) <= INCLUDE_LIMIT, "item_list_count_limit")
    result = []
    for entry in entries:
        match = ITEM_INCLUDE.fullmatch(entry.get("value", ""))
        expect(entry.tag == "item" and entry.get("type") == "resource" and not len(entry) and match,
               "unsupported_item_include")
        result.append(match[1])
    expect(len(result) == len({name.casefold() for name in result}), "duplicate_item_include")
    return result


class LimitedXml:
    """Hash exactly the bytes the parser reads, while rejecting DTDs across chunk boundaries."""

    def __init__(self, stream, size):
        self.stream = stream
        self.remaining = size
        self.checksum = hashlib.sha256()
        self.tail = b""

    def read(self, want):
        if not self.remaining:
            expect(not self.stream.read(1), "size_changed_while_reading")
            return b""
        block = self.stream.read(min(want, self.remaining, READ_BLOCK))
        expect(block, "size_changed_while_reading")
        content = self.tail + block.replace(b"\0", b"")
        expect(b"<!DOCTYPE" not in content, "dtd_not_supported")
        self.tail = content[-16:]
        self.remaining -= len(block)
        self.checksum.update(block)
        return block


def direct_item_row(stack):
    return (len(stack) == 3 and stack[0].tag == "allm" and stack[1].tag == "Items"
            and stack[2].tag == "item" and stack[2].get("type") == "Apple::ItemInfo")


def collect_events(pull):
    rows = {item: 0 for item in IDS}
    stack = []
    candidates = None
    direct_id_has_child = False
    for signal, node in ElementTree.iterparse(pull, events=("start", "end")):
        if signal == "start":
            stack.append(node)
            expect(len(stack) <= MAX_DEPTH, "xml_depth_limit")
            if len(stack) == 1:
                expect(node.tag == "allm", "unexpected_xml_root")
            if direct_item_row(stack):
                candidates = []
            if len(stack) == 4 and node.tag == "Id":
                direct_id_has_child = False
            if len(stack) == 5 and stack[-2].tag == "Id":
                direct_id_has_child = True
            continue
        if len(stack) == 4 and candidates is not None and node.tag == "Id":
            value = None
            if node.get("type") == "wstring" and not direct_id_has_child:
                value = node.get("value")
            if direct_id_has_child and node.get("value") in IDS:
                raise ValueError("unexpected_item_id_shape")
            candidates.append(value)
        if len(stack) == 3 and candidates is not None:
            selected = set(candidates).intersection(IDS)
            expect(not selected or len(candidates) == 1, "ambiguous_item_definition")
            for item in selected:
                rows[item] += 1
            candidates = None
        stack.pop()
        if stack:
            stack[-1].remove(node)
    return rows


def scan_file(root, name, path, size, regular):
    modified = path.stat().st_mtime_ns
    with path.open("rb") as source:
        pull = LimitedXml(source, size)
        rows = collect_events(pull)
        expect(pull.remaining == 0, "partial_xml_read")
    check, after = regular(root, name)
    expect(check == path and after == size and check.stat().st_mtime_ns == modified, "file_changed_while_reading")
    return metadata(name, size, pull.checksum.hexdigest()), rows


def inventory(root, names, regular):
    found = {item: [] for item in IDS}
    unscanned = []
    scanned, used, charged = 0, 0, 0
    for name in names:
        try:
            path, size = regular(root, name)
            expect(size <= TOTAL_LIMIT - charged, "item_total_bytes_limit")
            charged += size
            detail, counts = scan_file(root, name, path, size, regular)
        except FileNotFoundError:
            unscanned.append(dict(name=name, status="missing"))
            continue
        except (OSError, ValueError, ElementTree.ParseError) as error:
            status = "unreadable_or_invalid_xml"
            if type(error) is ValueError:
                status = str(error)
            unscanned.append(dict(name=name, status=status))
            continue
        scanned += 1
        used += detail["size"]
        for item, count in counts.items():
            if count:
                found[item].append(dict(detail, rows=count))
    return dict(enabled=len(names), scanned=scanned, bytes_scanned=used, unscanned=unscanned,
                bytes_budgeted=charged, item_ids=describe(found, complete=not unscanned))


def describe(found, complete):
    result = {}
    for key, files in found.items():
        rows = sum(item["rows"] for item in files)
        if rows == 1:
            status = "declared_unverified"
        elif rows > 1:
            status = "duplicate_declarations"
        elif complete:
            status = "not_declared_in_enabled_loose_xml"
        else:
            status = "not_found_in_scanned_files"
        result[key] = dict(status=status, rows=rows, files=files)
    return result


def survey_original(root, regular, file_report):
    report = dict(scope="loose owner-selected XML metadata only", authenticity_verified=False,
                  startup_verified=False, category=file_report(root, CATEGORY), item_ids={})
    try:
        db, report["database_manifest"] = read_manifest(root, DB_LIST, regular)
        report["database_manifest"]["reference_match"] = report["database_manifest"]["sha256"] == REFERENCE_DB
        category_source = resource_field(db, "CategoryDropInfoPath")
        report["category"]["manifest_enabled"] = category_source == "/Database/" + CATEGORY
        expect(resource_field(db, "ItemInfoPath") == "/Database/" + ITEM_LIST, "unsupported_item_manifest")
        items, report["item_manifest"] = read_manifest(root, ITEM_LIST, regular)
        report["item_manifest"]["reference_match"] = report["item_manifest"]["sha256"] == REFERENCE_ITEMS
        report.update(inventory(root, manifest_files(items), regular))
    except (OSError, ValueError, ElementTree.ParseError) as error:
        report["status"] = "unreadable_or_invalid_manifest"
        if type(error) is ValueError:
            report["status"] = str(error)
        report["item_ids"] = {item: dict(status="not_assessed") for item in IDS}
    return report
