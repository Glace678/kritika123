# 【模块职责】保留已由原始 SkillList 静态记录独立证明的狭义技能索敌距离数值。
# 【上下游】编译与独立回读的原始瞬时 XML 树；只补已验证的七个原始完整文件。
# 【不变量】完整原始 SHA-256 锁定每个 owner；不可将 (0.0.0) 当作合法一般向量词法。
# 【修改指南】新增文件必须逐一匹配原生技能/职业、邻接枚举/脚本/角度和同职业两种已声明距离。
from hashlib import sha256


# 237 exact original float2 fields, each native 0000000000000000. Counted
# markers, original script and angle locate most fields. Ataraxia uses the
# exact action/prerequisite prefix and two-flag gap controlled by 294 rows.
# Same-owner typed distances corroborate both layouts. The last three MagicGunner
# owners use their unique counted prerequisite +118 and first CENTER_POINT -60;
# matched exact surrounding bytes and 18 same-class nonzero distance controls.
PROVEN_DISTANCE_RANGES = {
    "7474339a61c400bb3198572423117f715e4b2483016b87c9676bbdfd496cea24": ('F_Lolita', 42),
    "735a8c8b2d55550fed1373e88c4e211556758e3032503297b7c2e475282cd2a0": ('F_SCYTHE', 26),
    "60e24ee6ca12debc9f2b931e1dbdf25d752aa4a3c7799ace621f3292fc711093": ('F_Warrior', 27),
    "4e48ca589eaf40c8499f57bcca8b4009db50947130269e51452ed98b30e9a6de": ('MagicGunner', 38),
    "58629ebd4283add3f28068f881b8469fda1680071d7c33c4c1c8606f8b14b1cd": ('Monk', 26),
    "1d6032924f40ede901dd2e05fe95620e1032702fd3af7117e85ec1014e39ea72": ('Thief', 40),
    "a775240d7194c28be8d349dcb30d5e2e69b9a3aebb96e67333cf8b46049cdf5f": ('Warrior', 38),
}


def restore_native_skill_distance(root, raw, counts):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    skills = root.find("Skills")
    if skills is None or skills.get("type") != "array":
        return
    rule = PROVEN_DISTANCE_RANGES.get(sha256(raw).hexdigest())
    if rule is None:
        return
    name, expected = rule
    targets = []
    for owner in skills.findall("item"):
        if owner.get("type") != "Apple::Sdb::Skill":
            continue
        field = owner.find("AutoTargetDistanceRange")
        if field is not None and field.get("value") == "(0.0.0)":
            if field.attrib != {"type": "float2", "value": "(0.0.0)"} or len(field):
                raise ValueError("Proven skill distance no longer matches: " + name)
            targets.append(field)
    if len(targets) != expected:
        raise ValueError("Proven native skill distance count differs: " + name)
    for field in targets:
        field.set("value", "(0, 0)")
    if counts is not None:
        counts["native_skill_autotarget_distance_zero"] += expected
