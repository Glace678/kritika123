"""【模块职责】从授权明文目录或小包按原 DBList 登记列出宠物远征的时长、魅力、奖励与扩展魅力源。
【上下游】原目录或带独立 SHA 的小包；可按区域/宠物询价，或把经核实的两份明文导到新的私有资源根。
【不变量】分钟不当秒，奖励尾差不重归一化，补表不能代替角色真实觉醒与突破记录。
【修改指南】只能添加 DBList/ItemList 明确登记的文件；只读诊断从不操作货币、背包或存档。
"""

from decimal import Decimal
import hashlib
from pathlib import Path
import tempfile
from xml.etree import ElementTree as ET
from .p18_npc_sources import catalog_input_options, payload, selected_catalog
from .p18_quest_item_sources import PREFIX, members

REG = "/Database/DBList.xml"
PET = "/Database/PetExplorationInfo.xml"
EXT = "/Database/PetExtendInfo.xml"
ITEMS = "/Database/ItemList.xml"
CHINA = "/Database/Item/CN_Pet.xml"
NAMES = {REG, PET, EXT, ITEMS, CHINA}
ANCHORS = {"PetExplorationInfoPath": PET, "PetExtendInfoPath": EXT, "ItemInfoPath": ITEMS}


def scalar(row, key):
    nodes = row.findall(key)
    if len(nodes) != 1 or not nodes[0].get("value"):
        raise ValueError("missing or repeated native field: " + key)
    return nodes[0].attrib["value"]


def gather(raw):
    selected = {}
    total = 0
    with members(raw) as archive:
        for item in archive:
            total += max(512, item.size + 512)
            if total > 1024**3:
                raise ValueError("loose source expansion bound exceeded")
            if not item.name.startswith(PREFIX + "/Database/"):
                continue
            name = item.name.removeprefix(PREFIX)
            if name not in NAMES:
                continue
            if name in selected:
                raise ValueError("duplicate registered pet source")
            selected[name] = payload(archive, item)
    if set(selected) != NAMES:
        raise ValueError("exact original pet inputs unavailable")
    return selected


