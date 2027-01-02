# 【职责】按既有顺序恢复 SBF4 精确原生证明的数值字段。
# 【上下游】类型/结构解析之后执行；模块各自负责源 SHA 和字段边界。
# 【不变量】不推广空值、不改顺序、不增加任何原生未证据值。
# 【修改指南】新增单字段证明应保留独立边界、变源反例和字节回读。
from hashlib import sha256

from sbf4_native_action_values import restore_native_action_values
from sbf4_native_skill_values import restore_native_skill_distance
from sbf4_native_projectile_speed import restore_native_projectile_values
from sbf4_native_pet_positions import restore_native_pet_positions
from sbf4_native_tutorial_combo import restore_native_tutorial_combo_times
from sbf4_native_imprinting_target import restore_native_imprinting_target_count
from sbf4_native_ambient_positions import restore_native_ambient_positions
from sbf4_native_cinematic import restore_native_cinematic_numbers


MARBLE_XML_SHA = "fe97be5769ab0cc5d5dfbd07dcf3f60e92b75a8b8ef4c64a8a861f41aadacc66"


def restore_native_marble_numbers(root, raw, counts):
    """Only the witnessed four boards and the free ticket count; the paid ticket differs by edition."""
    marble = root.find("PartyMiniGameInfo/Marble")
    if marble is None or sha256(raw).hexdigest() != MARBLE_XML_SHA:
        return
    tiles = marble.findall("MarbleBoardList/item/value/item/Value")
    changed = 0
    for value in tiles:
        if value.get("value") in {"", "REWARD"}:
            value.set("value", "0")
            changed += 1
    marble.find("ExtraPlayTicketNeedCount").set("value", "0")
    if counts is not None:
        counts["native_marble_tile_zero_int"] += changed
        counts["native_marble_ordinary_ticket_count"] += 1


def restore_native_numeric_values(root, raw, numeric_normalizations):
    restore_native_action_values(root, raw, numeric_normalizations)
    restore_native_skill_distance(root, raw, numeric_normalizations)
    restore_native_projectile_values(root, raw, numeric_normalizations)
    restore_native_pet_positions(root, raw, numeric_normalizations)
    restore_native_tutorial_combo_times(root, raw, numeric_normalizations)
    restore_native_imprinting_target_count(root, raw, numeric_normalizations)
    restore_native_ambient_positions(root, raw, numeric_normalizations)
    restore_native_cinematic_numbers(root, raw, numeric_normalizations)
    restore_native_marble_numbers(root, raw, numeric_normalizations)
