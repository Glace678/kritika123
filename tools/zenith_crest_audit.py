# 【模块职责】独立核对客户端纹章组合、登记道具/材料、账号被动与真实面板增量。
# 【上游入口与下游输出】命令行传入资源根和两份无明文道具标识的 TSV；只输出统计和缺口指纹。
# 【线程模型与不变量】只读、离线、零网络。按组和成员双向核对，先拒绝重复再比较，不靠总数抵消差异。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅代表本地 XML 对读，不推断客户端已显示、可掉落或可交易。
"""Audit the crest observations exported by the server's zenith_crest_panel.py."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
import re
import xml.etree.ElementTree as xml

REGISTER = "REGISTER_CREST"
MATERIAL = "MAKE_SPECIFIC_CREST"
KINDS = {REGISTER: "CONSUME_TAB", MATERIAL: "MATERIAL_TAB"}


def require(condition, field):
    if not condition:
        raise ValueError("crest audit failed: " + field)


def key(value):
    require(value and value == value.strip(), "empty or padded identifier")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def number(value):
    result = float(value)
    require(math.isfinite(result), "nonfinite status")
    return result


def parse(path):
    require(path.is_file() and 0 < path.stat().st_size <= 16 * 1024 * 1024, "resource size")
    data = path.read_bytes()
    encoding = "utf-8-sig"
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        encoding = "utf-16"
    source = data.decode(encoding)
    require("<!DOCTYPE" not in source and "<!ENTITY" not in source, "non-data XML")
    return xml.fromstring(source)


def only(node, name):
    matches = node.findall(name)
    require(len(matches) == 1, "expected one " + name)
    return matches[0]


def value(node, name):
    return only(node, name).attrib["value"]


def insert(bucket, k, v):
    require(k not in bucket, "duplicate identifier")
    bucket[k] = v


def membership(node):
    items = list(only(node, "Crests"))
    require(items and all(item.tag == "item" for item in items), "non-item membership")
    result = {key(item.attrib["value"]) for item in items}
    require(len(result) == len(items), "repeated member")
    return result


def collections(path):
    info = only(parse(path), "CrestCollectionInfo")
    keys = [key(value(item, "key")) for item in only(info, "Crests")]
    require(len(keys) == len(set(keys)) == 31, "crest dictionary")
    primary = {}
    effects = {}
    for row in only(info, "CollectionEffects"):
        group = key(value(row, "Id"))
        insert(primary, group, membership(row))
        require(len(only(row, "Status")) > 0, "missing status")
        for effect in only(row, "Status"):
            stat = key(value(effect, "key"))
            insert(effects, (group, stat), number(value(effect, "value")))
    secondary = {}
    for parent in only(info, "CollectionGroups"):
        for entry in only(parent, "Collections"):
            insert(secondary, key(value(entry, "Id")), membership(entry))
    require(secondary == primary and len(primary) == 11, "two collection catalogues")
    pairs = {(group, member) for group, members in primary.items() for member in members}
    require(len(pairs) == 31 and {member for _, member in pairs} == set(keys), "member partition")
    return pairs, effects


def products(path):
    catalogue = {}
    for item in parse(path).iter("item"):
        if item.get("type") != "Apple::ItemInfo":
            continue
        links = [p for p in item.findall("UsableInfo/Params/item") if value(p, "key") == "CrestId"]
        if not links:
            continue
        require(len(links) == 1, "ambiguous crest product")
        action = value(only(item, "UsableInfo"), "UseEffect")
        require(action in KINDS and value(item, "InventoryTab") == KINDS[action], "effect/tab")
        insert(catalogue, key(value(item, "Id")), (action, key(value(links[0], "value"))))
    return catalogue


def summarize_products(products_by_id, members):
    totals = {kind: Counter() for kind in KINDS}
    for kind, member in products_by_id.values():
        require(member in members, "product outside crest dictionary")
        totals[kind][member] += 1
    require(totals[REGISTER] == totals[MATERIAL], "materials and registration identity")
    require(set(totals[REGISTER].values()) == {3}, "three binding variants")
    return set(totals[REGISTER])


def compare_products(xml_items, rows, members):
    stock = {}
    for (kind, item, member), tab in rows.items():
        if kind not in KINDS:
            continue
        require(tab == KINDS[kind] and re.fullmatch("[0-9a-f]{64}", item), "database product")
        insert(stock, item, (kind, member))
    for item, action in xml_items.items():
        require(stock.get(item) == action, "missing or divergent product")
    from_db = summarize_products(stock, members)
    from_xml = summarize_products(xml_items, members)
    require(from_db == members and len(from_xml) >= 27, "pinned database and XML coverage")
    return {
        "static_item_rows": len(stock),
        "consume_xml_rows": len(xml_items),
        "db_only_crest_fingerprints": sorted(from_db - from_xml),
        "db_only_rows_not_certified": len(stock) - len(xml_items),
        "full_item_parity": stock == xml_items,
    }


def observations(lines):
    table = {}
    for line in lines:
        fields = line.split("\t")
        require(len(fields) == 4, "observation width")
        insert(table, tuple(fields[:3]), fields[3])
    return table


def expected_values(pairs, effects):
    expected = {("member", group, member): 1.0 for group, member in pairs}
    components = defaultdict(list)
    for (group, stat), scalar in effects.items():
        expected["effect", group, stat] = scalar
        components[stat].append(scalar)
    for role in ("1", "2"):
        for stat, values in components.items():
            expected["total", role, stat] = math.fsum(values)
    return expected


def verify(lines, pairs, effects, items):
    tag, base, partial, complete = lines[0].split("\t")
    require(tag == "attack" and number(base) > 0 and number(base) == number(partial), "initial attack")
    delta = effects[key("CrestGruop_Raid"), key("AttackPower")]
    require(delta > 0 and number(complete) - number(base) == delta, "pair attack")
    rows = observations(lines[1:])
    expected = expected_values(pairs, effects)
    data = {k: number(v) for k, v in rows.items() if k[0] not in KINDS}
    require(data.keys() == expected.keys(), "complete member, effect and panel keys")
    for name, scalar in expected.items():
        require(math.isclose(data[name], scalar, abs_tol=1e-12, rel_tol=1e-12), "wrong effect or sum")
    result = compare_products(items, rows, {k[1] for k in pairs})
    result.update({
        "combinations": len({g for g, _ in pairs}),
        "members": len(pairs),
        "status_rows": len(effects),
        "account_status_keys": len({stat for _, stat in effects}),
        "unarmed_attack": list(map(number, [base, partial, complete])),
        "persistent_observations": len(rows),
    })
    return result


def negative_controls(lines, pairs, effects, items):
    def change(kind, field, replacement):
        altered = lines.copy()
        pos = next(i for i, row in enumerate(lines) if row.startswith(kind + "\t"))
        parts = lines[pos].split("\t")
        parts[field] = replacement
        altered[pos] = "\t".join(parts)
        require(altered[pos] != lines[pos], "negative fixture")
        return altered

    cases = [
        lines[:-1],
        lines + [lines[1]],
        change("total", 3, "NaN"),
        change("effect", 3, "9e999"),
        change("effect", 2, "0" * 64),
        change("member", 1, "0" * 64),
        change("attack", 2, "0"),
        change("total", 3, "-999.25"),
        change(MATERIAL, 3, KINDS[REGISTER]),
        change(REGISTER, 0, MATERIAL),
    ]
    for bad in cases:
        try:
            verify(bad, pairs, effects, items)
        except ValueError:
            continue
        raise AssertionError("inconsistent crest observation passed")
    return len(cases)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--resources", type=Path, required=True)
    ap.add_argument("--observations", type=Path, required=True)
    ap.add_argument("--reloaded", type=Path, required=True)
    options = ap.parse_args()
    root = options.resources / "Common" / "Database"
    pairs, effects = collections(root / "CrestCollectionInfo_CN.xml")
    items = products(root / "Item" / "Consume_CN.xml")
    lines = options.observations.read_text("utf-8").splitlines()
    reopened = options.reloaded.read_text("utf-8").splitlines()
    require(lines[1:] == reopened, "second JVM on-disk replay")
    report = verify(lines, pairs, effects, items)
    report["negative_controls"] = negative_controls(lines, pairs, effects, items)
    report["client_ui_or_tcp_tested"] = False
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
