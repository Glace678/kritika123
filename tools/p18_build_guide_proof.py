"""【模块职责】独立用 lxml XPath 还原原版登记，逐身份与派生库比较，并交叉解两种语言的分享码和收益。
【上下游】普通小包、派生的私人目录、新建假设角色的 Java 回执；不读取或输出真实玩家明细。
【不变量】注册清单独立重建，全量非空定义与真实空 ID 分列；公开报告只给汇总而不拷贝原表。
【修改指南】本测试的一段木桩计算不是所有怪物实际 DPS；金币与操作时机无证据必须未知。
"""

import argparse
import base64
from collections import Counter, defaultdict
import hashlib
import io
import json
import math
from pathlib import Path
import re
import sqlite3
import tarfile
import zlib
from lxml import etree
import zstandard

PREFIX = "Resource/Common"
REG = {
    "native_class": ("ClassListFilePath", "ClassList", "Class", "Apple::Sdb::ClassInfo"),
    "skill": ("SkillListFilePath", "SkillList", "Skills", "Apple::Sdb::Skill"),
    "item": ("ItemInfoPath", "ItemList", "Items", None),
    "native_set": (
        "EquipmentSetInfoPath",
        "EquipmentSetInfoList",
        "EquipmentSetInfos",
        "Apple::Sdb::EquipmentSetInfo",
    ),
    "imprint": ("ImprintingInfoPath", None, "ImprintingInfo", "Apple::Sdb::ImprintingInfo"),
}


def walk(raw):
    with (
        zstandard.ZstdDecompressor().stream_reader(io.BytesIO(raw)) as z,
        tarfile.open(fileobj=z, mode="r|") as tar,
    ):
        for e in tar:
            if e.isfile() and e.name.startswith(PREFIX + "/Database/"):
                yield e.name[len(PREFIX) :], e, tar


def parse(src):
    return etree.fromstring(src, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))


def sources(raw):
    blobs = {}
    names = defaultdict(list)
    start = {
        "/Database/DBList.xml",
        "/Database/ClassList.xml",
        "/Database/SkillList.xml",
        "/Database/EquipmentSetInfoList.xml",
        "/Database/ItemList.xml",
    }
    for path, e, tar in walk(raw):
        names[path.casefold()].append(path)
        if path in start:
            blobs[path] = parse(tar.extractfile(e).read())
    registrations = blobs["/Database/DBList.xml"]
    plan = {}
    missing = Counter()
    for kind, (tag, group, _, _) in REG.items():
        (primary,) = registrations.xpath("/allm/DatabaseList/" + tag + "/@value")
        paths = (
            blobs[primary].xpath("/allm/" + group + "/item[@type='resource']/@value")
            if group
            else [primary]
        )
        for declared in paths:
            found = names[declared.casefold()]
            if not found:
                missing[kind] += 1
                continue
            actual = declared if declared in found else singleton(found)
            plan[actual] = kind
    return plan, missing


def singleton(values):
    assert len(values) == 1, "ambiguous loose native name"
    return values[0]


def native_rows(raw):
    plan, missing = sources(raw)
    expected = defaultdict(list)
    blanks = Counter()
    native_skill = {}
    for path, e, t in walk(raw):
        if path not in plan:
            continue
        table = plan[path]
        _, _, group, klass = REG[table]
        tree = parse(t.extractfile(e).read())
        query = "/allm/" + group + "/item"
        wanted = {klass} if klass else {"Apple::ItemInfo", "Apple::Sdb::ItemInfo"}
        for row in tree.xpath(query):
            if row.get("type") not in wanted:
                continue
            vals = row.xpath("Id/@value")
            if not vals or not vals[0]:
                blanks[table] += 1
                continue
            expected[table].append((vals[0], path))
            if table == "skill" and vals[0] == "HandShot":
                native_skill = {
                    k: float(singleton(row.xpath("SkillDetailInfo/" + k + "/@value")))
                    for k in ("AttackPowerRate", "Cooldown", "AttackNum")
                }
    return expected, missing, blanks, native_skill


def truth(raw, db):
    return compare_rows(native_rows(raw), db)


def compare_rows(source, db):
    expected, missing, blanks, skill = source
    all_defs = []
    for table, v in expected.items():
        found = list(db.execute("SELECT id,src FROM " + table))
        assert sorted(v) == sorted(found), table
        all_defs.extend((table, key, src) for key, src in v)
    rows = sorted(all_defs)
    sha = hashlib.sha256("".join("\t".join(r) + "\n" for r in rows).encode()).hexdigest()
    return {
        "independent_defined_rows": len(rows),
        "source_joint_sha256": sha,
        "missing_registry_members": dict(missing),
        "skipped_empty_native_ids": dict(blanks),
        "matching_all_five_identity_multisets": True,
    }, skill


def directory_witness(directory):
    root = directory.resolve(strict=True)
    names = defaultdict(list)
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() == ".xml":
            name = "/Database/" + path.relative_to(root).as_posix()
            names[name.casefold()].append((name, path))
    registry = parse((root / "DBList.xml").read_bytes())
    found = defaultdict(list)
    missing, blanks = Counter(), Counter()
    skill = {}
    for table, (tag, group, records, klass) in REG.items():
        declared = singleton(registry.xpath("/allm/DatabaseList/" + tag + "/@value"))
        if group:
            index = parse((root / declared.removeprefix("/Database/")).read_bytes())
            members = index.xpath("/allm/" + group + "/item[@type='resource']/@value")
        else:
            members = [declared]
        for member in members:
            neighbors = names[member.casefold()]
            if not neighbors:
                missing[table] += 1
                continue
            actual, path = next((row for row in neighbors if row[0] == member), (None, None))
            if path is None:
                actual, path = singleton(neighbors)
            check_directory_table(path, actual, table, records, klass, found, blanks, skill)
    return found, missing, blanks, skill


