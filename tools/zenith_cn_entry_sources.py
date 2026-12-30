# 【模块职责】只核对普通初次进图 NPC 动作与国服 WARRIOR 投射物的准确原始松散 XML。
# 【上游入口与下游输出】操作者显式指定 Resource/Common/Database；输出字节指纹与静态引用。
# 【线程模型与不变量】单进程只读六个固定路径；不枚举资料包，不打开游戏或存档。
# 【安全修改指南】存在与引用均不等于实机触发、伤害或权威原版身份。

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from xml.etree import ElementTree

from find_zenith_cn_settlement import regular


TARGETS = (
    "Stage/Ep01/Stage01.xml", "NpcList/21_Object/Rg01Object.xml", "ActionList.xml",
    "Action/Object/Region01/Tutorial_NpcCheck.xml", "ProjectileList.xml", "Projectile/WarriorProjectile.xml",
)
ACTOR = "Tutorial_NpcPopUp01"
ACTION = "Tutorial_NpcCheck"
ACTION_REF = "/Database/" + TARGETS[3]
PROJECTILE_REF = "/Database/" + TARGETS[5] + "|WARRIOR"
LIMIT = 8 * 1024 * 1024


def direct_fields(item):
    return {child.tag: child.get("value") for child in item if "value" in child.attrib}


def stage_placements(root):
    rows = []
    for item in root.iter("item"):
        fields = direct_fields(item)
        if fields.get("NpcId") == ACTOR and "DefaultActionId" in fields:
            rows.append({"placement": ACTOR, "default": fields["DefaultActionId"]})
    return rows


def stage_destroy_conditions(root):
    rows = []
    for sector in root.iter("item"):
        if sector.get("type") != "Apple::Sdb::Sector":
            continue
        sector_id = sector.find("Id")
        for condition in sector.findall("./AdditionalNpcPopInfos/item/Infos/item/Condition"):
            dead = condition.find("DestroyedNpcId")
            if dead is not None and dead.get("value") == ACTOR:
                name = sector_id.get("value") if sector_id is not None else None
                rows.append({"sector": name, "requiresDestroyedNpc": ACTOR,
                             "conditionType": condition.get("type")})
    return rows


def npc_rows(root):
    rows = []
    for item in root.iter("item"):
        fields = direct_fields(item)
        if fields.get("Id") == ACTOR:
            rows.append({"npc": ACTOR, "actionList": fields.get("ActionListId")})
    return rows


def resource_rows(root, reference):
    return [{"resource": reference} for item in root.iter("item")
            if (item.get("type"), item.get("value")) == ("resource", reference)]


def action_rows(root):
    rows = []
    for element in root.iter():
        if element.get("value") in ("Standby", "SelfDestroy"):
            rows.append({"field": element.tag, "value": element.get("value")})
            if len(rows) == 64:
                break
    return rows


def extract(root, key):
    if key == TARGETS[0]:
        return stage_placements(root) + stage_destroy_conditions(root)
    if key == TARGETS[1]:
        return npc_rows(root)
    if key == TARGETS[2]:
        return resource_rows(root, ACTION_REF)
    if key == TARGETS[3]:
        return action_rows(root)
    if key == TARGETS[4]:
        return resource_rows(root, PROJECTILE_REF)
    return []

def inspect(root, name):
    record = {"path": name}
    try:
        path, size = regular(root, name)
        if size > LIMIT:
            return dict(record, status="over_budget", bytes=size)
        start = path.stat()
        with path.open("rb") as stream:
            raw = stream.read(size + 1)
        end = path.stat()
        if len(raw) != size or start.st_mtime_ns != end.st_mtime_ns or start.st_ino != end.st_ino:
            raise ValueError("file changed")
        record.update(bytes=size, sha256=sha256(raw).hexdigest())
        if b"<!DOCTYPE" in raw.replace(b"\0", b""):
            raise ValueError("DTD not supported")
        parsed = ElementTree.fromstring(raw)
        return dict(
            record, status="parsed_xml_unverified_origin", xml_root=parsed.tag, evidence=extract(parsed, name)
        )
    except FileNotFoundError:
        return dict(record, status="missing")
    except (OSError, ValueError, ElementTree.ParseError) as error:
        return dict(record, status="unreadable_or_invalid", reason=str(error))


def references(rows):
    stage, npc, actions, _, projectiles, _ = (row.get("evidence", []) for row in rows)
    placement = {"placement": ACTOR, "default": "Standby"} in stage
    destruction = any(
        item.get("sector") == "Sector02" and item.get("requiresDestroyedNpc") == ACTOR
        for item in stage
    )
    return {
        "stage_to_tutorial_npc": placement and destruction,
        "npc_to_action_list": {"npc": ACTOR, "actionList": ACTION} in npc,
        "action_list_to_loose_xml": {"resource": ACTION_REF} in actions,
        "projectile_list_to_warrior_xml": {"resource": PROJECTILE_REF} in projectiles,
    }


def main():
    parser = ArgumentParser(description="Locate exact original NPC action and Warrior projectile XML")
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    root = args.database.absolute()
    expected = ("resource", "common", "database")
    suffix = tuple(part.casefold() for part in root.parts[-3:])
    if root.resolve() != root or suffix != expected or not root.is_dir():
        parser.error("provide the regular exported Resource/Common/Database directory")
    rows = [inspect(root, name) for name in TARGETS]
    matches = references(rows)
    print(json.dumps(dict(files=rows, reference_matches=matches, proves_runtime_trigger=False,
                          proves_original_origin=False),
                     ensure_ascii=False, indent=2))
    all_parsed = all(row["status"] == "parsed_xml_unverified_origin" for row in rows)
    return 0 if all_parsed and all(matches.values()) else 3


if __name__ == "__main__":
    raise SystemExit(main())
