# 【职责】仅恢复原生选角宠物位置逐项证明的原XML分隔符。
# 【上下游】SBF4编译与独立回读解析树；不改原文件、其他地图或原生资源。
# 【不变量】四确切原始拥有者的计数原生映射各19交集完全相同；其余源类位置原样保留。
# 【修改指南】不能推测未出现的类或原生坐标；变更须重新证明准确的映射身份和数位。
from hashlib import sha256

PET_SOURCE = "7461431dd211b9bd9712143ed6f37506d6db9ef903088c83abea00612012de83"
PROVEN_POSITIONS = {
    "Pet22_Tokang": ("ARCHITECT", "(-0.6, 0.1, 1.5))", "(-0.6, 0.1, 1.5)"),
    "Pet24_LuamiTokang": ("ARCHITECT", "(-0.6, 0.1, 1.5))", "(-0.6, 0.1, 1.5)"),
    "Pet56_MongMong": ("DOOMBLADE", "(-0.1, 0.1, 1.2", "(-0.1, 0.1, 1.2)"),
    "Pet63_MungMung": ("DOOMBLADE", "(-0.1, 0.1, 1.2", "(-0.1, 0.1, 1.2)"),
}


def restore_native_pet_positions(root, raw, counts):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"} or sha256(raw).hexdigest() != PET_SOURCE:
        return
    owners = root.find("PetInfos")
    if owners is None or owners.attrib != {"type": "array"}:
        raise ValueError("Proven pet position source shape changed")
    matched = {}
    for owner in owners.findall("item"):
        identity = owner.find("Id")
        if identity is None or owner.get("type") != "Apple::Sdb::PetInfo":
            continue
        name = identity.get("value")
        if name not in PROVEN_POSITIONS:
            continue
        if name in matched:
            raise ValueError("Repeated proven pet owner")
        matched[name] = position_field(owner, PROVEN_POSITIONS[name])
    if matched.keys() != PROVEN_POSITIONS.keys():
        raise ValueError("Proven pet position owner count changed")
    for name, field in matched.items():
        field.set("value", PROVEN_POSITIONS[name][2])
    if counts is not None:
        counts["native_pet_select_position_delimiter"] += len(matched)


def position_field(owner, proof):
    name, original, _ = proof
    table = owner.find("SelectPlayerPositions")
    if table is None or table.attrib != {"type": "associative_array"}:
        raise ValueError("Proven pet position map shape changed")
    fields = []
    for pair in table.findall("item"):
        key = pair.find("key")
        if key is None or key.get("value") != name:
            continue
        if pair.attrib != {"type": "pair"} or len(pair) != 2 or key.attrib != {"type": "wstring", "value": name}:
            raise ValueError("Proven pet position key shape changed")
        field = pair.find("value")
        if field is None or field.attrib != {"type": "float3", "value": original} or len(field):
            raise ValueError("Proven pet position field shape changed")
        fields.append(field)
    if len(fields) != 1:
        raise ValueError("Proven pet position field count changed")
    return fields[0]
