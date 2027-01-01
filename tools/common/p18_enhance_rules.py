"""从 DBList 的明文数值目录索引强化基础表。不同组/材料/失败补偿不是统一七次保底。"""

import hashlib
from pathlib import Path
from lxml import etree

VERIFIED = {
    "DBList.xml": "f945c5e7502c987f01f3d60ecde2911667728c14ba41bee1e7014e4b03aaeb3e",
    "EnhanceTableInfoList.xml": "ec6bbb942b9986fec39570a613b2121d7e3c1a8b992e95d0ef9a22269aa4e6d5",
    "EnhanceTableInfo.xml": "a423fcbed68d457e5d8868760ba0526866841c31e818dccfb276a621cf39c0fb",
    "EnhancePointTableInfo.xml": "2b813bfd2a7ebe4ba4f80d00013f08141cdefb1c49756666a8f9218594e64eac",
    "EnhanceFailRewardInfo.xml": "ecd3b85eff13f42f6ee7e607b498d72b5d5d0601f6f1fb9c140326bdfd96b5a7",
}


def xml(folder, name):
    base = Path(folder)
    # Prefer all three documents in the real signed-off Item tree, never a stale flat fallback.
    nested = name in ("EnhanceTableInfo.xml", "EnhancePointTableInfo.xml", "EnhanceFailRewardInfo.xml")
    rule_dir = base / "Item" if nested and (base / "Item").is_dir() else base
    dat = (rule_dir / name).read_bytes()
    if hashlib.sha256(dat).hexdigest() != VERIFIED[name]:
        raise ValueError(f"原表散列不匹配：{name}")
    return etree.fromstring(
        dat, etree.XMLParser(no_network=True, load_dtd=False, resolve_entities=False)
    )


def val(node, key):
    return node.find(key).get("value")


def rules(directory):
    links = xml(directory, "DBList.xml")
    if links.xpath("//EnhanceTableInfoPath/@value") != [
        "/Database/EnhanceTableInfoList.xml"
    ]:
        raise ValueError("DBList 没有登记强化基础表")
    idx = xml(directory, "EnhanceTableInfoList.xml")
    if idx.xpath("EnhanceTableInfoList/item/@value") != [
        "/Database/item/EnhanceTableInfo.xml"
    ]:
        raise ValueError("强化索引与输入不匹配")
    groups = xml(directory, "EnhanceTableInfo.xml").xpath("EnhanceTableInfos/item")
    points = xml(directory, "EnhancePointTableInfo.xml")
    rewards = xml(directory, "EnhanceFailRewardInfo.xml")
    count = {
        "groups": len(groups),
        "point_rules": len(
            points.xpath("EnhancePointTableInfo/EnhancePointTableInfos/item")
        ),
        "failure_rewards": len(rewards.xpath("EnhanceFailRewardInfo/item")),
    }
    out = []
    for group in groups:
        name = val(group, "Id")
        for ordinal, row in enumerate(group.xpath("EnhanceInfos/item")):
            target = row.find("TargetEquipmentEnhanceLevel")
            level = None if target is None else int(target.get("value"))
            out.append(
                (
                    name,
                    ordinal,
                    level,
                    float(val(row, "SuccessRate")),
                    float(val(row, "DestroyRate")),
                    int(val(row, "EnhanceLevelWhenFailed")),
                )
            )
    return count, out


def populate(db, directory):
    summary, rows = rules(directory)
    db.execute(
        "CREATE TABLE rule(group_id TEXT,ordinal INTEGER,target_level INTEGER,success REAL,"
        "destroy REAL,level_on_failure INTEGER,PRIMARY KEY(group_id,ordinal))"
    )
    db.executemany("INSERT INTO rule VALUES(?,?,?,?,?,?)", rows)
    db.executemany("INSERT INTO source VALUES(?,?)", VERIFIED.items())
    return {
        **summary,
        "base_rows": len(rows),
        "without_explicit_target": sum(x[2] is None for x in rows),
    }
