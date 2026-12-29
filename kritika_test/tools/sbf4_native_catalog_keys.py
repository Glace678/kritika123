# 【模块职责】仅恢复已证实原始 BattlePass 奖励表漏写的键类型。
# 【上游入口与下游输出】固定原文件的解析树 → 同一源中显式 IdType 奖励引用的类型。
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
