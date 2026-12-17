# 【模块职责】从独立客户端关卡、技能 XML 核对练习场冷却权限、技能蓝耗与同一局的再次施法。
# 【上游入口与下游输出】接收两个模式的本地观测表，输出每种关卡的判定与配置统计，不写游戏资源。
# 【线程模型与不变量】只读扫描；同名关卡不合并授权，重复、非有限值和超时记录一律拒收。
# 【安全修改指南（供人类与轻量 AI 阅读）】客户端只能复核，不能授予权限；不得把本机房间测试称为实机通过。
"""Independent practice-room resource cross-check for the server's zenith_practice_check.py."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from collections import defaultdict

sys.path.insert(0, str(Path(__file__).resolve().parent))
from zenith_crest_audit import parse, only, value

STAGES = {
    "nested": "RgEvent_Training01",
    "direct": "RgEvent_Training02",
    "ordinary": "Ep01Stage01",
    "arena": "TestPvp",
    "unowned": "RgEvent_Training01",
    "advertised-only": "Ep01Stage01",
    "xml-only": "RgEvent_Training02",
    "different-xml": "RgEvent_Training01",
}
SKILLS = ("ShadowHammer", "DetachShadow")


def require(ok, detail):
    if not ok:
        raise ValueError("practice audit: " + detail)


def flag(node, path):
    entries = node.findall(path)
    if not entries:
        return False
    require(len(entries) == 1 and entries[0].get("type") == "bool", "flag type")
    require(entries[0].get("value") in {"true", "false"}, "flag value")
    return entries[0].get("value") == "true"


def training(root):
    files = sorted((root / "Stage").rglob("*.xml"))
    index = defaultdict(list)
    for file in files:
        for item in parse(file).findall("Stage/item"):
            name = value(item, "Id")
            category = value(item, "StageType")
            nested = flag(item, "Practice/Enable")
            direct = flag(item, "IsPractice")
            if nested or direct:
                require(category == "STAGE" and item.get("type") == "Apple::Sdb::StageInfo", "practice type")
            index[name].append((category, nested, direct))
    lessons = {}
    for name, entries in index.items():
        if any(nested or direct for _, nested, direct in entries):
            require(len(entries) == 1, "ambiguous lesson")
            lessons[name] = entries[0][1:]
    require(lessons == {
        STAGES["direct"]: (False, True),
        STAGES["nested"]: (True, False),
    }, "lesson declarations changed")
    require(index.get(STAGES["ordinary"]) == [("STAGE", False, False)], "ordinary stage")
    arenas = index.get(STAGES["arena"])
    require(arenas and all(row[0] == "PVP" for row in arenas), "arena type")
    rows = sum(map(len, index.values()))
    require(len(files) == 568 and rows == 563, "stage inventory")
    return {"stage_xml": len(files), "stage_rows": rows, "distinct_stages": len(index), "lessons": sorted(lessons)}


def spells(root):
    entries = parse(root / "Skill" / "MagicGunner.xml").findall("Skills/item")
    result = {}
    for item in entries:
        name = value(item, "Id")
        if name not in SKILLS:
            continue
        require(name not in result and value(item, "OwnerClassType") == "DARKSTALKER", "character")
        require(value(item, "SkillType") == "ACTIVE", "active spell")
        detail = only(item, "SkillDetailInfo")
        cost = float(value(detail, "ConsumeMp"))
        cooldown = float(value(detail, "Cooldown"))
        require(0 < cost <= 1 and math.isfinite(cooldown) and cooldown > 30, "bounded test window")
        result[name] = {"cost_fraction": cost, "seconds": cooldown}
    require(set(result) == set(SKILLS), "skills")
    return result


def row(fields, solo, lesson_ids, skills):
    require(len(fields) == 9, "column count")
    mode, stage, accepted, elapsed, *mana = fields
    require(mode in STAGES and STAGES[mode] == stage, "unknown case")
    eligible = solo and stage in lesson_ids and mode in {"direct", "nested"}
    expected = str(eligible).lower()
    require(accepted == expected, "authority mismatch")
    duration = int(elapsed) / 1e9
    require(0 < duration < min(spell["seconds"] for spell in skills.values()), "expired naturally")
    path = [float(item) for item in mana]
    require(all(math.isfinite(n) and n >= 0 for n in path), "non-finite or negative MP")
    before = path[0]
    require(before > 0, "empty character panel")
    fees = [math.ceil(skills[name]["cost_fraction"] * before) for name in SKILLS]
    expected_path = [before]
    for i, fee in enumerate(fees * 2):
        if i >= 2 and not eligible:
            fee = 0
        expected_path.append(expected_path[-1] - fee)
    require(path == expected_path, "wrong MP debit, refill or reset")
    return mode, {"seconds": duration, "recast": eligible, "mp": path}


def evaluate(lines, solo, lesson_ids, skills):
    results = {}
    for line in lines:
        mode, receipt = row(line.split("\t"), solo, lesson_ids, skills)
        require(mode not in results, "duplicate scenario")
        results[mode] = receipt
    require(results.keys() == STAGES.keys(), "missing scenario")
    return results


def counterexamples(lines, lessons, skills):
    def mutate(label, index, text):
        copy = lines.copy()
        pos = next(i for i, item in enumerate(lines) if item.startswith(label + "\t"))
        parts = copy[pos].split("\t")
        parts[index] = text
        copy[pos] = "\t".join(parts)
        require(lines[pos] != copy[pos], "invalid control")
        return copy

    bad = [
        lines[:-1],
        lines + [lines[0]],
        mutate("nested", 3, "100000000000"),
        mutate("direct", 5, "NaN"),
        mutate("ordinary", 2, "true"),
        mutate("arena", 1, STAGES["nested"]),
        mutate("unowned", 8, "0"),
        mutate("xml-only", 2, "true"),
    ]
    for case in bad:
        try:
            evaluate(case, True, lessons, skills)
        except ValueError:
            continue
        raise AssertionError("bad practice control passed")
    return len(bad)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--resources", type=Path, required=True)
    p.add_argument("--solo", type=Path, required=True)
    p.add_argument("--vanilla", type=Path, required=True)
    options = p.parse_args()
    root = options.resources / "Common" / "Database"
    result = training(root)
    skills = spells(root)
    result["spells"] = skills
    lines = options.solo.read_text("utf-8").splitlines()
    baseline = options.vanilla.read_text("utf-8").splitlines()
    result["solo"] = evaluate(lines, True, result["lessons"], skills)
    result["vanilla"] = evaluate(baseline, False, result["lessons"], skills)
    result["negative_controls"] = counterexamples(lines, result["lessons"], skills)
    result["native_ui_or_tcp"] = False
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
