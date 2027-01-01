"""【模块职责】读取原版地图时段与替换路径，绝不从不存在的颜色／太阳字段推测灯光。
【上下游】校验登记目录或小包中的 DBList 和精确的 MapRenderTimeInfo，输出有来源的课程场景选择。
【线程模型与不变量】逐成员只读；不解游戏分片、不读实际地图文件、未经验证不决定重叠优先级。
【修改指南】源表无时区，传入游戏本地日历时间；边界语义不猜，照明美术参数另行提供。
"""

from datetime import datetime
import hashlib
from pathlib import Path
from xml.etree import ElementTree as ET

from .p18_npc_sources import catalog_input_options, payload, selected_catalog
from .p18_quest_item_sources import members, PREFIX

INDEX = "/Database/DBList.xml"
TABLE = "/Database/MapRenderTimeInfo.xml"
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
NATIVE = "Apple::Sdb::MapRenderTimeInfo"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def one(node, name, kind=None):
    matches = node.findall(name)
    if len(matches) != 1 or kind is not None and matches[0].get("type") != kind:
        label = "native array" if kind == "array" else "native field"
        raise ValueError("expected one " + label + ": " + name)
    return matches[0]


def field(node, name, kind):
    value = one(node, name, kind).get("value")
    if value is None:
        raise ValueError("missing native value: " + name)
    return value


def minute(obj, name):
    time = one(obj, name)
    hour = int(field(time, "Hour", "int"))
    value = int(field(time, "Minute", "int"))
    if hour == 24 and value == 0 and name == "EndTime":
        return 1440
    if not (0 <= hour <= 23 and 0 <= value < 60):
        raise ValueError("invalid native local time")
    return 60 * hour + value


def native_items(node, field_name):
    group = one(node, field_name, "array")
    if any(child.tag != "item" for child in group):
        raise ValueError("unexpected native array member: " + field_name)
    return group


def condition(stage, sector, c):
    if c.get("type") != NATIVE + "::Condition":
        raise ValueError("unexpected registered condition type")
    repeat = one(c, "RepeatInfo", NATIVE + "::Repeat")
    days = []
    for item in native_items(repeat, "DayOfWeek"):
        day = item.get("value")
        if item.get("type") != "wstring" or day not in DAYS:
            raise ValueError("unknown original weekday")
        days.append(day)
    if not days:
        raise ValueError("missing original weekday")
    name = field(c, "MapPath", "resource")
    if not name.startswith("/Maps/") or not name.endswith(".exportedmap") or ".." in name.split("/"):
        raise ValueError("unrecognized registered map reference")
    first = field(c, "StartDateTime", "wstring")
    last = field(c, "EndDateTime", "wstring")
    if datetime.strptime(first, DATE_FORMAT) > datetime.strptime(last, DATE_FORMAT):
        raise ValueError("reversed original date range")
    return {
        "stage": stage,
        "sector": sector,
        "map_path": name,
        "from": first,
        "to": last,
        "weekdays": days,
        "start_minute": minute(repeat, "StartTime"),
        "end_minute": minute(repeat, "EndTime"),
    }


def sector_rows(stage, node):
    if node.get("type") != NATIVE + "::SectorRenderInfo":
        raise ValueError("wrong sector type")
    sector = field(node, "SectorId", "Apple::IdType")
    return [condition(stage, sector, row) for row in native_items(node, "ConditionInfos")]


def bake(tree):
    result = []
    for item in native_items(tree, "MapRenderTimeInfo"):
        if item.get("type") != NATIVE:
            raise ValueError("unexpected map render table row")
        stage = field(item, "Id", "Apple::IdType")
        for sec in native_items(item, "SectorRenderInfos"):
            result.extend(sector_rows(stage, sec))
    return result


def save_anchor(anchors, name, archive, entry):
    if name in anchors:
        raise ValueError("duplicate native render anchor")
    anchors[name] = payload(archive, entry)


def select_member(anchors, asset_names, t, m):
    name = m.name.removeprefix(PREFIX)
    if name in (INDEX, TABLE):
        save_anchor(anchors, name, t, m)
    elif name.startswith("/Maps/") and name.endswith(".exportedmap"):
        asset_names.add(name)


