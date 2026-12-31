# 【模块职责】逐项比较静态效果库、完整 XML 与 SQLite 投影，区分重复、缺失、缺省和文本损坏。
# 【上游入口与下游输出】由 zenith_effect_observations 驱动。只输出计数与摘要，不导出素材、角色或原始记录。
# 【线程模型与不变量】单进程读取哈希已核对的数据集；效果等级与属性引用分开核算，不用矩阵行数代替已接线数量。
# 【安全修改指南（供人类与轻量 AI 阅读）】不纠正源文件拼写；键冲突和版本漂移均须保留，不得据此自动授予增益。
"""Inspect sealed native effects, XML declarations and the deployed flat projection."""
import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
from zenith_effect_archive import closed_table, require, table


XML_LIMIT = 16 * 1024 * 1024
XML_SHA256 = "aa0719d2ba606f5a6137cb60ad639940515fce7011bcb1536a7845f10fa970a3"


def source_paths(base):
    files = [base / "StatusDeltaInfo.xml", *(base / "Buff").rglob("*.xml")]
    return sorted(files, key=lambda path: path.relative_to(base).as_posix())


def source_xml(path):
    require(path.resolve() == path, "effect XML path")
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        require(0 < size <= XML_LIMIT, "effect XML size")
        data = stream.read(size + 1)
    require(len(data) == size, "effect XML length changed")
    return ET.fromstring(data), hashlib.sha256(data).digest()


def field(node, key, default=None):
    matches = node.findall(key)
    require(len(matches) <= 1, "duplicate XML key")
    if not matches:
        return default
    return matches[0].attrib["value"]


def number(value):
    result = float(value)
    require(math.isfinite(result), "finite status")
    return result


def single(value):
    return struct.unpack("<f", struct.pack("<f", number(value)))[0]


def mapping(node, tag, converter):
    result = {}
    for pair in node.findall(tag + "/item"):
        key = field(pair, "key")
        require(key is not None and key not in result, "duplicate parameter")
        raw = field(pair, "value")
        require(raw is not None, "missing map value")
        result[key] = converter(raw)
    return result


def decode_delta(node):
    return (
        field(node, "StatusDeltaType"), field(node, "ApplyStatusDeltaType", "UNKNOWN"),
        mapping(node, "StringParams", str), mapping(node, "NumberParams", number),
    )


def matches_level(node, known):
    levels = {}
    for entry in node.findall("Levels/item"):
        rank = int(field(entry, "Level"))
        require(rank not in levels, "duplicate level")
        chance = single(field(entry, "SuccessRate", "1"))
        duration = single(field(entry, "Duration", "-1"))
        levels[rank] = chance, duration, mapping(entry, "Params", str), field(entry, "OverrideActionId", "")
    return levels == known


def different(get, profile):
    mismatches = []
    seen = 0
    for name, value in profile.items():
        source = get(name)
        if source is None:
            continue
        seen += 1
        if name == "MaxDuplicationCount":
            source = int(source)
        elif isinstance(value, int):
            require(source in ("0", "1", "false", "true"), "unknown flag")
            source = int(source in ("1", "true"))
        if source != value:
            mismatches.append(name)
    require(seen > 0, "empty comparison")
    return mismatches


def compare_buff(node, reference):
    differences = different(lambda key: field(node, key), reference[0])
    if not matches_level(node, reference[1]):
        differences.append("Levels")
    return differences


def compare_delta(node, reference):
    current = decode_delta(node)
    labels = ["type", "scope", "tags", "values"]
    return [label for label, a, b in zip(labels, current, reference, strict=True) if a != b]


def summarize(items, archive, compare):
    frequencies = Counter(key for key, _ in items)
    categories = Counter()
    columns = Counter()
    for name, raw in items:
        if frequencies[name] > 1:
            categories["ambiguous_name"] += 1
        elif name not in archive:
            categories["missing_native"] += 1
        else:
            record(categories, columns, compare, raw, archive[name])
    require(sum(categories.values()) == len(items), "incomplete projection")
    return dict(rows=len(items), unique=len(frequencies), unpaired_native=len(archive.keys() - frequencies.keys()),
                categories=dict(categories), mismatches=dict(columns))


