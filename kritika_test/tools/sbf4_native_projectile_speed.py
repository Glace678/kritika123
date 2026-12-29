# 【模块职责】恢复实际原生固定弹体前缀证明的原始空白速度或错误字段声明。
# 【上下游】编译和独立回读共同解析的临时 XML；仅精确已证明的整文件。
# 【不变量】按完整原始SHA及原owner字段锁定；普通空白数值仍须严格拒收。
# 【复核】实际原生结构、显式模型/时间/形状/动作及同动作组不同明确速度值对照。
from hashlib import sha256


PROVEN_SPEED_ZERO = {
    "f3ecefa9b583ef9676ef94b89643cc62eb65e6057f2f7dd8b108e9c03a3ce092": ('ItemBlusSpringProjectile', 21),
    "f1084a0d3ad27f2bc7b744df2c86faa290b7e7569b34ec2088c7a34ea3b9b48a": ('ItemSoulProjectile', 2),
}


def restore_native_projectile_values(root, raw, counts):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    projectiles = root.find("Projectile")
    if projectiles is None:
        return
    source_hash = sha256(raw).hexdigest()
    if source_hash == PROVEN_INTERVAL_SOURCE:
        restore_native_projectile_interval(projectiles, counts)
        return
    proven = PROVEN_SPEED_ZERO.get(source_hash)
    if proven is None:
        return
    name, expected = proven
    if projectiles.get("type") != "array":
        raise ValueError("Native projectile source shape changed: " + name)
    targets = []
    for owner in projectiles.findall("item"):
        if owner.get("type") != "Apple::Sdb::Projectile":
            continue
        field = owner.find("Speed")
        if field is not None and field.get("value") == "":
            if field.attrib != {"type": "float", "value": ""} or len(field):
                raise ValueError("Proven projectile speed field changed: " + name)
            targets.append(field)
    if len(targets) != expected:
        raise ValueError("Proven projectile speed count differs: " + name)
    for field in targets:
        field.set("value", "0")
    if counts is not None:
        counts["native_projectile_speed_zero"] += expected


# Independently located native ReHitInterval is the exact float32 representation
# of 0.14; the XML declaration alone is wrong. Do not round the authored value.
PROVEN_INTERVAL_SOURCE = "6dd80947bb5500aa028a6488a4fa8318976c4c5b0378609639a7753fe8255ea4"
PROVEN_INTERVAL_OWNER = "ParliamentElite_Bc_Atk03"


def restore_native_projectile_interval(projectiles, counts):
    owners = [
        owner for owner in projectiles.findall("item")
        if owner.get("type") == "Apple::Sdb::Projectile"
        and owner.find("Id") is not None
        and owner.find("Id").get("value") == PROVEN_INTERVAL_OWNER
    ]
    if len(owners) != 1:
        raise ValueError("Proven projectile interval owner changed")
    interval = owners[0].find("ReHitInterval")
    if interval is None or interval.attrib != {"type": "uint32", "value": "0.14"} or len(interval):
        raise ValueError("Proven projectile interval field changed")
    interval.set("type", "float")
    if counts is not None:
        counts["native_projectile_interval_float"] += 1