def originals(raw):
    anchors = {}
    asset_names = set()
    total = 0
    with members(raw) as t:
        for m in t:
            total += max(512, m.size + 512)
            if total > 1024**3:
                raise ValueError("not the small loose archive")
            if not m.isfile() or not m.name.startswith(PREFIX + "/"):
                continue
            select_member(anchors, asset_names, t, m)
    if set(anchors) != {INDEX, TABLE}:
        raise ValueError("registered clock inputs unavailable")
    return anchors, asset_names


def render_inputs(args):
    inputs = selected_catalog(args, (INDEX, TABLE), originals)
    if args.database_dir is not None:
        return inputs, None  # A database directory has no map inventory.
    return inputs


def registered_table(anchors):
    item = ET.fromstring(anchors[INDEX]).findall("DatabaseList/MapRenderTimeInfoPath")
    if len(item) != 1 or item[0].get("value") != TABLE or item[0].get("type") != "resource":
        raise ValueError("render table is not selected by DBList")
    return ET.fromstring(anchors[TABLE])


def matching(row, t):
    first = datetime.strptime(row["from"], DATE_FORMAT)
    last = datetime.strptime(row["to"], DATE_FORMAT)
    if not first <= t <= last or DAYS[t.weekday()] not in row["weekdays"]:
        return None
    minutes = t.hour * 60 + t.minute
    lo = row["start_minute"]
    hi = row["end_minute"]
    if not lo <= hi:
        raise ValueError("overnight original range requires explicit new semantics")
    if not lo <= minutes <= hi:
        return None
    if t in (first, last) or minutes in (lo, hi):
        return "boundary_unverified"
    return "interior_candidate"


def evaluate(rows, stage, sector, when):
    t = datetime.strptime(when, DATE_FORMAT)
    options = []
    for idx, row in enumerate(rows):
        if row["stage"] != stage or row["sector"] != sector:
            continue
        why = matching(row, t)
        if why:
            options.append({"native_ordinal": idx, "classification": why, **row})
    status = "no_registered_condition"
    if len(options) == 1:
        status = options[0]["classification"]
    elif len(options) > 1:
        status = "multiple_candidates_no_native_precedence"
    return {
        "stage": stage,
        "sector": sector,
        "game_local_time": when,
        "status": status,
        "candidates": options,
    }


def render(args):
    from .p18_quest_item_audit import publish

    blobs, names = render_inputs(args)
    tree = registered_table(blobs)
    rows = bake(tree)
    for row in rows:
        row["map_body_exact_in_this_archive"] = None if names is None else row["map_path"] in names
    fields = sorted({node.tag for node in tree.iter()})
    witness = {
        "scope": "original map variant selection only; no original lighting parameters inferred",
        "archive_sha256": args.expect_archive_sha256,
        "table": TABLE,
        "bytes": len(blobs[TABLE]),
        "sha256": hashlib.sha256(blobs[TABLE]).hexdigest(),
        "all_element_names": fields,
        "stage_sector_pairs": len({(r["stage"], r["sector"]) for r in rows}),
        "conditions": len(rows),
        "registered_map_paths": len({r["map_path"] for r in rows}),
        "loose_referenced_map_files": None if names is None else sum(r["map_body_exact_in_this_archive"] for r in rows),
        "native_lighting_uniforms": None,
    }
    if args.database_dir is not None:
        witness["source"] = "registered original Common/Database; map bodies not inspected"
        witness["db_list_sha256"] = hashlib.sha256(blobs[INDEX]).hexdigest()
    result = {"original": witness, "query": evaluate(rows, args.stage, args.sector, args.at)}
    if args.output:
        publish(args.output, {**result, "ordered_original_conditions": rows})
    return result


def register(sub):
    cmd = sub.add_parser("codex-map-render", help="对照原版日期、星期和本地时段选择地图变体，不编造光照颜色")
    catalog_input_options(cmd)
    cmd.add_argument("--stage", required=True)
    cmd.add_argument("--sector", required=True)
    cmd.add_argument("--at", required=True)
    cmd.add_argument("--output", type=Path)
    cmd.set_defaults(run=render)
