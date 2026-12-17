# 【模块职责】独立检查服务记录中的付费施法时间、属性变化、两种伤害及原版对照。
# 【上游入口与下游输出】读取客户端技能、祝福、属性 XML 和动作库，复核 0x221A 与 0xE776 观测摘要。
# 【线程模型与不变量】只读本地配置，按 SDBM 键读取单个动作；不把账户、数据库或 BLOB 写入结果。
# 【安全修改指南（供人类与轻量 AI 阅读）】不得放宽时钟和同房对照；独立核验不代表实机动画或角色登录。
"""Cross-check the narrow PvE blessing fixture independently of server runtime classes."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sqlite3
import struct
import sys
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parent))
from zenith_crest_audit import parse, only, value
from zenith_launch_audit import certified, validate

FIRE = "ElementalEnchantFireLevel"
CRIT = "CriticalDamageRatePlusToMonster"


def require(ok, detail):
    if not ok:
        raise ValueError("blessing audit: " + detail)


def named(root, source, group, key):
    rows = parse(root / source).findall(group + "/item")
    matches = [row for row in rows if value(row, "Id") == key]
    require(len(matches) == 1, "ambiguous or missing " + key)
    return matches[0]


def wide(text):
    raw = (text + "\0").encode("utf-16-le")
    return struct.pack("<I", len(raw) // 2) + raw


def sdbm(text):
    result = 0
    for letter in text:
        result = (result * 65599 + ord(letter)) & 0xFFFFFFFF
    return int.from_bytes(result.to_bytes(4, "little"), "little", signed=True)


def action_edge(resources, action, buff):
    folder = resources / "Common" / "Database" / "Sdb"
    if not folder.exists():
        folder = resources.parent / "kritika_test" / "resource" / "Common" / "Database" / "Sdb"
    file = folder / "ActionList.db"
    require(file.is_file() and not file.is_symlink(), "missing action database")
    uri = file.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        query = "SELECT SerializedBinary FROM ActionList WHERE Hash=? AND length(SerializedBinary)<=65536"
        result = db.execute(query, (sdbm("WARRIOR" + action),)).fetchmany(2)
    require(len(result) == 1, "ambiguous action")
    payload = result[0][0]
    require(payload.startswith(wide(action) + wide("ALL") + wide("ATTACK_SPEED")), "action header")
    edge = struct.pack("<I", 1) + wide(buff) + wide("AddBuffLevel_1")
    require(payload.count(edge) == 1, "ambiguous grant")
    delay, duration = struct.unpack_from("<ff", payload, payload.index(edge) + len(edge))
    require(0 < delay < 4 and 0 < duration <= 60, "animation schedule")
    return delay, duration


def rules(resources):
    root = resources / "Common" / "Database"
    skill = named(root, "Skill/Warrior.xml", "Skills", "MoltenCore")
    secondary = named(root, "Skill/Warrior.xml", "Skills", "HandShot")
    for role in (skill, secondary):
        require(value(role, "OwnerClassType") == "GIGONGSA", "class mismatch")
        require(value(role, "SkillType") == "ACTIVE" and value(role, "ElementalAttribute") == "FIRE", "strike")
    buff = named(root, "Buff/GigongsaBuff.xml", "Buffs", "Buff_MoltenCore")
    require(value(buff, "BuffType") == "BLESS" and value(buff, "StateId") == "Dummy", "buff")
    require(value(buff, "MaxDuplicationCount") == "1" and value(buff, "RemoveWhenDie") == "true", "stack")
    level = only(buff, "Levels/item")
    require(value(level, "Level") == "1" and float(value(level, "SuccessRate")) == 1, "level")
    action = value(skill, "ActionListInfo/StartActionId")
    delay, duration = action_edge(resources, action, value(buff, "Id"))
    require(duration == float(value(level, "Duration")) and value(level, "OverrideActionId") == action, "edge")
    row = named(root, "StatusDeltaInfo.xml", "StatusDeltaInfo", value(buff, "StatusDeltaInfoId"))
    require(value(row, "StatusDeltaType") == "ADD", "delta kind")
    pairs = [(value(entry, "key"), float(value(entry, "value"))) for entry in row.findall("NumberParams/item")]
    require(len(pairs) == 2 and set(dict(pairs)) == {FIRE, CRIT}, "missing attribute")
    require(all(0 < amount and math.isfinite(amount) for _, amount in pairs), "nonfinite delta")
    mp = float(value(skill, "SkillDetailInfo/ConsumeMp"))
    require(0 < mp < 1 and float(value(skill, "SkillDetailInfo/Cooldown")) > delay + duration, "resource cost")
    return {"mp": mp, "delay_s": delay, "duration_s": duration, "deltas": dict(pairs),
            "launches": certified(resources), "badge_hash": sdbm(value(buff, "Id")) & 0xFFFFFFFF,
            "badge_level": int(value(level, "Level"))}


def clocks(reading, hp, solo):
    first, live, after, arrival, paid, ordinary = reading
    require(all(v == int(v) for v in reading), "integral receipts")
    require(0 < paid < hp and 0 < ordinary < hp, "spell gauge")
    require(all(300_000_000 <= t < 366_000_000 for t in (first, live, after)), "hand window")
    if solo:
        require(2_867_000_000 <= arrival < 3_067_000_000 and paid > ordinary, "late spell window")
    else:
        require(arrival > 3_300_000_000, "legacy clock control")


def badge(text, name, proof, solo):
    fields = text.split("\t")
    require(len(fields) == 4 and fields[0] == name and fields[1].isdecimal(), "icon columns")
    serial = int(fields[1])
    require(0 < serial < 2 ** 32, "player serial")
    if not solo:
        require(fields[2:] == ["-", "-"], "unexpected vanilla icon")
        return None
    raw = bytes.fromhex(fields[2])
    end = bytes.fromhex(fields[3])
    require(len(raw) == 30 and len(end) == 12, "icon layout")
    token, target, source, owner, tag, level, seconds, seed = struct.unpack("<5IHfI", raw)
    subject, prior, projectile = struct.unpack("<3I", end)
    require(target == source == owner == subject == serial, "non-self effect")
    require(token == prior and token > 0 and token != serial and token != 17, "unmatched effect")
    require(tag == proof["badge_hash"] and level == proof["badge_level"], "unverified buff")
    require(math.isfinite(seconds) and 0 < seconds <= proof["duration_s"], "remaining lifetime")
    require(projectile == 0, "bound projectile on self effect")
    return {"actor": serial, "id": token, "tag": tag, "level": level, "seconds": seconds, "seed": seed}


def checked_lines(lines, proof, solo):
    names = ["before", "mana", "live", "after", "hits", "clock", "controls", "launch"]
    columns = [5, 4, 5, 5, 5, 7, 3, 14]
    require(len(lines) == len(names) + 2, "incomplete trial")
    data = {}
    for row, tag, length in zip(lines, names, columns):
        fields = row.split("\t")
        require(fields[0] == tag and len(fields) == length, "trial row " + tag)
        values = [float(field) for field in fields[1:]]
        require(all(math.isfinite(sample) for sample in values), "nonfinite " + tag)
        data[tag] = values
    validate(data["launch"], proof["launches"], solo)
    data["timer"] = badge(lines[-2], "timer", proof, solo)
    data["native"] = badge(lines[-1], "native", proof, solo)
    before = data["before"]
    start, paid, billed = data["mana"]
    live = data["live"]
    final = data["after"]
    require(start > 0 and paid == start - math.ceil(start * proof["mp"]), "MP spent once")
    require(0 < billed < proof["delay_s"] * 1e9, "activation preceded payment")
    require(data["controls"] == [5, 6 * int(solo)] and before[0] == 0 and before[-1] > 0, "missing controls")
    require(0 < live[0] <= final[0] and final[1:] == before[1:], "expired panel, power or clock")
    require(live[0] + 1000 >= proof["delay_s"] * 1e9, "activation too early for nominal clock")
    ref, first, last, hp = data["hits"]
    clocks(data["clock"], hp, solo)
    require(0 < ref < hp and 0 < first < hp, "no observed monster HP debit")
    require(all(v == int(v) for v in data["hits"]), "hit integer")
    if solo:
        verify_transitions(before, live, final, proof)
        remaining = proof["duration_s"] + proof["delay_s"] - live[0] * 1e-9
        require(data["timer"]["seconds"] + 1e-5 >= remaining, "lifetime truncated at activation")
        require(first > ref and last == ref, "damage increase and return")
    else:
        require(live[1:] == before[1:] and 0 < last < hp and final[0] >= 33e9, "vanilla must not gain stats")
    return data


def verify_transitions(before, live, final, proof):
    for key, index in ((FIRE, 1), (CRIT, 2)):
        expected = before[index] + proof["deltas"][key]
        require(abs(live[index] - expected) < 1e-10, key)
    require(live[3] > before[3], "critical damage unchanged")
    minimum = (proof["delay_s"] + proof["duration_s"]) * 1e9
    require(final[0] + 1000 >= minimum and final[0] < 39e9, "duration or stalled clock")
    require(live[0] < 6e9, "late application")


def negative(lines, ruleset):
    def edit(row, column, number):
        copy = lines.copy()
        cells = copy[row].split("\t")
        cells[column] = number
        copy[row] = "\t".join(cells)
        return copy

    rejects = [
        lines[:-1], lines + [lines[0]], edit(2, 2, "NaN"), edit(1, 2, "0"),
        edit(2, 3, "0"), edit(2, 1, "10"), edit(3, 1, "5000000000"),
        edit(3, 2, "1e8"), edit(4, 2, "0"), edit(4, 3, "-1"), edit(6, 1, "0"),
        edit(5, 1, "299999999"), edit(5, 2, "366000000"), edit(5, 3, "0"),
        edit(5, 4, "2866999999"), edit(5, 4, "3067000000"), edit(5, 5, "1"),
        edit(7, 1, "9.75"), edit(7, 2, "240"), edit(7, 4, "146.7"), edit(7, 7, "13"), edit(7, 13, "6"),
    ]
    source = lines[-1].split("\t")
    rejects.extend([edit(8, 0, "native"), edit(9, 0, "timer"), edit(9, 1, "0"), edit(9, 2, "-"),
                    edit(8, 2, source[2][:-2]), edit(9, 3, source[3][:-2]), edit(8, 3, "00" * 12)])
    for column, offset in ((2, 4), (2, 8), (2, 12), (2, 16), (2, 20), (3, 4), (3, 8)):
        raw = bytearray.fromhex(source[column])
        raw[offset] ^= 1
        rejects.append(edit(9, column, raw.hex()))
    for sample in rejects:
        try:
            checked_lines(sample, ruleset, True)
        except ValueError:
            continue
        raise AssertionError("bad trial accepted")
    return len(rejects)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("resources", "solo", "vanilla"):
        parser.add_argument("--" + name, type=Path, required=True)
    inputs = parser.parse_args()
    source = rules(inputs.resources.resolve(strict=True))
    solo = inputs.solo.read_text(encoding="utf-8").splitlines()
    vanilla = inputs.vanilla.read_text(encoding="utf-8").splitlines()
    result = {
        "scope": "GameHandler in embedded rooms, deterministic solo fire strikes, controlled critical sensitivity",
        "official_game_ui_or_tcp": False,
        "vanilla_hit_model": "original random spread; only HP and status consistency are checked",
        "rules": source,
        "solo": checked_lines(solo, source, True),
        "vanilla": checked_lines(vanilla, source, False),
        "negative_controls": negative(solo, source),
    }
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