def check_directory_table(path, name, table, group, klass, found, blanks, skill):
    allowed = {klass} if klass else {"Apple::ItemInfo", "Apple::Sdb::ItemInfo"}
    for _, row in etree.iterparse(str(path), events=("end",), tag="item", load_dtd=False,
                                  no_network=True, resolve_entities=False):
        parent = row.getparent()
        if parent is None or parent.tag != group or parent.getparent() is None or parent.getparent().tag != "allm":
            continue
        record_directory_row(row, name, table, allowed, found, blanks, skill)
        row.clear()
        while row.getprevious() is not None:
            del parent[0]


def record_directory_row(row, name, table, allowed, found, blanks, skill):
    if row.get("type") not in allowed:
        return
    keys = row.xpath("Id/@value")
    if not keys or not keys[0]:
        blanks[table] += 1
        return
    found[table].append((keys[0], name))
    if table != "skill" or keys[0] != "HandShot":
        return
    for key in ("AttackPowerRate", "Cooldown", "AttackNum"):
        skill[key] = float(singleton(row.xpath("SkillDetailInfo/" + key + "/@value")))


def native_curve(path):
    values = {}
    for line in path.read_bytes().splitlines():
        m = re.match(rb"\s*([A-Za-z_]+(?:\[[0-9]+\])?)\s*=\s*([-+.0-9]+)\s*;", line)
        if m:
            values[m[1].decode()] = float(m[2])
    return values


def rating(curve, k, v):
    n = (
        curve[k + "_BaseProbability"]
        + (v / curve["Required" + k + "List[70]"] - 1) * curve[k + "_DeltaPerValueDiff"]
    )
    return max(curve[k + "_Min"], min(curve[k + "_Max"], n))


def sample(curve, skill, atk, crit_bonus, crit_mul, elem):
    raw = rating(curve, "CriticalRating", 0) - rating(curve, "EvadeCriticalRating", 0) + crit_bonus
    chance = min(1, max(0, raw))
    base = (1 - rating(curve, "Armor", 500)) * skill["AttackPowerRate"] / 100 * atk
    out = 0
    for n in range(16):
        hit = base * (0.7 + 0.3 * (n + 0.5) / 16) * (1 + max(0, elem - 8) * 0.003)
        out += (1 - chance) * math.floor(hit) + chance * math.floor(hit * crit_mul)
    return out / 16


def gradients(witness, curve, skill):
    assert skill["AttackNum"] == 1
    error = 0.0
    for name, crit in (("saturated", 1.5), ("unsaturated", 0.20)):
        w = witness["coach"][name]
        base = sample(curve, skill, 1000, crit, 1.5, 15)
        error = max(error, abs(w["expected_single_hit"] - base))
        vec = [
            ("attack", 1001, crit, 1.5, 15),
            ("crit", 1000, crit + 0.01, 1.5, 15),
            ("crit_damage", 1000, crit, 1.51, 15),
            ("element", 1000, crit, 1.5, 16),
            ("cooldown", 1000, crit, 1.5, 15),
        ]
        for k, *v in vec:
            diff = sample(curve, skill, *v) - base
            a = w["marginals"][k]
            error = max(error, abs(a["expected_damage_difference"] - diff))
            error = max(error, abs(a["cooldown_only_dps_difference"] - diff / skill["Cooldown"]))
    assert error < 1e-8, error
    return {"scenarios": 2, "marginals": 10, "max_absolute_error": error, "registered_skill": skill}


def verify(a):
    if a.directory:
        native = directory_witness(a.directory)
    else:
        raw = a.archive.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == a.archive_sha256
        native = native_rows(raw)
    assert hashlib.sha256(a.book.read_bytes()).hexdigest() == a.book_sha256
    key = (a.out / "share.txt").read_text()
    body = key.removeprefix("KRB1-")
    plain = zlib.decompress(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    assert plain == (a.out / "canonical.json").read_bytes() and json.loads(plain)[2] == "地面配装练习"
    with sqlite3.connect(a.book.resolve().as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        q, skill = compare_rows(native, db)
    result = json.loads((a.out / "java-witness.json").read_text())
    curve = native_curve(a.resource / "Common/Script/Formula/RequiredValueTable.lua")
    q.update(
        gradient_check=gradients(result, curve, skill),
        python_decoded_java_code_byte_identical=True,
        code_size=len(key),
        json_bytes=len(plain),
        sha256=hashlib.sha256(plain).hexdigest(),
    )
    (a.out / "independent.json").write_text(json.dumps(q, indent=2) + "\n")
    return q


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path)
    source.add_argument("--directory", type=Path)
    for k in ("book", "out", "resource"):
        p.add_argument("--" + k, required=True, type=Path)
    p.add_argument("--archive-sha256")
    p.add_argument("--book-sha256", required=True)
    print(json.dumps(verify(p.parse_args())))
