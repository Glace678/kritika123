# 【模块职责】独立读取领域原表、四组有方向的进入/离开规则和属性引用；与公开的 XML 表逐行对照。
# 【上游入口与下游输出】输入关闭的静态 SDB 与随包 XML，只输出汇总、类型化摘要与两种天使增益的证据。
# 【线程模型与不变量】只读且不访问存档；不同版本、未识别的 XML 子元素、缺失引用不得默认为相同。
# 【安全修改指南（供人类与轻量 AI 阅读）】冷却、增益持续、领域持续是三个时钟；此预检不宣称房间已实际施加效果。
"""Cross-check the closed native floor archive without launching or modifying a game."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
from zenith_effect_archive import closed_table, require, Row, table

PHASES = ("AddOnEnter", "AddOnEscape", "RemoveOnEnter", "RemoveOnEscape")
PETS = ("Pet_Skill_BabyAngel_01_Buff", "Pet_Skill_GuardianAngel_01_Buff")
PINS = {
    "BuffFloorInfo.db": "9c75ed3d27c4d0221d5fe96c8dadda1ff36aa5d2833c617cacf408c324016a3a",
    "BuffList.db": "75deb44e472150f8369a35bbecc602dc463398659598bb5ba9d1fbcdf7564cb1",
    "StatusDeltaInfo.db": "3407a44ed4720b724b408d23b0156651d2606d14951872e6f103923497b1235c",
    "BuffFloorInfo.xml": "07652024512aba359eeb1358237b50bfd9fdcc9ce5701abb298fc45045dae1cc",
}


def validate(path):
    require(path == path.resolve() and path.is_file() and path.stat().st_size <= 32 << 20, "static source path")
    with path.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == PINS[path.name], "static source changed")


def native_grant(row):
    name = row.wide()
    rank, = row.read("I")
    require(name.strip() and 1 <= rank <= 65535, "floor buff reference")
    return name, rank


def native_target(row):
    scope = tuple(row.wide() for _ in range(4))
    check, = row.read("B")
    phases = {}
    for tag in PHASES:
        phases[tag] = tuple(native_grant(row) for _ in row.times(128))
    return scope + (bool(check),), phases


def archive(path):
    digest = hashlib.sha256()
    floors = {}
    total = used = targets = 0
    previous = -(1 << 31) - 1
    query = "SELECT Hash,typeof(SerializedBinary),length(SerializedBinary),substr(SerializedBinary,1,65537)"
    with closed_table(path) as db:
        for key, kind, size, body in db.execute(query + " FROM BuffFloorInfo ORDER BY Hash"):
            require(previous < key < 1 << 31 and kind == "blob" and size == len(body), "static floor row")
            previous = key
            row = Row(key, body)
            rules = tuple(native_target(row) for _ in row.times(32))
            visual = row.wide()
            row.read("iiiii")  # Preserve opaque 32-bit suffix words in the digest without naming their semantics.
            require(row.name not in floors, "duplicate floor")
            floors[row.name] = (rules, visual)
            used += row.record(digest)
            total += size
            targets += len(rules)
    require(floors, "empty floor table")
    return floors, dict(floors=len(floors), targets=targets, bytes=total, used=used, sha256=digest.hexdigest())


def value(node, tag, default=None):
    found = node.findall(tag)
    require(len(found) <= 1, "duplicate " + tag)
    if not found:
        require(default is not None, "missing " + tag)
        return default
    return found[0].attrib["value"]


def contents(node, names, repeated=()):
    children = Counter(child.tag for child in node)
    require(children.keys() <= set(names), "unrecognized XML field")
    require(all(count == 1 or key in repeated for key, count in children.items()), "duplicate XML child")


def xml_grants(node, tag):
    wrapper = node.find(tag)
    if wrapper is None:
        return ()
    contents(wrapper, ("item",), ("item",))
    grants = []
    for entry in wrapper:
        contents(entry, ("Id", "Level"))
        grants.append((value(entry, "Id"), int(value(entry, "Level"))))
    return tuple(grants)


def xml_target(node):
    scope_names = ("TargetTeamType", "TargetObjectType", "TargetStatusCondition")
    contents(node, PHASES + scope_names)
    team = value(node, scope_names[0])
    target = value(node, scope_names[1])
    condition = node.find(scope_names[2])
    info = ("", "", False)
    if condition is not None:
        contents(condition, ("StatusId", "StatusValue", "ConditionCheckType"))
        flag = value(condition, "ConditionCheckType")
        require(flag in ("true", "false"), "unknown condition flag")
        info = (value(condition, "StatusId"), value(condition, "StatusValue"), flag == "true")
    return (team, target, *info), {tag: xml_grants(node, tag) for tag in PHASES}


def compare_xml(path, floors):
    items = ET.parse(path).findall("BuffFloorInfos/item")
    names = Counter(value(node, "Id") for node in items)
    result = Counter()
    for node in items:
        name = value(node, "Id")
        if names[name] != 1 or name not in floors:
            result["missing_or_ambiguous"] += 1
            continue
        try:
            contents(node, ("Id", "EffectPath", "TargetEffects"))
            groups = node.findall("TargetEffects/item")
            decoded = (tuple(xml_target(entry) for entry in groups), value(node, "EffectPath", ""))
        except (ValueError, TypeError, KeyError):
            result["unrecognized_xml_layout"] += 1
            continue
        if floors[name] == decoded:
            result["equal_observed_fields"] += 1
        else:
            result["different_observed_fields"] += 1
    require(sum(result.values()) == len(items), "XML coverage")
    return dict(rows=len(items), unique=len(names), native_only=len(floors.keys() - names.keys()),
                counts=dict(result))


def missing_ranks(grants, buffs, unresolved):
    missing = 0
    for name, rank in grants:
        if name not in buffs:
            unresolved[name] += 1
        elif rank not in buffs[name][1]:
            missing += 1
    return missing


def reference_stats(floors, buffs):
    phases = Counter()
    filters = Counter()
    unresolved = Counter()
    ranks = 0
    for rules, _visual in floors.values():
        for scope, groups in rules:
            filters[scope[0]] += 1
            for tag, grants in groups.items():
                phases[tag] += len(grants)
                ranks += missing_ranks(grants, buffs, unresolved)
    return dict(phases=dict(phases), teams=dict(filters), missing_buff_references=sum(unresolved.values()),
                distinct_missing_buffs=len(unresolved), missing_level_references=ranks)


def pet_trace(floors, buffs, deltas, name):
    rules, _visual = floors[name]
    require(len(rules) == 1, "unexpected pet target count")
    scope, phases = rules[0]
    require(scope == ("ALL", "PLAYER", "", "", False), "pet target rule")
    require(phases["AddOnEnter"] == phases["RemoveOnEscape"] == ((name, 1),), "pet buff transitions")
    require(not phases["AddOnEscape"] and not phases["RemoveOnEnter"], "unexpected reversed transition")
    profile, levels = buffs[name]
    chance, duration, _params, _action = levels[1]
    kind, delta_scope, tags, numbers = deltas[profile["StatusDeltaInfoId"]]
    require(kind == "ADD" and not tags, "uninterpreted pet delta")
    return dict(level=1, target_kind=scope[1], target_team=scope[0], chance=chance, buff_seconds=duration,
                delta_scope=delta_scope, numeric_delta=numbers, floor_lifetime_proven=False)


def run(folder, xml):
    files = [folder / name for name in ("BuffFloorInfo.db", "BuffList.db", "StatusDeltaInfo.db")]
    for path in (*files, xml):
        validate(path)
    floors, identity = archive(files[0])
    buffs, _, _ = table(folder, "BuffList")
    deltas, _, _ = table(folder, "StatusDeltaInfo")
    xml_report = compare_xml(xml, floors)
    return dict(native=identity, xml=xml_report, links=reference_stats(floors, buffs),
                pets={name: pet_trace(floors, buffs, deltas, name) for name in PETS},
                gameplay_verified=False, complete_gv81=False)


def main():
    app = argparse.ArgumentParser(description=__doc__)
    app.add_argument("--folder", required=True, type=Path)
    app.add_argument("--xml", required=True, type=Path)
    app.add_argument("--require-xml-parity", action="store_true")
    args = app.parse_args()
    result = run(args.folder.absolute(), args.xml.absolute())
    print(json.dumps(result, sort_keys=True, indent=2))
    same = result["xml"]["counts"].get("equal_observed_fields", 0)
    if args.require_xml_parity and (same != result["xml"]["rows"] or result["xml"]["native_only"]):
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
