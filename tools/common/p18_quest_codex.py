"""【模块职责】查询原表烘焙的独立任务编年史，从可信副本修复派生索引。
【上游入口与下游输出】接受明确的 SQLite 图与独立 SHA；恢复输出必须为新文件。
【线程模型与不变量】源与受损副本都只读；不连游戏、不改人物进度、持有物、资格或奖励。
【安全修改指南】保持 XML 指纹一致，区分来源未闭合、结构可达、真实玩家可接取三件事。
"""

from contextlib import closing
import hashlib
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile

from .p18_quest_cycles import count_cycles

APP = 0x50313851
COLUMNS = {
    "source_file": "name,bytes,sha256,listed,kind,entries",
    "quest": "id,source,category,level,reachable",
    "requirement": "child,relation,parent",
    "item_need": "quest,item,qty,seen_in_quest_items",
}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def count(db, sql):
    return db.execute(sql).fetchone()[0]


def open_graph(path):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 128 * 1024**2:
        raise ValueError("expected a direct, standalone generated quest index")
    if any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-journal")):
        raise ValueError("close the index before inspecting or restoring it")
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if count(db, "PRAGMA application_id") != APP or count(db, "PRAGMA user_version") != 1:
            raise ValueError("not a loose XML quest index; player databases are not accepted")
        return db
    except (ValueError, sqlite3.Error):
        db.close()
        raise


def fingerprint(db):
    key = db.execute("SELECT value FROM meta WHERE name='xml_fingerprint'").fetchone()
    if key is None or not re.fullmatch("[0-9a-f]{64}", key[0]):
        raise ValueError("no source fingerprint in quest projection")
    return key[0]


def summary(db):
    missing = """SELECT count(DISTINCT r.parent) FROM requirement r LEFT JOIN quest q
                 ON q.id=r.parent WHERE q.id IS NULL"""
    result = {
        "xml_fingerprint": fingerprint(db),
        "xml_files": count(db, "SELECT count(*) FROM source_file"),
        "xml_bytes": count(db, "SELECT sum(bytes) FROM source_file"),
        "enabled_xml_files": count(db, "SELECT count(*) FROM source_file WHERE listed=1 AND kind='Quests'"),
        "active_definitions": count(db, "SELECT count(*) FROM quest"),
        "structurally_reachable": count(db, "SELECT count(*) FROM quest WHERE reachable=1"),
        "missing_parent_ids": count(db, missing),
        "edges_by_relation": dict(db.execute("SELECT relation,count(*) FROM requirement GROUP BY relation")),
        "item_requirements": count(db, "SELECT count(*) FROM item_need"),
        "items_not_in_scoped_item_lists": count(
            db, "SELECT count(DISTINCT item) FROM item_need WHERE seen_in_quest_items=0"
        ),
    }
    return result | count_cycles(db)


def detail(db, ident):
    definition = db.execute(
        "SELECT source,category,level,reachable FROM quest WHERE id=?", (ident,)
    ).fetchone()
    if definition is None:
        raise ValueError("quest is not an enabled definition in this index")
    query = "SELECT relation,parent FROM requirement WHERE child=? ORDER BY relation,parent"
    gates = {"AND": [], "OR": []}
    for relation, parent in db.execute(query, (ident,)):
        gates[relation].append(parent)
    requirements = db.execute(
        "SELECT item,qty,seen_in_quest_items FROM item_need WHERE quest=? ORDER BY item", (ident,)
    )
    return {
        "id": ident,
        "source": definition[0],
        "category": definition[1],
        "level_field": definition[2],
        "structural_only": True,
        "structurally_reachable": bool(definition[3]),
        "requires": gates,
        "item_requirements": [
            dict(item=item, quantity=qty, listed_in_quest_items=bool(local))
            for item, qty, local in requirements
        ],
    }


def codex(args):
    with closing(open_graph(args.index)) as db:
        if args.quest:
            return detail(db, args.quest)
        return summary(db)


def difference(canonical, damaged):
    changes = {}
    for table, columns in COLUMNS.items():
        query = f"SELECT {columns} FROM {table}"
        # Retain canonical rows once; an observed row is marked even if the damaged copy repeats it.
        seen = dict.fromkeys(canonical.execute(query), False)
        extras = set()
        for row in damaged.execute(query):
            if row in seen:
                seen[row] = True
            else:
                extras.add(row)
        changes[table] = {
            "missing_or_changed": len(seen) - sum(seen.values()),
            "extra_or_changed": len(extras),
        }
    return changes


def heal(args):
    if not re.fullmatch("[0-9a-f]{64}", args.expect_sha256):
        raise ValueError("independently approved canonical file SHA-256 is required")
    if args.output.exists() or args.output.is_symlink() or digest(args.canonical) != args.expect_sha256:
        raise ValueError("incorrect canonical digest or output already exists")
    with closing(open_graph(args.canonical)) as original, closing(open_graph(args.damaged)) as bad:
        if fingerprint(original) != fingerprint(bad):
            raise ValueError("different XML editions; not a same-source repair")
        diff = difference(original, bad)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as folder:
        fresh = Path(folder) / "healed.sqlite"
        shutil.copyfile(args.canonical, fresh)
        if digest(fresh) != args.expect_sha256:
            raise ValueError("canonical index changed during recovery")
        os.link(fresh, args.output)
    return {
        "scope": "derived index only; both inputs and all player records untouched",
        "sha256": args.expect_sha256,
        "differences": diff,
    }


def commands(sub):
    view = sub.add_parser("codex", help="查询离线原表任务前置、道具需求与来源；不改任务资格")
    view.add_argument("--index", type=Path, required=True)
    view.add_argument("--quest", help="精确任务 ID；省略则汇总启用项和结构环")
    view.set_defaults(run=codex)
    repair = sub.add_parser("heal-quest-cache", help="从已核实同版本索引重建新文件；不改存档或原件")
    for key in ("canonical", "damaged", "output"):
        repair.add_argument("--" + key, type=Path, required=True)
    repair.add_argument("--expect-sha256", required=True)
    repair.set_defaults(run=heal)
