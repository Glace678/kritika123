"""【模块职责】把原生 DBList 和 ActionList 原封装入私有资源集，按原始行序建立两个只读索引。
【上游入口与下游输出】由 build-turbo 传同一已核验的明文快照；写独立 SQLite 与原字节副本。
【线程模型与不变量】单一构建事务，保留重复引用、不将 Turbo 子集当全集，不写原游戏目录。
【安全修改指南】原版解析和实机帧窗分开记录；不得把引用存在解释为技能已播放或判定帧已验证。
"""
from collections import Counter

ACTION_SHA256 = "3148b078a77e1746d32af0484bd2eede94d681b87c60f5c914bceaa5ea2ae165"
NAMES = ("DBList.xml", "ActionList.xml")


def action_rows(data, helpers):
    table = helpers.xml_root(data).find("ActionList")
    if table is None:
        raise ValueError("missing ActionList")
    return [(item.get("value"), item.get("type")) for item in table if item.tag == "item"]


def insert_original(db, folder, selected, helpers):
    registry = selected[helpers.REGISTRY]
    actions = selected[helpers.ACTION_INDEX]
    if helpers.checksum(actions) != ACTION_SHA256:
        raise ValueError("the full original action index was not supplied")
    rows = helpers.registry(registry)
    values = action_rows(actions, helpers)
    same_index = "/Database/ActionList.xml"
    if len(rows) != 299 or rows[1][1] != same_index or rows[3][1] != same_index:
        raise ValueError("these native registrations no longer point to the proven original list")
    if len(values) != 2776 or any(not v or k != "resource" for v, k in values):
        raise ValueError("incomplete or untyped original action references")
    db.execute("CREATE TABLE native_registry(ordinal INTEGER PRIMARY KEY,tag TEXT,resource TEXT)")
    db.execute("CREATE TABLE native_actions(ordinal INTEGER PRIMARY KEY,resource TEXT,source_type TEXT)")
    db.executemany("INSERT INTO native_registry VALUES(?,?,?)", numbered(rows))
    db.executemany("INSERT INTO native_actions VALUES(?,?,?)", numbered(values))
    originals = []
    for name, raw in zip(NAMES, (registry, actions), strict=True):
        file = folder / name
        file.write_bytes(raw)
        originals.append(file)
    return originals, {"registry_rows": len(rows), "action_references": len(values),
                       "unique_action_paths": len({value for value, _ in values})}


def numbered(rows):
    return ((idx, first, second) for idx, (first, second) in enumerate(rows, 1))


def legacy_counts(original, candidate, helpers):
    stock = action_rows(original, helpers)
    alt = action_rows(candidate, helpers)
    values = [value for value, _ in stock]
    chosen = [value for value, _ in alt]
    base, picked = Counter(values), Counter(chosen)
    order = iter(values)
    subsequence = all(any(prior == item for prior in order) for item in chosen)
    return {
        "candidate_sha256": helpers.checksum(candidate), "references": len(chosen),
        "shared": sum((base & picked).values()), "missing": sum((base - picked).values()),
        "extra": sum((picked - base).values()), "keeps_original_relative_order": subsequence,
        "typed_resource_rows": sum(kind == "resource" for _, kind in alt),
    }
