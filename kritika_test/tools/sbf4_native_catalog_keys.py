# 【模块职责】仅恢复已证实原始目录的漏写或错位类型。
# 【上游入口与下游输出】固定原文件的解析树 → 经原生结构证实的明确源类型。
# 【线程模型与不变量】只补 type，不变更任何奖励键、道具、数量、区域配置或原文件。
# 【安全修改指南】改键之前检验完整源 SHA、同源引用与全部原生计数记录；保留不适用文件的拒绝。
from hashlib import sha256


# 全部60个源键都有一对一同源 IdType 引用，亦存在原生完整107条计数宽键记录。
# 原生区域道具和数量不同，不可将其用于替换源数值。
BATTLEPASS_SOURCE = "d250561856b459002d17a462a5eb6209fb265ec0f8bac29c86b157ff12c71606"


def restore_native_battlepass_keys(root, raw, counts=None):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    owner = root.find("BattlePassInfo")
    if owner is None or sha256(raw).hexdigest() != BATTLEPASS_SOURCE:
        return
    rewards = owner.find("Rewards")
    table = owner.find("RewardTable")
    if owner.attrib != {"type": "Apple::Sdb::BattlePassInfo"} or rewards is None or table is None:
        raise ValueError("Proven BattlePass owner shape changed")
    refs = [field.get("value") for field in rewards.iter() if field.get("type") == "IdType"]
    if table.attrib != {"type": "associative_array"} or len(table) != 60 or len(set(refs)) != 60:
        raise ValueError("Proven BattlePass reward table shape changed")
    keys = [reward_key(pair) for pair in table]
    if len(refs) != 60 or {key.get("value") for key in keys} != set(refs):
        raise ValueError("Proven BattlePass key references changed")
    for key in keys:
        key.set("type", "IdType")
    if counts is not None:
        counts["native_battlepass_reward_key_idtype"] += len(keys)


def reward_key(pair):
    if pair.tag != "item" or pair.attrib != {"type": "pair"} or len(pair) != 2:
        raise ValueError("Proven BattlePass pair shape changed")
    key, value = pair
    if key.tag != "key" or len(key) or set(key.attrib) != {"type", "value"} or key.get("type") != "":
        raise ValueError("Proven BattlePass key shape changed")
    if value.tag != "value" or value.attrib != {"type": "pair"} or len(value) != 2:
        raise ValueError("Proven BattlePass reward value shape changed")
    return key


# Native compiled fixed-NPC map: 46 owners, 163 complete records, one byte boolean
# and one count of wide-string pairs in every record. The exact XML has 196
# explicit true/false literals and authored array tokens. Regions differ: 153
# source records match directly, never substitute the remaining original values.
FIXED_NPC_SHOW_SOURCE = "1e5fae55d892e1f305cebec423df1f5ffdd5c9850b29a4e2033fc246053ac62d"


def restore_native_fixed_npc_show(root, raw, counts=None):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    owner = root.find("FixedNpcShowConditionInfo")
    if owner is None or sha256(raw).hexdigest() != FIXED_NPC_SHOW_SOURCE:
        return
    table = owner.find("ShowConditions")
    if owner.attrib != {"type": "Apple::Sdb::FixedNpcShowConditionInfo"} or table is None:
        raise ValueError("Proven fixed NPC visibility owner shape changed")
    if table.attrib != {"type": "associative_array"} or len(table) != 59:
        raise ValueError("Proven fixed NPC visibility table shape changed")
    rows = []
    for pair in table:
        rows.extend(visibility_fields(row) for row in visibility_rows(pair))
    if len(rows) != 196:
        raise ValueError("Proven fixed NPC visibility record count changed")
    for show, conditions in rows:
        show.set("type", "bool")
        conditions.set("type", conditions.attrib.pop("value"))
    if counts is not None:
        counts["native_fixed_npc_show_boolean"] += len(rows)
        counts["authored_fixed_npc_condition_array"] += len(rows)


def visibility_rows(pair):
    if pair.tag != "item" or pair.attrib != {"type": "pair"} or len(pair) != 2:
        raise ValueError("Proven fixed NPC visibility pair shape changed")
    key, rows = pair
    if key.tag != "key" or key.get("type") != "IdType" or len(key):
        raise ValueError("Proven fixed NPC visibility key shape changed")
    if rows.tag != "value" or rows.attrib != {"type": "array"}:
        raise ValueError("Proven fixed NPC visibility array shape changed")
    return rows


def visibility_fields(row):
    expected = {"type": "Apple::Sdb::FixedNpcShowConditionInfo::ShowConditionInfo"}
    if row.tag != "item" or row.attrib != expected or len(row) != 2:
        raise ValueError("Proven fixed NPC visibility record shape changed")
    show, conditions = row
    if show.tag != "IsShow" or show.attrib not in ({"value": "true"}, {"value": "false"}) or len(show):
        raise ValueError("Proven fixed NPC visibility boolean literal changed")
    if conditions.tag != "ConditionElements" or conditions.attrib != {"value": "array"}:
        raise ValueError("Proven fixed NPC visibility array token changed")
    return show, conditions
