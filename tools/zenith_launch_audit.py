# 【模块职责】从技能/XML、提示表、动作字典和弹体归档独立重建三项基础段及对照组，不借用服务端的预期值。
# 【上游入口与下游输出】zenith_blessing_audit 调用。只报告倍率、时间和计数，不导出模型路径、动画数据或原始二进制。
# 【线程模型与不变量】单进程只读关闭的原始表。只校对已识别形状，不把档案的起手和数值误充为 XML 同版本。
# 【安全修改指南（供人类与轻量 AI 阅读）】关联技能不等于本次发射；不要把有条件的附加弹、推挤弹或未证实的连段计入。
import math
import re
import struct

from zenith_crest_audit import only, parse, value
from zenith_skill_archive import Cursor, closed_table, record, require, signed_key


SHAPES = (
    ("HandShot", "Warrior", "WARRIOR", ("HandShot_FistExplosion_Imprinting_Set0103",)),
    ("MoltenCore", "Warrior", "WARRIOR", ("MoltenCore_FireAura_Imprinting_Set_0203",)),
    ("StarRush", "F_Lolita", "F_LOLITA_00", (
        "StarRush_Imprinting", "StarRush_Imprinting_AfterShock",
        "StarRush_Ataraxia_Imprinting", "StarRush_Ataraxia_Imprinting_AfterShock",
    )),
)


def payload(folder, table, name):
    require(table in {"ActionList", "ProjectileList", "SkillList"}, "not a static skill table")
    with closed_table(folder / (table + ".db")) as db:
        sql = f"SELECT substr(SerializedBinary,1,65537) FROM {table} WHERE Hash=?"
        rows = db.execute(sql, (signed_key(name),)).fetchmany(2)
    require(len(rows) == 1 and len(rows[0][0]) % 1024 == 0, "nonunique or incomplete row")
    return rows[0][0]


def narrow(reader):
    size = reader.integer()
    require(1 <= size <= 512, "parameter size")
    text = reader.take(size)
    require(text[-1:] == b"\0" and all(32 <= n <= 126 for n in text[:-1]), "narrow string")
    return text[:-1].decode("ascii")


def state(reader):
    name = narrow(reader)
    start, end, flags, count = struct.unpack("<ffBI", reader.take(13))
    require(flags == 1 and count <= 64 and math.isfinite(start) and math.isfinite(end), "bad state")
    pairs = [(narrow(reader), narrow(reader)) for n in range(count)]
    require(len(dict(pairs)) == count and all(key for key, ignored in pairs), "state key")
    return name, start, end, dict(pairs)


def launches(raw, skill):
    row = Cursor(raw)
    require(row.string() == skill and row.string() == "ALL" and row.string() == "ATTACK_SPEED", "actor")
    start = struct.pack("<I", 6) + "Stand\0".encode("utf-16-le") + struct.pack("<II", 0, 100)
    require(raw.count(start, row.offset) == 1, "transition")
    row.offset = raw.index(start, row.offset) + len(start)
    count = row.integer()
    require(0 < count <= 128, "state count")
    standard = {}
    conditional = 0
    for _unused in range(count):
        kind, at, until, fields = state(row)
        if kind == "CreateProjectileHasBuff":
            conditional += 1
        elif kind == "CreateProjectile":
            key = fields["ProjectileId"]
            require(key and key not in standard and until == -1, "duplicate or timed shot")
            require(abs(at - float(fields["StartTime"])) < 1e-6, "different clocks")
            require(0 <= at <= float(fields["ActionPlayTime"]), "clock")
            standard[key] = round(at, 6)
        else:
            require("Projectile" not in kind and "ProjectileId" not in fields, "unrecognized shot")
    require(skill in standard, "missing direct fire")
    return standard, conditional


def shot(folder, name, references):
    row = Cursor(payload(folder, "ProjectileList", name))
    require(row.string() == name and row.string() == "ATTACK", "wrong projectile")
    pattern = rb"(?=\x00{12}(.{4})\xff{12}\x00{4})"
    found = list(re.compile(pattern, re.DOTALL).finditer(row.raw, row.offset))
    require(len(found) == 1, "ambiguous reserved block")
    row.offset = found[0].start(1)
    percent = row.integer()
    require(row.take(16) == b"\xff" * 12 + b"\0" * 4, "reserved columns")
    count = row.integer()
    require(count == len(references) and [row.string() for unused in range(count)] == references, "skill refs")
    return percent


def item(path, tag, skill):
    matches = [x for x in parse(path).findall(tag + "/item") if value(x, "Id") == skill]
    require(len(matches) == 1, "skill definition")
    return matches[0]


def profile(base, folder, skill, job, group, variants):
    node = item(base / (job + ".xml"), "Skills", skill)
    require(value(node, "ActionListInfo/StartActionId") == skill, "XML base start")
    count = int(value(node, "SkillDetailInfo/AttackNum"))
    unit = float(value(node, "SkillDetailInfo/AttackPowerRate")) / 100
    hints = item(base / "SkillTooltip" / (job + ".xml"), "SkillTooltips", skill)
    source = only(hints, "CreateProjectiles/item")
    require(value(source, "SkillId") == skill and value(source, "SkillLevelRange") == "(-1, -1)", "level")
    base_shots = [value(x, "Id") for x in source.findall("OverrideInfos/item")
                  if x.find("IgnoreTotalAttackPowerRate") is None]
    require(base_shots == [skill], "ambiguous tooltip")
    key, kind, entry = record(signed_key(skill), payload(folder, "SkillList", skill))
    require(key == skill and kind == "ACTIVE" and skill in entry.skill.actions, "not an available action")
    direct, conditional = launches(payload(folder, "ActionList", group + skill), skill)
    require(shot(folder, skill, []) == 100, "base multiplier")
    for name in set(direct) - {skill}:
        require(shot(folder, name, []) == 0, "additional impact")
    rates = [shot(folder, variant, [skill]) for variant in variants]
    require(len(rates) == count and all(0 < rate < 10000 for rate in rates), "conditional fixture")
    return dict(base=[unit] * count, legacy=[unit * (r / 100) for r in rates],
                direct_seconds=direct[skill], extra_zero=len(direct) - 1, conditional=conditional,
                archive_starts_at_xml_action=entry.skill.start == skill)


def certified(resources):
    folder = resources / "Common/Database/Sdb"
    if not folder.exists():
        folder = resources.parent / "kritika_test/resource/Common/Database/Sdb"
    result = {}
    for spec in SHAPES:
        result[spec[0]] = profile(resources / "Common/Database/Skill", folder, *spec)
    return result


def validate(numbers, individual, solo):
    actual = []
    prior = []
    for name, _job, _group, _variants in SHAPES:
        plan = individual[name]
        actual.extend(plan["base"] if solo else plan["legacy"])
        prior.extend(plan["legacy"])
    require(numbers == actual + prior + [7], "wrong base, conditional variants or scope check")
