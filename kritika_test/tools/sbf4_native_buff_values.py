# 【职责】恢复已由原始 BuffList 完整字典验证的 12 个文本声明。
# 【输入输出】原 XML 字节及瞬时树 → 只恢复两具名等级字典的字符串类型。
# 【不变量】原始字节和数值不变；其他文件、值或版本不得因本规则通过。
# 【修改指南】新增证据须核对完整原生记录及有明确类型的同键对照。
from hashlib import sha256

MONSTER_BUFF_SOURCE = "421443c26c2e901e13357a39a95eda4465a564062b6607b63f440f8436749dc4"
BUFF_TEXT_KEYS = frozenset((
    "BuffId_1", "ChangeBuffId_1", "CheckbuffId_1",
    "BuffId_2", "ChangeBuffId_2", "CheckbuffId_2",
))
BUFF_TEXT_OWNERS = frozenset(("Tiri_PlayerbuffRedPower", "Tiri_PlayerbuffRedPower_Hard"))
BUFF_OWNERS = "./Buffs[@type='array']/item[@type='Apple::Sdb::Buff']"
BUFF_LEVELS = "./Levels[@type='array']/item[@type='Apple::Sdb::BuffInfo::LevelDef']"
BUFF_PAIRS = "./Params[@type='associative_array']/item[@type='pair']"


def restore_native_buff_values(root, raw, counts=None):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"} or root.find("Buffs") is None:
        return
    if sha256(raw).hexdigest() != MONSTER_BUFF_SOURCE:
        return
    fields = []
    for owner in root.findall(BUFF_OWNERS):
        identity = owner.find("Id")
        if identity is None or identity.get("value") not in BUFF_TEXT_OWNERS:
            continue
        for level in owner.findall(BUFF_LEVELS):
            rank = level.find("Level")
            if rank is not None and rank.get("value") == "1":
                fields.extend(proven_pairs(level))
    if len(fields) != 12:
        raise ValueError("Proven MonsterBuff text field shape changed")
    for field in fields:
        field.set("type", "wstring")
    if counts is not None:
        counts["native_monster_buff_text_parameter"] += len(fields)


def proven_pairs(level):
    fields = []
    for pair in level.findall(BUFF_PAIRS):
        key = pair.find("key[@type='wstring']")
        value = pair.find("value[@type='float']")
        if key is not None and value is not None and key.get("value") in BUFF_TEXT_KEYS:
            fields.append(value)
    return fields