def read_sources(blobs):
    roots = {
        k: ET.fromstring(v, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
        for k, v in blobs.items()
    }
    reg = roots[REG].find("DatabaseList")
    for field, path in ANCHORS.items():
        matches = reg.findall(field) if reg is not None else []
        if len(matches) != 1 or matches[0].get("value") != path or matches[0].get("type") != "resource":
            raise ValueError("unexpected native registry: " + field)
    link = roots[ITEMS].findall("./ItemList/item[@value='" + CHINA + "'][@type='resource']")
    if len(link) != 1:
        raise ValueError("missing unique native CN_Pet item-source registration")
    return roots


def minute(row):
    children = list(row)
    i = next(i for i, e in enumerate(children) if e.tag == "Duration")
    comments = []
    for e in children[i + 1 :]:
        if e.tag is not ET.Comment:
            break
        comments.append((e.text or "").strip())
    if "분" not in comments:
        raise ValueError("original minute unit not available")
    return int(scalar(row, "Duration"))


def native_flag(row, key):
    if row.find(key) is None:
        return None
    value = scalar(row, key)
    if value not in ("true", "false"):
        raise ValueError("unknown original reward flag")
    return value == "true"


def reward_tables(rules):
    tables = {}
    for pair in rules.findall("RewardTable/item"):
        key = scalar(pair, "key")
        if key in tables:
            raise ValueError("duplicate native reward group")
        values = []
        for row in pair.findall("value/item"):
            weight = scalar(row, "Probability")
            amount = int(scalar(row, "Count"))
            if amount < 1 or not 0 <= Decimal(weight) <= 1:
                raise ValueError("invalid stock reward")
            values.append(
                {
                    "item": scalar(row, "ItemId"),
                    "count": amount,
                    "weight": weight,
                    "special": native_flag(row, "IsSpecial"),
                    "shown": native_flag(row, "IsShowing"),
                }
            )
        tables[key] = values
    return tables


def native_areas(rules, tables):
    result = {}
    for pair in rules.findall("Areas/item"):
        rid = int(scalar(pair, "key"))
        row = pair.find("value")
        duration = minute(row)
        table = scalar(row, "RewardTableId")
        if table not in tables or rid in result or duration <= 0:
            raise ValueError("invalid native area linkage")
        result[rid] = {
            "id": rid,
            "duration_minutes": duration,
            "duration_seconds": 60 * duration,
            "required_charm": int(scalar(row, "NeedCharm")),
            "reward_table": table,
            "localized_name_key": scalar(row, "Name"),
        }
    return result


def charm(roots, pet):
    base = {}
    for row in roots[CHINA].findall("Items/item"):
        key = scalar(row, "Id")
        if key in base:
            raise ValueError("ambiguous native CN pet Id")
        base[key] = int(scalar(row, "PetCharmValue"))
    extra = roots[EXT].find("PetExtendInfo")
    awake = {scalar(p, "key"): int(scalar(p, "value")) for p in extra.findall("AwakenCharmInfos/item")}
    limit = {
        scalar(p, "key"): {scalar(q, "key"): int(scalar(q, "value")) for q in p.findall("value/item")}
        for p in extra.findall("OvercomeCharmInfos/item")
    }
    return {
        "cn_pet_rows": len(base),
        "unique_base_values": sorted(set(base.values())),
        "requested_pet": pet,
        "base_charm": base.get(pet),
        "awakening_by_native_grade": awake,
        "overcome_by_grade_step": limit,
        "effective_player_charm": None,
        "grade_or_progress_assumed": False,
    }


def save_native(blobs, destination):
    if destination.exists() or destination.is_symlink():
        raise ValueError("choose a fresh private Resource root")
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        stage = Path(temp) / "Resource"
        db = stage / "Common" / "Database"
        db.mkdir(parents=True, mode=0o700)
        for name in (REG, PET):
            (db / Path(name).name).write_bytes(blobs[name])
        if destination.exists():
            raise ValueError("native export destination appeared")
        stage.rename(destination)


def inspect(args):
    blobs = selected_catalog(args, NAMES, gather)
    roots = read_sources(blobs)
    rules = roots[PET].find("PetExplorationInfo")
    if rules is None or rules.get("type") != "Apple::Sdb::PetExplorationInfo":
        raise ValueError("not native pet rules")
    tables = reward_tables(rules)
    areas = native_areas(rules, tables)
    area = areas.get(args.area)
    if args.area is not None and area is None:
        raise ValueError("unknown registered area")
    costs = {
        scalar(p, "key"): int(scalar(p, "value"))
        for p in rules.findall("ReceiveSpecialRewardNeedItemCount/item")
    }
    result = {
        "scope": "exact original clear XML; no live pet state, sampling or awards",
        "archive_sha256": args.expect_archive_sha256,
        "source_sha256": {k: hashlib.sha256(v).hexdigest() for k, v in blobs.items()},
        "areas": list(areas.values()),
        "special_claim_item": scalar(rules, "ReceiveSpecialRewardNeedItem"),
        "special_claim_costs": costs,
        "native_repeat_factor": int(scalar(rules, "RepeatFactor")),
        "charm": charm(roots, args.pet),
        "table_summaries": {k: table_summary(v) for k, v in tables.items()},
        "selected_area": area,
    }
    if args.list_rewards:
        if area is None:
            raise ValueError("--list-rewards requires --area")
        result["reward_rows"] = tables[area["reward_table"]]
    if args.export_clock_root:
        if args.database_dir and args.export_clock_root.resolve().is_relative_to(args.database_dir.resolve()):
            raise ValueError("choose an export directory outside the original Database")
        save_native(blobs, args.export_clock_root)
    return result


def table_summary(rows):
    return {
        "rows": len(rows),
        "weight_sum_exact": str(sum(Decimal(r["weight"]) for r in rows)),
        "explicit_special": sum(r["special"] is True for r in rows),
        "missing_special": sum(r["special"] is None for r in rows),
    }


def register(cmds):
    p = cmds.add_parser("pet-expedition", help="核真原生远征分钟、魅力和奖励行；不发奖或动存档")
    catalog_input_options(p)
    p.add_argument("--area", type=int)
    p.add_argument("--pet")
    p.add_argument("--list-rewards", action="store_true")
    p.add_argument("--export-clock-root", type=Path)
    p.set_defaults(run=inspect)
