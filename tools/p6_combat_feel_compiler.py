#!/usr/bin/env python3
"""Compile a bounded data-driven solo combat overlay. Source assets stay private and unchanged."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
from p6_action_windows import command_groups, import_projectiles, loose_projectiles, safe_transitions

import combat_feel_overlay as overlay
import combat_feel_install as deploy

val = overlay.val
D = Decimal


def scalar_list(el, path):
    return {n.get("value") for n in el.findall(path) if n.get("value")}


def table(root, path):
    return overlay.XmlSource((root / path).read_bytes()).root


def projectile_graph(database, loose):
    """Read the authoritative SQLite rows first. Loose XML may fill only absent IDs."""
    ids, cap, crash = defaultdict(set), defaultdict(set), defaultdict(set)
    skipped = []
    if database:
        db = sqlite3.connect(database.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            import_projectiles(db, ids, cap, crash)
        finally:
            db.close()
    authoritative_ids = set(ids)
    loose_projectiles(loose, ids, cap, authoritative_ids, skipped)
    if not ids:
        raise ValueError("No native Projectile table; pass --database or a loose Projectile directory")
    durations = {k: max(v) if v and None not in v else None for k, v in cap.items()}
    confirmed = {s for s, flags in crash.items() if flags == {("(-1,-1)", "true")}}
    return ids, confirmed, durations, skipped, len(authoritative_ids)


def skills_at(root):
    result = defaultdict(list)
    for f in sorted((root / "Common/Database/Skill").glob("*.xml")):
        for row in table(root, f.relative_to(root)).findall("Skills/item"):
            if val(row, "SkillType") not in ("ACTIVE", "SPECIAL") or not val(row, "Id"):
                continue
            acts = scalar_list(row, "ActionListInfo/ActionIdList/item")
            acts.add(val(row, "ActionListInfo/StartActionId", ""))
            result[val(row, "Id")].append((row, acts - {""}))
    return result


def classify_skill_record(row, rules, ids, sid, crash, checked):
    if val(row, "IsEscapeSkill") == "true":
        return "EVADE"
    if val(row, "IsAwakeningSkill") == "true" or val(row, "IsDeadlySkill") == "true":
        return "EX" if checked or val(row, "SkillType") == "SPECIAL" else "UNRESOLVED"
    if set(rules["entryStateIds"]) & ids:
        return "GRAB"
    if sid in crash and checked:
        return "CRASH"
    if checked:
        detail = row.find("SkillDetailInfo")
        rate = val(detail, "AttackPowerRate", "") if detail is not None else ""
        count = val(detail, "AttackNum", "") if detail is not None else ""
        tag = "SKILL"
        if rate and count and rate.replace(".", "", 1).isdigit() and count.isdecimal() and int(count) > 0:
            tag = "HEAVY" if D(rate) / int(count) >= D(rules["heavyPerHitPercent"]) else "LIGHT"
    else:
        tag = "UNRESOLVED"
    return tag


def semantics(action_class, actions, skills, pids, crash, rules):
    tags = {}
    tiers = {}
    active = set()
    proof = Counter()
    for sid, rows in skills.items():
        for row, aids in rows:
            own = scalar_list(row, "UsableClassTypeList/item") | {val(row, "OwnerClassType", "")}
            if action_class.upper() not in {c.upper() for c in own}:
                continue
            linked = sorted(aids & actions.keys())
            if not linked:
                continue
            active.update(linked)

            def linked_states():
                result = []
                for aid in linked:
                    for s in actions[aid].findall("States/item"):
                        result.append(s)
                return result

            states = linked_states()
            refs = {
                val(param, "value")
                for s in states
                for param in s.findall("Params/item")
                if val(param, "key") == "ProjectileId"
            }
            checked = {p for p in refs if sid in pids.get(p, ())}
            ids = {val(s, "Id") for s in states}
            tag = classify_skill_record(row, rules, ids, sid, crash, checked)
            tags.setdefault(sid, set()).add(tag)
            tier = {"EX": "Ultimate", "HEAVY": "Heavy", "LIGHT": "Light", "CRASH": "Core"}.get(tag, "Core")
            for aid in linked:
                if aid not in tiers or D(rules["cancelAdvanceByTierSeconds"][tier]) < D(
                    rules["cancelAdvanceByTierSeconds"][tiers[aid]]
                ):
                    tiers[aid] = tier
            proof["linked_skill_records"] += 1
            proof["crosschecked_projectile_references"] += len(checked)
    return tags, active, proof, tiers


def compile_class_actions(source, changes, skills, pids, crash, rules, groups, projectile_end):
    summary = {}
    consensus = defaultdict(set)
    for f in sorted((source / overlay.ACTION).glob("*.xml")):
        rel = f.relative_to(source).as_posix()
        original = f.read_bytes()
        working = changes.get(rel, (original, original))[1]
        doc = overlay.XmlSource(working, True)
        nodes = {val(r, "Id"): r for r in doc.root.findall("Actions/item")}
        tags, active, proof, tiers = semantics(f.stem, nodes, skills, pids, crash, rules)
        for sid, kinds in tags.items():
            consensus[sid].update(kinds)
        edits, skipped_links = safe_transitions(doc, active, tiers, rules, groups, projectile_end)
        if edits:
            updated = doc.finish()
            verify = overlay.XmlSource(updated)
            if overlay.ranges(doc.root) != overlay.ranges(verify.root):
                raise ValueError("Unexpected native interval change: " + f.name)
            changes[rel] = (original, updated)
        summary[f.stem] = {
            "actions": len(nodes),
            "active_actions": len(active),
            "action_edits": len(edits),
            "window_edits": edits,
            "window_skips": skipped_links,
            "skill_semantics": {k: sorted(v) for k, v in sorted(tags.items())},
            "evidence": dict(proof),
        }
    return summary, consensus


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for n in ("actions", "runtime", "out", "tags"):
        p.add_argument("--" + n, type=Path, required=True)
    p.add_argument("--database", type=Path)
    args = p.parse_args()
    config = Path(__file__).resolve().parents[1] / "config"
    rules = json.loads((config / "p6-combat-feel-rules.json").read_text(encoding="utf8"))
    source = args.actions
    changes, report = overlay.build(source, overlay.parse_rules(config / "combat-feel-rules.json"))
    pids, crash, projectile_end, skipped, sqlite_count = projectile_graph(
        args.database, args.runtime / "Common/Database/Projectile"
    )
    skills = skills_at(args.runtime)
    group_rel = "Common/Database/ActionCommandGroup.xml"
    gfile = source / group_rel if (source / group_rel).is_file() else args.runtime / group_rel
    groups = command_groups(overlay.XmlSource(gfile.read_bytes()).root)
    summary, consensus = compile_class_actions(
        source, changes, skills, pids, crash, rules, groups, projectile_end
    )
    report.update(
        preset=rules["preset"],
        classes=summary,
        projectile_ids=len(pids),
        sqlite_projectile_ids=sqlite_count,
        skipped_malformed_projectile_xml=skipped,
        certified_movement_groups={k: [list(v) for v in vs] for k, vs in sorted(groups.items()) if vs},
        action_command_groups_sha256=overlay.sha(gfile.read_bytes()),
    )
    trusted = {
        s: next(iter(t))
        for s, t in consensus.items()
        if len(t) == 1 and next(iter(t)) in ("EX", "GRAB", "CRASH")
    }
    deploy.emit(source, args.out, changes, report)
    args.tags.parent.mkdir(parents=True, exist_ok=True)
    args.tags.write_text(
        "# Generated from verified solo SDB action/skill/projectile joins; not native coefficients.\n"
        + "".join(s + "\t" + t + "\n" for s, t in sorted(trusted.items())),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "classes": len(summary),
                "active_skills": len(consensus),
                "classified_trusted": dict(Counter(trusted.values())),
                "extra_dash_edits": sum(x["action_edits"] for x in summary.values()),
                "output_files": len(changes),
                "classes_with_new_windows": sum(x["action_edits"] > 0 for x in summary.values()),
                "certified_movement_groups": sum(bool(v) for v in groups.values()),
                "skipped_malformed_projectile_xml": skipped,
            }
        )
    )


if __name__ == "__main__":
    main()
