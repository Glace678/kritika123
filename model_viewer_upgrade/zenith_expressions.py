"""【模块职责】解析显式选择的原版表并验证摄影预设的剪辑绑定。
【上游入口与下游输出】本机工坊启用时读取有界快照；返回本地标识和已批准剪辑摘要。
【线程模型与不变量】启动只读，表无时轴映射；没有授权的剪辑不会根据名字推断。
【安全修改指南】拒绝DTD、重复及不明字段。保留缺失绑定和自有动画的区别。
"""
from hashlib import sha256
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET

TABLE = "Apple::Sdb::ActionExpressionInfo"
TYPES = {"Name": "locale", "Index": "int", "ActionId": "wstring"}
LABEL = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
LIMIT = 32 * 1024


def check(value, message):
    if not value:
        raise ValueError(message)


def local_bytes(path):
    actual = Path(path)
    check(not actual.is_symlink() and actual.is_file(), "Select one ordinary local input")
    with actual.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    check(0 < len(raw) <= LIMIT, "Input must be under 32 KiB")
    return raw


def entry(item):
    check(item.tag == "item" and item.attrib == {"type": TABLE + "::Action"}, "Wrong action row type")
    check(len(item) == 3 and {node.tag for node in item} == set(TYPES), "Wrong action fields")
    values = {}
    for node in item:
        check(not len(node) and not (node.text or "").strip(), "Unexpected field content")
        check(set(node.attrib) == {"type", "value"} and node.attrib["type"] == TYPES[node.tag], "Wrong field type")
        values[node.tag] = node.attrib["value"]
    check(bool(re.fullmatch(r"[1-9][0-9]{0,2}", values["Index"])), "Invalid action index")
    check(all(LABEL.fullmatch(values[key]) for key in ("Name", "ActionId")), "Invalid action name")
    return {"index": int(values["Index"]), "label": values["Name"], "id": values["ActionId"]}


def read_catalog(raw):
    check(0 < len(raw) <= LIMIT, "Invalid table length")
    codec = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    text = raw.decode(codec)
    check(not re.search(r"<!\s*(DOCTYPE|ENTITY)\b", text, re.IGNORECASE), "Unsupported XML declarations")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as error:
        raise ValueError("Malformed local action XML") from error
    check(root.tag == "allm" and root.attrib == {"version": "(0,0)"} and len(root) == 1, "Wrong XML header")
    table = root[0]
    check(table.tag == "ActionExpressionInfo" and table.attrib == {"type": TABLE}
          and len(table) == 1, "Wrong action table")
    rows = table[0]
    check(rows.tag == "Actions" and rows.attrib == {"type": "array"}, "Wrong action array")
    check(0 < len(rows) <= 128, "Wrong number of action rows")
    entries = sorted(map(entry, rows), key=lambda item: item["index"])
    for key in ("index", "id", "label"):
        check(len({item[key] for item in entries}) == len(entries), "Duplicate action entry")
    return {"source_sha256": sha256(raw).hexdigest(), "entries": entries}


def configure(table, manifest):
    if table is None:
        check(manifest is None, "Clip bindings require the local action table")
        return None
    catalog = read_catalog(local_bytes(table))
    if manifest is None:
        return catalog, {}
    rules = json.loads(local_bytes(manifest))
    check(rules["source_sha256"] == catalog["source_sha256"], "Bindings refer to another XML table")
    ids = {item["id"] for item in catalog["entries"]}
    bindings = {}
    check(type(rules["bindings"]) is list and len(rules["bindings"]) <= len(ids), "Too many clip bindings")
    for row in rules["bindings"]:
        name, digest = row["action_id"], row["clip_sha256"]
        check(name in ids and bool(re.fullmatch("[a-f0-9]{64}", digest)), "Invalid action or clip digest")
        check(digest not in bindings and name not in bindings.values(), "Ambiguous clip binding")
        bindings[digest] = name
    return catalog, bindings


def identify(config, motion):
    if config is None:
        return None
    sources = motion.report.get("sourceSha256", {})
    keys = set(sources) & {"anim", "clip"}
    if len(keys) != 1:
        return None
    return config[1].get(sources[next(iter(keys))])
