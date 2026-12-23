"""【模块职责】将直接注册的单张 XML 投影为可核对的职业、技能、装备、门槛与刻印关系。
【上下游】只接收来源层已核验的 XML；输出到新建的私人攻略对照库，而非角色或游戏数据。
【不变量】保留同名不同源的行；默认拥有、可学、装备分类、明确前置和索引存在各自独立。
【修改指南】新增字段先认原类型；装备缺失表不能通过套装引用或本地化文本反向补造。
"""

import re
from .p18_build_sources import DIRECT
from .p18_quest_item_sources import TYPES

GROUPS = {
    "class": ("Class", {"Apple::Sdb::ClassInfo"}),
    "skill": ("Skills", {"Apple::Sdb::Skill"}),
    "item": ("Items", TYPES),
    "set": ("EquipmentSetInfos", {"Apple::Sdb::EquipmentSetInfo"}),
    "imprint": ("ImprintingInfo", {"Apple::Sdb::ImprintingInfo"}),
    "points": ("SkillPointInfo", {"Apple::Sdb::SkillPointInfo"}),
    "jewel": ("JewelInfo", {"Apple::Sdb::JewelInfo"}),
    "talisman": ("TalismanInfos", {"Apple::Sdb::TalismanInfo"}),
    "stars": ("StarEngraveInfo", {"Apple::Sdb::StarEngraveInfo"}),
}


def value(row, path, fallback=None):
    node = row.find(path)
    if node is None:
        return fallback
    return node.get("value", fallback)


def values(row, path):
    return [n.get("value") for n in row.findall(path) if n.get("value")]


def num(row, path, typ=int):
    s = value(row, path)
    return typ(s) if s is not None else None


def range_value(s):
    if s is None:
        return None, None
    m = re.fullmatch(r"\(\s*(-?\d+)\s*,\s*(-?\d+)\s*\)", s)
    if not m:
        raise ValueError("unrecognized native integer pair: " + s)
    return int(m[1]), int(m[2])


def native_class(db, src, ident, row):
    db.execute(
        "INSERT INTO native_class VALUES(?,?,?,?)",
        (ident, src, num(row, "ClassType"), value(row, "ClassName")),
    )
    for kind, path in (
        ("skill", "DefaultSkills/item"),
        ("item", "DefaultEquipment/item/value/key"),
        ("category", "EquipCategories/item"),
        ("ultra", "AvailableUltraSkillIds/item"),
    ):
        vals = values(row, path)
        db.executemany(
            "INSERT INTO class_link VALUES(?,?,?,?,?)",
            [(ident, src, kind, i, v) for i, v in enumerate(vals)],
        )
    for slot in row.findall("DefaultQuickSlot/item"):
        if value(slot, "value/QuickSlotType") == "SKILL":
            db.execute(
                "INSERT INTO class_link VALUES(?,?,?,?,?)",
                (ident, src, "quick", num(slot, "key"), value(slot, "value/Command")),
            )


def skill(db, src, key, row):
    info = row.find("SkillDetailInfo")
    if info is None:
        raise ValueError("missing native skill detail: " + key)
    vals = [num(info, x) for x in ("MinLevelToLearn", "MaxLevel", "SpToLearn", "LearnInterval")]
    db.execute(
        "INSERT INTO skill VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            key,
            src,
            value(row, "OwnerClassType"),
            value(row, "SkillType"),
            *vals,
            num(info, "Cooldown", float),
            num(info, "AttackNum"),
            num(info, "AttackPowerRate", float),
            num(info, "AttackPowerRatePerLevel", float),
            num(info, "ConsumeMp", float),
            value(row, "ElementalAttribute"),
            value(row, "PhysicalAttribute"),
        ),
    )
    db.executemany(
        "INSERT INTO usable VALUES(?,?,?)", [(key, src, c) for c in values(row, "UsableClassTypeList/item")]
    )
    for p in row.findall("PrecedingSkills/item"):
        db.execute(
            "INSERT INTO prerequisite VALUES(?,?,?,?)", (key, src, value(p, "SkillId"), num(p, "Level"))
        )


def item(db, src, key, row):
    equip = row.find("EquipInfo")
    if equip is None:
        shape = (None, None, None, None)
    else:
        shape = (
            value(equip, "EquipPart"),
            value(equip, "EquipCategory"),
            *range_value(value(equip, "LimitLevel")),
        )
    db.execute("INSERT INTO item VALUES(?,?,?,?,?,?,?)", (key, src, num(row, "ItemLevel"), *shape))


def equipment_set(db, src, key, row):
    db.execute("INSERT INTO native_set VALUES(?,?)", (key, src))
    db.executemany(
        "INSERT INTO set_member VALUES(?,?,?)", [(key, src, x) for x in values(row, "Equipments/item")]
    )
    for b in row.findall("EquipEffectInfos/item"):
        db.execute("INSERT INTO set_threshold VALUES(?,?,?)", (key, src, num(b, "MinEquipedCount")))


def imprint(db, src, key, row):
    db.execute(
        "INSERT INTO imprint VALUES(?,?,?,?)",
        (key, src, value(row, "TargetClassId"), value(row, "TargetSkillId")),
    )


def points(db, src, key, row):
    for r in row.findall("SkillPointsPerLevel/item"):
        db.execute(
            "INSERT INTO sp VALUES(?,?,?,?,?)",
            (key, src, *range_value(value(r, "LevelRange")), num(r, "GainSkillPoint")),
        )


def visit(db, kind, src, tree):
    if kind in ("souls", "chaos"):
        group = tree.find(DIRECT[kind][2])
        if group is None:
            raise ValueError("missing stock support group")
        for r in group:
            db.execute("INSERT INTO support VALUES(?,?,?,?)", (kind, src, r.tag, len(r)))
        return len(group)
    group, types = GROUPS[kind]
    rows = tree.findall(group + "/item")
    count = 0
    for record in rows:
        count += visit_record(db, kind, src, record, types)
    return count


WRITERS = {
    "class": native_class, "skill": skill, "item": item,
    "set": equipment_set, "imprint": imprint, "points": points,
}


def visit_record(db, kind, src, record, types):
    if record.tag != "item" or record.get("type") not in types:
        return 0
    ident = value(record, "Id")
    if not ident:
        return 0
    writer = WRITERS.get(kind)
    if writer is None:
        db.execute("INSERT INTO attachment VALUES(?,?,?)", (kind, ident, src))
    else:
        writer(db, src, ident, record)
    return 1
