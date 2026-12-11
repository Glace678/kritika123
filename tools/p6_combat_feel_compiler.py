#!/usr/bin/env python3
"""Compile a bounded data-driven solo combat overlay. Source assets stay private and unchanged."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
import sqlite3

import combat_feel_overlay as overlay
import combat_feel_install as deploy

val = overlay.val
D = Decimal

def scalar_list(el, path):
    return {n.get("value") for n in el.findall(path) if n.get("value")}

def table(root, path):
    return overlay.XmlSource((root / path).read_bytes()).root

def projectile_graph(database, loose):
    """For imported static data, use the source path and original per-record Id/SkillIds together."""
    ids = defaultdict(set)
    crash = defaultdict(set)
    if database:
        db = sqlite3.connect(database.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            for pid, skills in db.execute("SELECT Id, SkillIds FROM Projectile WHERE Id IS NOT NULL"):
                ids[pid].update(k for k in (skills or "").split("|") if k)
            for sid, level, pve in db.execute(
                    "SELECT SkillId, SkillLevelRange, SuperArmorCrash FROM SuperArmorCrashOverrideInfo"):
                crash[sid].add((str(level).replace(" ", ""), str(pve).lower()))
        finally:
            db.close()
    if loose.is_dir():
        for path in sorted(loose.rglob("*.xml")):
            for p in table(loose, path.relative_to(loose)).findall(".//item[@type='Apple::Sdb::Projectile']"):
                pid = val(p, "Id")
                if pid:
                    ids[pid].update(scalar_list(p, "SkillIds/item"))
    if not ids:
        raise ValueError("No native Projectile table; pass --database or a loose Projectile directory")
    return ids, {s for s, flags in crash.items() if flags == {("(-1,-1)", "true")}}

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

def semantics(action_class, actions, skills, pids, crash, rules):
    tags = {}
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
            states = [s for aid in linked for s in actions[aid].findall("States/item")]
            refs = {val(param, "value") for s in states for param in s.findall("Params/item")
                    if val(param, "key") == "ProjectileId"}
            checked = {p for p in refs if sid in pids.get(p, ())}
            ids = {val(s, "Id") for s in states}
            if val(row, "IsEscapeSkill") == "true":
                tag = "EVADE"
            elif val(row, "IsAwakeningSkill") == "true" or val(row, "IsDeadlySkill") == "true":
                tag = "EX" if checked or val(row, "SkillType") == "SPECIAL" else "UNRESOLVED"
            elif set(rules["entryStateIds"]) & ids:
                tag = "GRAB"
            elif sid in crash and checked:
                tag = "CRASH"
            elif checked:
                detail = row.find("SkillDetailInfo")
                rate = val(detail, "AttackPowerRate", "") if detail is not None else ""
                count = val(detail, "AttackNum", "") if detail is not None else ""
                tag = "SKILL"
                if rate and count and rate.replace(".", "", 1).isdigit() and count.isdecimal() and int(count)>0:
                    tag = "HEAVY" if D(rate)/int(count)>=D(rules["heavyPerHitPercent"]) else "LIGHT"
            else:
                tag = "UNRESOLVED"
            tags.setdefault(sid, set()).add(tag)
            proof["linked_skill_records"] += 1
            proof["crosschecked_projectile_references"] += len(checked)
    return tags, active, proof

def safe_transitions(doc, active, rules):
    actions = {val(r,"Id"):r for r in doc.root.findall("Actions/item")}
    used = 0
    for cmd in overlay.action_rows(doc.root):
        aid = val(cmd, "Id")
        if aid not in active or aid not in actions:
            continue
        clip = actions[aid]
        length = D(val(clip, "PlayTime", "0"))
        # Dynamic movement curves cannot be shortened by a timing-only edit.
        move=clip.find("AnimationDrivenMoving")
        if length <= 0 or (move is not None and any(e.get("value") != "false" for e in move)):
            continue
        for link in cmd.findall("LinkedActions/item"):
            if val(link,"Command") != "Dash" or val(link,"NextActionId") != "FastRun":
                continue
            if {n.tag for n in link} != {"Command","NextActionId","StartTime","EndTime","ChangeTime"}:
                continue
            if val(link,"EndTime")!="-1" or val(link,"ChangeTime")!="-1":
                continue
            old = D(val(link,"StartTime"))
            new = old - D(rules["cancelAdvanceSeconds"])
            if not length*D(rules["earliestFraction"]) <= new < old <= length:
                continue
            latest = []
            for group in ("States","StatesOnPvp","Effects","Sounds","Buffs","BuffsOnPvp"):
                for e in clip.findall(group+"/item"):
                    times=[D(n.get("value")) for n in e.iter() if n.tag in ("StartTime","EndTime","Time")]
                    if not times or any(t < -1 for t in times):
                        latest.append(length)
                    else:
                        latest.extend(t for t in times if t>=0)
            if latest and max(latest)+D(rules["tailGuardSeconds"])>=new:
                continue
            doc.change(link.find("StartTime"), overlay.fmt(new))
            used += 1
    return used

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ("actions","runtime","out","tags"):
        p.add_argument("--"+n,type=Path,required=True)
    p.add_argument("--database",type=Path)
    args=p.parse_args()
    config=Path(__file__).resolve().parents[1]/"config"
    rules=json.loads((config/"p6-combat-feel-rules.json").read_text(encoding="utf8"))
    source=args.actions
    changes, report=overlay.build(source,overlay.parse_rules(config/"combat-feel-rules.json"))
    pids,crash=projectile_graph(args.database,args.runtime/"Common/Database/Projectile")
    skills=skills_at(args.runtime)
    summary={}
    consensus=defaultdict(set)
    for f in sorted((source/overlay.ACTION).glob("*.xml")):
        rel=f.relative_to(source).as_posix()
        original=f.read_bytes()
        working=changes.get(rel,(original,original))[1]
        doc=overlay.XmlSource(working,True)
        nodes={val(r,"Id"):r for r in doc.root.findall("Actions/item")}
        tags,active,proof=semantics(f.stem,nodes,skills,pids,crash,rules)
        for sid, kinds in tags.items():
            consensus[sid].update(kinds)
        used=safe_transitions(doc,active,rules)
        if used:
            updated=doc.finish()
            verify=overlay.XmlSource(updated,True)
            if overlay.ranges(doc.root)!=overlay.ranges(verify.root):
                raise ValueError("Unexpected native interval change: "+f.name)
            changes[rel]=(original,updated)
        summary[f.stem]={"actions":len(nodes),"active_actions":len(active),"action_edits":used,
                         "skill_semantics":{k:sorted(v) for k,v in sorted(tags.items())},"evidence":dict(proof)}
    report.update(preset=rules["preset"],classes=summary,projectile_ids=len(pids))
    trusted={s:next(iter(t)) for s,t in consensus.items() if len(t)==1 and next(iter(t)) in ("EX","GRAB","CRASH")}
    deploy.emit(source,args.out,changes,report)
    args.tags.parent.mkdir(parents=True,exist_ok=True)
    args.tags.write_text("# Generated from verified solo SDB action/skill/projectile joins; not native coefficients.\n"
                         +"".join(s+"\t"+t+"\n" for s,t in sorted(trusted.items())),encoding="utf-8")
    print(json.dumps({"classes":len(summary),"active_skills":len(consensus),"classified_trusted":dict(Counter(trusted.values())),
                      "extra_dash_edits":sum(x["action_edits"] for x in summary.values()),"output_files":len(changes)}))

if __name__=="__main__":
    main()
