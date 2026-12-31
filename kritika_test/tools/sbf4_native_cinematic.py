# 【职责】只恢复原生CinematicDialogInfo逐字段确证的两个缺省数值。
# 【上下游】SBF4编译及独立回读共用确切原文；不改原资源。
# 【不变量】536原生拥有者首条对白边界一致，535显式位置/时长独立对照一致。
# 【修改指南】新源或其他空数值须重新核验 native owner、字段顺序及数位，不能通用补零。
from hashlib import sha256

CINEMATIC_SOURCE = "99dbcb41b3d6ef20676f38ed073bab2505931312cfb362bd506d0abc82c6ff91"
CINEMATIC_OWNER = "CD_Ep02Stage01_004"


def restore_native_cinematic_numbers(root, raw, counts):
    if root.tag != "allm" or root.attrib != {"version": "(0, 0)"}:
        return
    group = root.find("CinematicDialogInfos")
    if group is None or sha256(raw).hexdigest() != CINEMATIC_SOURCE:
        return
    if group.attrib != {"type": "array"}:
        raise ValueError("Proven cinematic collection shape changed")
    owners = []
    for owner in group.findall("item"):
        identity = owner.find("Id")
        if identity is not None and identity.get("value") == CINEMATIC_OWNER:
            owners.append(owner)
    if len(owners) != 1 or owners[0].attrib != {"type": "Apple::Sdb::CinematicDialogInfo"}:
        raise ValueError("Proven cinematic owner changed")
    dialogs = owners[0].find("Dialogs")
    if dialogs is None or dialogs.attrib != {"type": "array"} or len(dialogs) != 1:
        raise ValueError("Proven single cinematic dialogue changed")
    dialog = dialogs[0]
    if dialog.attrib != {"type": "Apple::Sdb::CinematicDialogInfo::Dialog"}:
        raise ValueError("Proven dialogue type changed")
    fields = [blank_field(dialog, "Position", "int"), blank_field(dialog, "Duration", "float")]
    for field in fields:
        field.set("value", "0")
    if counts is not None:
        counts["native_cinematic_empty_number"] += len(fields)


def blank_field(dialog, name, kind):
    fields = dialog.findall(name)
    if len(fields) != 1 or fields[0].attrib != {"type": kind, "value": ""} or len(fields[0]):
        raise ValueError("Proven cinematic numeric shape changed")
    return fields[0]
