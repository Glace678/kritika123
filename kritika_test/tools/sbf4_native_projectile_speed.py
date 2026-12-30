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
    scales = PROVEN_SCALE_CLOSINGS.get(source_hash)
    if scales is not None:
        restore_native_projectile_scale_closings(projectiles, scales, counts)
        return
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


# The native fixed float3 prefix agrees with these lexical triplets; only their
# closing parenthesis is absent. Each correction is pinned to exact original bytes.
# Each group also has at least two independently different typed native scales.
PROVEN_SCALE_CLOSINGS = {
    # Three exact native rows plus 36 distinct, typed controls in this source.
    # The separate ambiguous decimal-comma Scale in this file is NOT repaired.
    "15537da675c89715c511e9ce6d5d3bba0a6e4eef6753610f20becd20ee09e6ef": {
        "Rg08_St07_Summonner_Fog": "(20, 20, 20",
        "RgRd01_Smog": "(9, 1.7, 9",
        "RgRd01_Smog_Screen": "(9, 1.7, 9",
    },
    "e7e5c6a2214e43d9a0f4f423b7d8a7e7afca178bf3760d6aa2b45d90d35db36f": {
        "MegurangBoss_Atk05b": "(20, 20, 20",
    },
    "baaffab6dd22576734a56971f842f94c2ded08ab889526589c0f204c5e3ee804": {
        "RgSp02_InQBoss_Atk04_Mark": "(8.2,3.2,8.2",
    },
    "03ebda6187615f4614c809939df8a364f9e136da5eade8a37ddb112893f9a95a": {
        "ChangeShield_PageAtk03_Explosive2": "(1.5,1.5,1.5",
    },
    "a5cb44d19e2720420eb80b9f39ea85fc3c4a6ee35fd40359c329bad956f633f2": {
        "Xamel_Atk09_Mark": "(17, 0.1, 17",
        "Xamel_Atk09_Smog": "(9, 1.7, 9",
    },
    "c805b4706187effadb580a64cb7c9396a16344cd021838d8dca87f9cfdd2d4e3": {
        "Monktutorial_Projectile_Fog": "(8, 0.3, 8",
    },
    "6b54baa8b1c9cf26349933a745c8432c5d79d66e608488c0f55fb474997f29e4": {
        "RgSp_TreasureBox_Fog": "(1.0, 1.0, 1.0",
    },
    "4accc8932765c973c8808b96367dcc6c7d36f2689007f1c237bf8c58984e04d4": {
        "InQBoss_Atk04_Mark": "(8.2,3.2,8.2",
    },
    "fa03f6ecd5ac9ecdef1bfcd7e0439320f19f75b0b06aacf41cc2da2faf616483": {
        "Hastati_Atk11": "(4.3, 2.3, 4.3",
        "Hastati_Atk11_Spin": "(4.3, 2.3, 4.3",
    },
}

def restore_native_projectile_scale_closings(projectiles, scales, counts):
    targets = {}
    for owner in projectiles.findall("item"):
        identity = owner.find("Id")
        if owner.get("type") != "Apple::Sdb::Projectile" or identity is None:
            continue
        name = identity.get("value")
        if name not in scales:
            continue
        scale = owner.find("Scale")
        if name in targets or scale is None or len(scale) or scale.attrib != {
            "type": "float3", "value": scales[name],
        }:
            raise ValueError("Proven projectile scale field changed: " + name)
        targets[name] = scale
    if targets.keys() != scales.keys():
        raise ValueError("Proven projectile scale count changed")
    for name, field in targets.items():
        field.set("value", scales[name] + ")")
    if counts is not None:
        counts["native_projectile_scale_closing_delimiter"] += len(targets)
