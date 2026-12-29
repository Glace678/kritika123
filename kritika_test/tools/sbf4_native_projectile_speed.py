# 【模块职责】恢复已由实际原生固定弹体前缀证明的原始空白速度零值。
# 【上下游】编译和独立回读共同解析的临时 XML；仅精确已证明的整文件。
# 【不变量】按完整原始SHA及原owner字段锁定；普通空白数值仍须严格拒收。
# 【复核】实际原生结构、显式模型/时间/形状/动作及同动作组不同明确速度值对照。
from hashlib import sha256


PROVEN_SPEED_ZERO = {
    "f3ecefa9b583ef9676ef94b89643cc62eb65e6057f2f7dd8b108e9c03a3ce092": ('ItemBlusSpringProjectile', 21),
    "f1084a0d3ad27f2bc7b744df2c86faa290b7e7569b34ec2088c7a34ea3b9b48a": ('ItemSoulProjectile', 2),
}


def restore_native_projectile_speed(root, raw, counts):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    proven = PROVEN_SPEED_ZERO.get(sha256(raw).hexdigest())
    if proven is None:
        return
    name, expected = proven
    projectiles = root.find("Projectile")
    if projectiles is None or projectiles.get("type") != "array":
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
