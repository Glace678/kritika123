# 【职责】按既有顺序恢复 SBF4 精确原生证明的数值字段。
# 【上下游】类型/结构解析之后执行；模块各自负责源 SHA 和字段边界。
# 【不变量】不推广空值、不改顺序、不增加任何原生未证据值。
# 【修改指南】新增单字段证明应保留独立边界、变源反例和字节回读。
from sbf4_native_action_values import restore_native_action_values
from sbf4_native_skill_values import restore_native_skill_distance
from sbf4_native_projectile_speed import restore_native_projectile_values
from sbf4_native_pet_positions import restore_native_pet_positions
from sbf4_native_tutorial_combo import restore_native_tutorial_combo_times
from sbf4_native_imprinting_target import restore_native_imprinting_target_count
from sbf4_native_ambient_positions import restore_native_ambient_positions
from sbf4_native_cinematic import restore_native_cinematic_numbers


def restore_native_numeric_values(root, raw, numeric_normalizations):
    restore_native_action_values(root, raw, numeric_normalizations)
    restore_native_skill_distance(root, raw, numeric_normalizations)
    restore_native_projectile_values(root, raw, numeric_normalizations)
    restore_native_pet_positions(root, raw, numeric_normalizations)
    restore_native_tutorial_combo_times(root, raw, numeric_normalizations)
    restore_native_imprinting_target_count(root, raw, numeric_normalizations)
    restore_native_ambient_positions(root, raw, numeric_normalizations)
    restore_native_cinematic_numbers(root, raw, numeric_normalizations)
