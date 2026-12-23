"""【模块职责】只接受原目录注册的职业、技能、刻印、物品和套装明文；不猜表名或关联。
【上下游】独立摘要核对过的小包→目录来源表、逐个原始 XML；一次只持有一张大表。
【不变量】大小写唯一候选、缺失、多义与精确命中分开保留；不展开分片、不执行资源。
【修改指南】增加来源必须同时给原 DBList 键、精确登记路径与预期分组名。
"""

from collections import Counter
import hashlib
import re
from xml.etree import ElementTree as ET
from .p18_npc_sources import payload
from .p18_quest_item_sources import PREFIX, members, resolve

ROOT = "/Database/DBList.xml"
LISTS = {
    "class": ("ClassListFilePath", "/Database/ClassList.xml", "ClassList"),
    "skill": ("SkillListFilePath", "/Database/SkillList.xml", "SkillList"),
    "item": ("ItemInfoPath", "/Database/ItemList.xml", "ItemList"),
    "set": ("EquipmentSetInfoPath", "/Database/EquipmentSetInfoList.xml", "EquipmentSetInfoList"),
}
DIRECT = {
    "imprint": ("ImprintingInfoPath", "/Database/ImprintingInfo.xml", "ImprintingInfo"),
    "points": ("SkillPointInfoPath", "/Database/Skill/SkillPointInfo.xml", "SkillPointInfo"),
    "jewel": ("JewelInfoPath", "/Database/Item/JewelInfo.xml", "JewelInfo"),
    "talisman": ("TalismanInfoPath", "/Database/Item/TalismanInfo.xml", "TalismanInfos"),
    "stars": ("StarEngraveInfoPath", "/Database/Item/StarEngraveInfo.xml", "StarEngraveInfo"),
    "souls": ("SoulSystemInfoPath", "/Database/Soul/SoulSystemInfo.xml", "SoulSystemInfo"),
    "chaos": ("PowerOfChaosInfoPath", "/Database/PowerOfChaosInfo.xml", "PowerOfChaosInfo"),
}
NATIVE_PATH = re.compile(r"^/Database/(?:[\w-]+/)*[\w-]+\.xml$", re.ASCII)


def inspect(raw):
    anchors = {}
    names = set()
    look = {ROOT} | {c[1] for c in LISTS.values()}
    total = 0
    with members(raw) as archive:
        for entry in archive:
            total += max(512, entry.size + 512)
            if total > 1024**3:
                raise ValueError("expected the small loose XML archive")
            if not entry.isfile() or not entry.name.startswith(PREFIX + "/Database/"):
                continue
            name = entry.name[len(PREFIX) :]
            if name in names:
                raise ValueError("duplicate physical table: " + name)
            names.add(name)
            if name in look:
                anchors[name] = payload(archive, entry)
    return anchors, names


def registered(blob, group):
    vals = []
    for r in ET.fromstring(blob).findall(group + "/item"):
        v = r.get("value", "")
        if r.get("type") != "resource" or not NATIVE_PATH.fullmatch(v):
            raise ValueError("not a native XML table registration")
        vals.append(v)
    if not vals or len(set(vals)) != len(vals):
        raise ValueError("empty or ambiguous native list: " + group)
    return vals


def registrations(raw, db):
    return registration_plan(*inspect(raw), db)


def registration_plan(anchors, names, db):
    reg = ET.fromstring(anchors[ROOT]).find("DatabaseList")
    plan = {}
    for kind, (tag, path, group) in (LISTS | DIRECT).items():
        if [x.get("value") for x in reg.findall(tag)] != [path]:
            raise ValueError("unexpected native registry: " + tag)
        listed = registered(anchors[path], group) if kind in LISTS else [path]
        result, missing, ambiguous = resolve(listed, names)
        for status, seq in [("missing", missing), ("ambiguous", ambiguous)]:
            db.executemany(
                "INSERT INTO source(kind,declared,match) VALUES(?,?,?)", [(kind, p, status) for p in seq]
            )
        for actual, (mode, declared) in result.items():
            if actual in plan:
                raise ValueError("table claimed by multiple unrelated registries")
            plan[actual] = (kind, declared, mode)
        db.execute("INSERT INTO registry VALUES(?,?,?,?)", (kind, tag, path, len(listed)))
    for name, data in anchors.items():
        db.execute("INSERT INTO anchor VALUES(?,?,?)", (name, len(data), hashlib.sha256(data).hexdigest()))
    return plan


def read_registered(raw, db, visit):
    plan = registrations(raw, db)
    with members(raw) as a:
        for e in a:
            name = e.name.removeprefix(PREFIX)
            if name not in plan:
                continue
            kind, declared, mode = plan.pop(name)
            data = payload(a, e)
            tree = ET.fromstring(data)
            count = visit(db, kind, name, tree)
            db.execute(
                "INSERT INTO source VALUES(?,?,?,?,?,?,?)",
                (kind, declared, name, mode, len(data), hashlib.sha256(data).hexdigest(), count),
            )
    if plan:
        raise ValueError("registered data changed while reading it")
