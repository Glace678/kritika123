# 【职责】恢复确切原ImprintingEventOption一个经native证明的空TargetCount。
# 【上下游】SBF4编译和独立回读共用解析树；不改原XML、事件机制或其他数值。
# 【不变量】目标owner与条件边界唯一，269实际显式计数对照（1/100）与原生完全一致。
# 【修改指南】未知来源、其他空值及其他目标选择逻辑不沿用此单字段证明。
from hashlib import sha256

IMPRINTING_SOURCE = "d9d9aa2cc3c66fa9a52aef6908c956bb25bc432d78af1f5807a9a414acf98663"
IMPRINTING_OWNER = "Imprinting_Big_Lolita02_EventOption_03_02C"


def restore_native_imprinting_target_count(root, raw, counts):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    group = root.find("EventOptionInfo")
    if group is None or sha256(raw).hexdigest() != IMPRINTING_SOURCE:
        return
    if group.attrib != {"type": "array"}:
        raise ValueError("Proven imprinting event collection changed")
    owners = [owner for owner in group.findall("item")
              if owner.find("Id") is not None and owner.find("Id").get("value") == IMPRINTING_OWNER]
    if len(owners) != 1 or owners[0].attrib != {"type": "Apple::Sdb::EventOptionInfo"}:
        raise ValueError("Proven imprinting event owner changed")
    field = target_count(owners[0])
    field.set("value", "0")
    if counts is not None:
        counts["native_imprinting_empty_target_count"] += 1


def target_count(owner):
    condition = owner.find("Condition")
    if condition is None or condition.attrib != {"type": "Apple::Sdb::EventOptionInfo::ConditionInfo"}:
        raise ValueError("Proven imprinting condition changed")
    target = condition.find("TargetCondition")
    if (target is None or target.attrib !=
            {"type": "Apple::Sdb::EventOptionInfo::ConditionInfo::TargetConditionInfo"}):
        raise ValueError("Proven imprinting target changed")
    expected = {"TargetType": "SELF", "DistanceCondition": "ASCENDING", "OnlyHitTarget": "false"}
    if any(target.find(name) is None or target.find(name).get("value") != text
           for name, text in expected.items()):
        raise ValueError("Proven imprinting target identities changed")
    fields = target.findall("TargetCount")
    if len(fields) != 1 or fields[0].attrib != {"type": "int", "value": ""} or len(fields[0]):
        raise ValueError("Proven imprinting target numeric shape changed")
    return fields[0]