def record(categories, columns, compare, row, reference):
    try:
        diff = compare(row, reference)
    except (ValueError, TypeError, KeyError, OverflowError):
        categories["invalid_source"] += 1
        return
    if diff:
        columns.update(diff)
        categories["different"] += 1
    else:
        categories["equal_compared"] += 1


def inspect_xml(base, buffs, deltas):
    files = source_paths(base)
    require(len(files) == 54, "incomplete XML corpus")
    state = hashlib.sha256()
    nodes = []
    changes = []
    for path in files:
        tree, consumed = source_xml(path)
        state.update(path.relative_to(base).as_posix().encode() + b"\0" + consumed)
        nodes.extend((field(node, "Id"), node) for node in tree.findall("Buffs/item"))
        changes.extend((field(node, "Id"), node) for node in tree.findall("StatusDeltaInfo/item"))
    signature = state.hexdigest()
    require(signature == XML_SHA256, "XML changed")
    require(len(nodes) == 4542 and len(changes) == 1567, "declaration counts")
    return {"buff_selected_fields_and_levels": summarize(nodes, buffs, compare_buff),
            "delta_maps": summarize(changes, deltas, compare_delta)}, signature


def compare_summary(row, reference):
    return different(row.get, reference[0])


def compare_flat_delta(row, reference):
    kind, scope, tags, values = reference
    diff = []
    if (row["StatusDeltaType"], row["ApplyStatusDeltaType"] or "UNKNOWN") != (kind, scope):
        diff.append("type_or_scope")
    for name, mapping, convert in (("NumberParams", values, number), ("StringParams", tags, str)):
        key = row[name + "_key"]
        value = row[name + "_value"]
        require((key is None) == (value is None), "flat pair")
        if key is not None and (key not in mapping or mapping[key] != convert(value)):
            diff.append(name)
    return diff


def projected(seed, buffs, deltas):
    import sqlite3
    with closed_table(seed) as db:
        db.row_factory = sqlite3.Row
        rows = [(row["Id"], dict(row)) for row in db.execute("SELECT * FROM Buff")]
        changes = [(row["Id"], dict(row)) for row in db.execute("SELECT * FROM StatusDeltaInfo")]
    require(len(rows) == 4074 and len(changes) == 1567, "static projection counts")
    return {"buff_selected_fields": summarize(rows, buffs, compare_summary),
            "delta_selected_fields": summarize(changes, deltas, compare_flat_delta)}


def audit(folder, base, seed):
    buffs, buff_identity, buff_counts = table(folder, "BuffList")
    deltas, delta_identity, delta_counts = table(folder, "StatusDeltaInfo")
    xml_report, signature = inspect_xml(base, buffs, deltas)
    keys = [row[0]["StatusDeltaInfoId"] for row in buffs.values() if row[0]["StatusDeltaInfoId"]]
    unique = set(keys)
    links = dict(referenced=len(keys), distinct=len(unique), resolved=sum(name in deltas for name in keys),
                 missing_distinct=len(unique - deltas.keys()))
    return {
        "identity": {"BuffList": buff_identity, "StatusDeltaInfo": delta_identity},
        "contents": dict(buff_counts + delta_counts),
        "links": links,
        "xml": xml_report,
        "xml_sha256": signature,
        "projection": projected(seed, buffs, deltas),
        "comparison": "Only available fields in the declared comparison. Flat key/value pairs are not full maps.",
        "semantic_coverage": False,
    }


def main():
    app = argparse.ArgumentParser(description=__doc__)
    for key in ("folder", "base", "seed"):
        app.add_argument("--" + key, type=Path, required=True)
    args = app.parse_args()
    print(json.dumps(audit(args.folder, args.base, args.seed), sort_keys=True))


if __name__ == "__main__":
    main()
