# 【模块职责】以实际可施法列表为起点，独立比对静态库、XML、归档数值与逐职业动作覆盖。
# 【上游入口与下游输出】输入隔离种子、静态资源及 Java 观测表；输出汇总和冲突指纹，不带账户或素材。
# 【线程模型与不变量】单进程只读；资源冲突只计入差异，不拿任一侧覆盖另一侧，也不开启未知技能。
# 【安全修改指南（供人类与轻量 AI 阅读）】exit 3 表示跨源未对齐；不得用 XML 自洽代替运行时施法、取消帧或 DPS。
"""Cross-check SkillCast without treating a header as a live client's level policy."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from zenith_crest_audit import parse, only, value
from zenith_skill_archive import (
    ActionLookup, DETAIL_FIELDS, Skill, catalog, closed_table, hash_id, require,
)


def key(name):
    return hashlib.sha256(name.encode("utf-8")).hexdigest()


def fingerprint(names):
    return key("\n".join(sorted(names)))


def text(node, field):
    matches = node.findall(field)
    require(len(matches) <= 1, "duplicate optional attribute")
    if not matches:
        return ""
    return matches[0].get("value", "")


def numbers(values):
    result = tuple(float(item) for item in values)
    require(all(math.isfinite(item) for item in result), "nonfinite XML")
    return result


def manifest(folder):
    sources = only(parse(folder / "SkillList.xml"), "SkillList")
    files = set()
    for item in sources:
        path = item.get("value", "")
        require(item.tag == "item" and item.get("type") == "resource", "skill entry")
        require(path.startswith("/Database/Skill/") and path.endswith(".xml"), "resource form")
        relative = path.removeprefix("/Database/")
        source = folder / relative
        require(source.resolve() == source.absolute() and ".." not in source.parts, "invalid location")
        require(source not in files, "duplicate skill source")
        files.add(source)
        yield relative, source


def xml_skills(folder):
    found = {}
    types = {}
    files = 0
    for relative, source in manifest(folder):
        files += 1
        for item in only(parse(source), "Skills").findall("item"):
            kind = text(item, "SkillType")
            name = text(item, "Id")
            if name and kind:
                require(name not in types, "duplicate XML skill")
                types[name] = kind
            if kind != "ACTIVE":
                continue
            require(name, "missing active skill")
            fields = only(item, "SkillDetailInfo")
            detail = numbers(value(fields, field) for field in DETAIL_FIELDS)
            actions = only(item, "ActionListInfo")
            start = value(actions, "StartActionId")
            sequence = tuple(row.attrib["value"] for row in only(actions, "ActionIdList").findall("item"))
            skill = Skill(name, value(item, "Name"), detail, start, sequence)
            costs = numbers([value(fields, "ConsumeNp")])[0]
            attrs = text(item, "ElementalAttribute").upper(), text(item, "PhysicalAttribute").upper()
            found[name] = (skill, relative, attrs, costs)
    require(files and found, "empty source set")
    return found, types, files


def static_check(db, xml):
    fields = ",".join("SkillDetailInfo_" + field for field in DETAIL_FIELDS)
    query = """
        SELECT Id,Name,src_file,ElementalAttribute,PhysicalAttribute,SkillDetailInfo_ConsumeNp,
          ActionListInfo_StartActionId,ActionListInfo_ActionIdList,
    """ + fields + " FROM Skill WHERE SkillType = 'ACTIVE'"
    seen = set()
    for name, title, source, element, physical, np, start, sequence, *detail in db.execute(query):
        require(name in xml and name not in seen, "static skill identity")
        seen.add(name)
        actions = tuple(sequence.split("|")) if sequence else ()
        skill = Skill(name, title, numbers(detail), start, actions)
        attrs = (element or "").upper(), (physical or "").upper()
        require(xml[name] == (skill, source, attrs, float(np)), "static projection: " + key(name))
    require(seen == xml.keys(), "missing static declarations")


def class_rows(db):
    query = """
        SELECT cs.class_type, c.ClassType, c.Id, c.ActionListId, s.Id, cs.source
        FROM class_skill cs JOIN ClassInfo c ON c.Id = cs.class_code
        JOIN Skill s ON s.Id = cs.skill_id WHERE s.SkillType = 'ACTIVE'
        ORDER BY c.Id, s.Id, cs.source
    """
    rows = list(db.execute(query))
    total = db.execute("""
        SELECT count(*) FROM class_skill cs JOIN Skill s ON cs.skill_id = s.Id WHERE s.SkillType='ACTIVE'
    """).fetchone()[0]
    require(len(rows) == total and rows, "unbound class rows")
    unique = set()
    for number, klass, code, group, skill, kind in rows:
        require(float(number) == int(klass) and code and group and kind, "class binding")
        unique.add((int(klass), group, skill))
    return total, sorted(unique)


def runtime(file, xml):
    expected = {}
    costs = set()
    above_limit = {}
    noncontact = set()
    for name, (skill, _source, attributes, np) in xml.items():
        max_level, minimum, mana, cooldown, power, growth, hits = skill.detail
        require(max_level.is_integer() and hits.is_integer() and hits >= 0 and power >= 0, "shape")
        if hits == 0 or power == 0:
            noncontact.add(name)
            continue
        # A definition above the existing window cap is a real open discrepancy.
        # Never rewrite a 290-segment cast as a shorter successful cast.
        if hits > 256:
            above_limit[key(name)] = int(hits)
            continue
        last = (power + (max_level - 1) * growth) / 100
        expected[name] = (hash_id(name), max_level, hits, power, growth, mana, cooldown, *attributes, last)
        if np > 0:
            costs.add(name)
    known = {}
    for line in file.read_text("utf-8").splitlines():
        name, code, count, hits, power, growth, mana, cooldown, element, physical, last = line.split("\t")
        require(name not in known, "duplicate Java record")
        fields = numbers([count, hits, power, growth, mana, cooldown])
        known[name] = (int(code), *fields, element, physical, float(last))
    require(known == expected, "production SkillCast projection differs")
    require(len(noncontact) + len(known) + len(above_limit) == len(xml), "partition")
    return set(known), costs, len(noncontact), above_limit


def compare(detail, serialized):
    changed = []
    for name, left, right in zip(DETAIL_FIELDS, detail, serialized, strict=True):
        if name in {"ConsumeMp", "Cooldown"}:
            left = struct.unpack("<f", struct.pack("<f", left))[0]
        if left != right:
            changed.append(name)
    return tuple(changed)


def override_flags(entry):
    base = entry.skill.detail
    flags = set()
    for level in entry.levels:
        if level[0] > base[0]:
            flags.add("level_above_header_max")
        expected = base[4] + (level[0] - 1) * base[5]
        if level[4] >= 0 and level[4] != expected:
            flags.add("nonlinear_or_override_rate")
    return flags


def cross_source(xml, types, binary):
    missing = set(xml) - set(binary)
    extras = set(binary) - set(xml)
    comparisons = {}
    changes = Counter()
    levels = Counter()
    for name in sorted(xml.keys() & binary.keys()):
        skill = xml[name][0]
        projected = binary[name].skill
        require(skill.title == projected.title, "title mismatch")
        fields = compare(skill.detail, projected.detail)
        levels.update(override_flags(binary[name]))
        changes.update(fields)
        changed = list(fields)
        if skill.start != projected.start:
            changed.append("start")
        if skill.actions != projected.actions:
            changed.append("actions")
        comparisons[name] = tuple(changed)
    report = {
        "shared": len(comparisons),
        "missing_from_binary": sorted(key(name) for name in missing),
        "extra_binary_active": {key(name): types.get(name, "missing") for name in sorted(extras)},
        "differences": {field: changes[field] for field in DETAIL_FIELDS},
        "all_seven_equal": sum(not set(fields).intersection(DETAIL_FIELDS) for fields in comparisons.values()),
        "same_start": sum("start" not in fields for fields in comparisons.values()),
        "same_actions": sum("actions" not in fields for fields in comparisons.values()),
        "same_header_and_actions": sum(not fields for fields in comparisons.values()),
        "level_diagnostics_on_common_ids": dict(levels),
        "difference_digest": fingerprint(name + ":" + ",".join(fields) for name, fields in comparisons.items()),
    }
    return report, comparisons

def check_skill_actions(lookup, group, skill, kind, row):
    start = lookup.resolves(group, skill.start)
    row[kind + "_starts_bound"] += int(start)
    row[kind + "_references"] += len(skill.actions)
    row[kind + "_references_bound"] += sum(lookup.resolves(group, item) for item in skill.actions)
    return start


def class_coverage(folder, edges, xml, binary, known, comparisons):
    counts = Counter()
    by_class = defaultdict(Counter)
    unresolved = set()
    with closed_table(folder / "ActionList.db") as db:
        lookup = ActionLookup(db)
        for number, group, name in edges:
            row = Counter(links=1, contacts=int(name in known))
            row["same_header_and_actions"] += int(name in comparisons and not comparisons[name])
            if not check_skill_actions(lookup, group, xml[name][0], "xml", row):
                unresolved.add(f"{number}:xml:{name}")
            if name in binary and not check_skill_actions(lookup, group, binary[name].skill, "archive", row):
                unresolved.add(f"{number}:archive:{name}")
            by_class[number].update(row)
            counts.update(row)
    return {
        "classes": len(by_class), "total": dict(counts),
        "by_class": {str(k): dict(v) for k, v in by_class.items()},
        "missing_start_digest": fingerprint(unresolved),
        "unique_action_lookups": len(lookup.found),
        "unique_action_hits": sum(lookup.found.values()),
        "class_inheritance_or_shared_actions_inferred": False,
    }


def inspect(resources, seed, observed):
    folder = resources / "Common" / "Database"
    archive = folder / "Sdb"
    if not archive.exists():
        archive = resources.parent / "kritika_test" / "resource" / "Common" / "Database" / "Sdb"
    xml, types, files = xml_skills(folder)
    with closed_table(seed) as database:
        static_check(database, xml)
        total, edges = class_rows(database)
    known, costs, noncontact, unsupported = runtime(observed, xml)
    kinds, binary = catalog(archive)
    findings, changes = cross_source(xml, types, binary)
    coverage = class_coverage(archive, edges, xml, binary, known, changes)
    matched = findings["same_header_and_actions"]
    exact = matched == len(xml) == len(binary)
    return {
        "manifest_files": files, "active_xml_static_equal": len(xml),
        "java_contacts": len(known), "no_direct_contact": noncontact,
        "above_current_window_limit": unsupported,
        "unverified_np_costs_in_contact_directory": len(costs),
        "java_directory_digest": hashlib.sha256(observed.read_bytes()).hexdigest(),
        "class_skill_rows": total, "coverage": coverage,
        "archive_kinds": dict(Counter(kinds.values())),
        "archive_level_rows": sum(len(item.levels) for item in binary.values()),
        "archive_action_rows": sum(len(item.skill.actions) for item in binary.values()),
        "archive_active_prefix_bytes": sum(item.consumed for item in binary.values()),
        "archive_active_unknown_tail_bytes": sum(item.tail for item in binary.values()),
        "cross_source": findings,
        "matching_default_fields_and_actions": exact,
        "native_skill_parity": False, "dps_or_gameplay_proven": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--static-seed", type=Path, required=True, help="closed, empty-player static copy")
    parser.add_argument("--observed", type=Path, required=True, help="ZenithSkillCatalogRegression TSV")
    args = parser.parse_args()
    result = inspect(args.resources, args.static_seed, args.observed)
    print(json.dumps(result, indent=2, sort_keys=True))
    if not result["matching_default_fields_and_actions"]:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
