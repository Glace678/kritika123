# 【职责】恢复精确原TutorialInfo源中13个经原生映射确认的空Combo Time。
# 【上下游】SBF4编译及独立回读共用解析树；不改原XML、规范数值或其他关卡。
# 【不变量】每个精确owner首条件键/ID均为空；原生float32精确为零，11个显式时长对照一致。
# 【修改指南】未知源、其他映射或计数不符不能套用数值补全。
from hashlib import sha256

TUTORIAL_SOURCE = "a5ee2f78039fae7eaeaef10ae455740bd74d426a2c4c7fd6f59291cd4e89daf7"
PROVEN_TUTORIAL_OWNERS = {
    "Ep01Stage01_001", "Ep01Stage01_002", "Ep01Stage01_002_Side",
    "Ep01Stage01_004", "Ep01Stage01_005", "Ep01Stage01_201", "Ep01Stage01_202",
    "MonkTutorial_001", "MonkTutorial_002", "MonkTutorial_004",
    "MonkTutorial_005", "MonkTutorial_006", "MonkTutorial_007",
}


def restore_native_tutorial_combo_times(root, raw, counts):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    group = root.find("TutorialInfos")
    if group is None or sha256(raw).hexdigest() != TUTORIAL_SOURCE:
        return
    if group.attrib != {"type": "array"}:
        raise ValueError("Proven tutorial collection changed")
    matched = {}
    for owner in group.findall("item"):
        identity = owner.find("Id")
        name = identity.get("value") if identity is not None else None
        if name not in PROVEN_TUTORIAL_OWNERS:
            continue
        if name in matched or owner.attrib != {"type": "Apple::Sdb::TutorialInfo"}:
            raise ValueError("Proven tutorial owner changed")
        matched[name] = combo_time(owner)
    if matched.keys() != PROVEN_TUTORIAL_OWNERS:
        raise ValueError("Proven tutorial count changed")
    for field in matched.values():
        field.set("value", "0")
    if counts is not None:
        counts["native_tutorial_blank_combo_time"] += len(matched)


def combo_time(owner):
    conditions = owner.find("CompleteConditions")
    if conditions is None or conditions.attrib != {"type": "array"} or not len(conditions):
        raise ValueError("Proven tutorial condition changed")
    entries = conditions[0].find("ComboInfos")
    if entries is None or entries.attrib != {"type": "associative_array"} or len(entries) != 1:
        raise ValueError("Proven tutorial combo map changed")
    pair = entries[0]
    key, value = pair.find("key"), pair.find("value")
    if pair.attrib != {"type": "pair"} or key is None or key.attrib != {"type": "wstring", "value": ""}:
        raise ValueError("Proven tutorial combo key changed")
    if value is None or value.attrib != {"type": "Apple::Sdb::TutorialInfo::Condition::ComboInfo"}:
        raise ValueError("Proven tutorial combo value changed")
    identity, time = value.find("Id"), value.find("Time")
    if identity is None or identity.attrib != {"type": "wstring", "value": ""}:
        raise ValueError("Proven tutorial combo identity changed")
    if time is None or time.attrib != {"type": "float", "value": ""} or len(time):
        raise ValueError("Proven tutorial combo time changed")
    return time
