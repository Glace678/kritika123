"""【模块职责】以正式任务表定义和虚构角色验证只读预览、修复副本、原件保持及正式 Java 快照。
【上下游】已核实原版任务图、源码资源、生产包与单次编译的独立证明类。没有真实账户操作。
【不变量】恢复只根据预先存在的持久 once 完成；没收据、其他角色或仍在途都不应新增归档。
【修改指南】对比所有本试验非历史表字节化结果，不能只检查正向计数而漏掉货币/奖励变化。
"""

from contextlib import closing
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
from time import monotonic
from types import SimpleNamespace
from common.p18_quest_codex import digest, open_graph
from common.p18_quest_history_repair import run

TABLES = {
    "account",
    "game_character",
    "character_quest",
    "character_quest_history",
    "character_quest_objective",
    "quest_rule_definition",
    "character_quest_reward_event",
    "character_quest_counter",
}


def make_schema(db, res):
    seen = set()
    for file in ("schema.sql", "quest_runtime_defaults.sql"):
        block = ""
        for line in (res / file).read_text(encoding="utf8").splitlines(True):
            block += line
            if not sqlite3.complete_statement(block):
                continue
            statement = block
            block = ""
            match = re.search(r"CREATE TABLE IF NOT EXISTS (\w+)\s*\(", statement, re.I)
            if match and match[1] in TABLES:
                db.execute(statement)
                seen.add(match[1])
    if seen != TABLES:
        raise ValueError("missing upstream quest schema")
    db.execute("INSERT INTO account(id,login) VALUES(1,'fixture-A'),(2,'fixture-B')")
    for role, acct in [(11, 1), (22, 2)]:
        db.execute(
            "INSERT INTO game_character(id,account_id,slot_index,name,gold,exp) VALUES(?,?,0,?,77,1234)",
            (role, acct, "fixture-" + str(role)),
        )


def original_ids(graph):
    with closing(open_graph(graph)) as db:
        query = "SELECT id FROM quest WHERE category=? AND reachable=? ORDER BY id LIMIT ?"
        keys = [r[0] for r in db.execute(query, ("MAIN", 1, 10))]
        keys.extend(
            (db.execute(query, ("MAIN", 0, 1)).fetchone()[0], db.execute(query, ("SUB", 1, 1)).fetchone()[0])
        )
        return keys


def records(db, keys):
    day = "2024-08-08 12:00:00"
    done = "2024-07-07 06:05:04"
    defs = [(q, "MAIN") for q in keys[:-1]] + [(keys[-1], "SUB")]
    db.executemany("INSERT INTO quest_rule_definition VALUES(?,?,1,'<fixture/>','synthetic-test')", defs)
    event = "INSERT INTO character_quest_reward_event(character_id,quest_id,event,cycle,created_at) VALUES(?,?,?,?,?)"
    for index in (0, 1, 2, 3, 4, 5, 6, 8, 10, 11):
        time = "missing-time" if index == 5 else day
        db.execute(event, (11, keys[index], "COMPLETE", "once", time))
    db.execute(event, (11, keys[4], "COMPLETE", "2024-08-08", day))
    db.execute(event, (11, keys[7], "ACCEPT", "once", day))
    db.execute(event, (22, keys[7], "COMPLETE", "once", day))
    db.execute(event, (11, "not-in-original-graph", "COMPLETE", "once", day))
    state = (
        "INSERT INTO character_quest(character_id,quest_id,state,accepted_at,completed_at) VALUES(?,?,?,?,?)"
    )
    db.executemany(
        state,
        [
            (11, keys[1], "COMPLETED", "2024-06-01 01:00:00", done),
            (11, keys[2], "ACCEPTED", "2024-08-06 01:00:00", None),
            (11, keys[6], "COMPLETED", "2024-06-01 01:00:00", done),
            (11, keys[8], "COMPLETED", None, "2025-02-02 00:00:00"),
        ],
    )
    hist = "INSERT INTO character_quest_history(character_id,quest_id,state,completed_at,source) VALUES(?,?,'COMPLETED',?,'fixture')"
    db.executemany(hist, [(11, keys[1], "2024-06-07 08:09:10"), (11, keys[3], done), (22, keys[3], done)])
    db.commit()


def whole(db, table, clause="", params=()):
    values = [list(r) for r in db.execute("SELECT * FROM " + table + clause + " ORDER BY rowid", params)]
    return json.dumps(values, sort_keys=True, ensure_ascii=False).encode()


def signature(file):
    with closing(sqlite3.connect(file.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        h = hashlib.sha256()
        for name in sorted(TABLES - {"character_quest_history"}):
            h.update(whole(db, name))
        h.update(whole(db, "character_quest_history", " WHERE character_id=22"))
        return h.hexdigest()


def execute(args, root, original, keys):
    fresh = root / "staged"
    snapshot_hash = digest(original)
    opts = SimpleNamespace(
        snapshot=original,
        expect_snapshot_sha256=snapshot_hash,
        graph=args.graph,
        expect_graph_sha256=args.graph_sha256,
        role=11,
        output=None,
    )
    before = signature(original)
    preview = run(opts)
    assert not preview["staged"]
    assert set(r["quest"] for r in preview["candidates"]) == {keys[0], keys[6]}
    opts.output = fresh
    applied = run(opts)
    copy = fresh / "character.sqlite"
    assert digest(original) == snapshot_hash and signature(copy) == before and applied["rows_written"] == 2
    saved = json.loads((fresh / "QUEST_HEAL_RECEIPT.json").read_text())
    assert saved == applied and saved["rewards_granted"] == saved["new_completion_receipts"] == 0
    opts.snapshot = copy
    opts.expect_snapshot_sha256 = digest(copy)
    opts.output = None
    assert run(opts)["eligible_archive_rows"] == 0
    with closing(sqlite3.connect(copy.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        state = db.execute(
            "SELECT completed_at,submitted_at,reward FROM character_quest_history WHERE character_id=11 AND quest_id=?",
            (keys[0],),
        ).fetchone()
        assert state == ("2024-08-08 12:00:00", None, None)
    return copy, {
        "rows_restored": 2,
        "post_repair_candidates": 0,
        "source_unchanged": True,
        "nonhistory_and_second_role_fingerprint_unchanged": before,
        "receipt_replayed": False,
        "rewards_granted": 0,
        "reason_counts": preview["reasons"],
    }


def main():
    p = argparse.ArgumentParser()
    for k in ("graph", "resources", "java", "jar", "libs", "test-classes", "output", "evidence"):
        p.add_argument("--" + k, type=Path, required=True)
    p.add_argument("--graph-sha256", required=True)
    args = p.parse_args()
    start = monotonic()
    args.output.mkdir()
    original = args.output / "original-fixture.sqlite"
    keys = original_ids(args.graph)
    with closing(sqlite3.connect(original)) as db:
        make_schema(db, args.resources)
        records(db, keys)
    copy, stats = execute(args, args.output, original, keys)
    cp = os.pathsep.join(str(v) for v in (args.jar, args.test_classes, args.libs / "*"))
    proc = subprocess.run(
        [
            str(args.java),
            "-cp",
            cp,
            "org.jfzr.data.dao.Phase18QuestSnapshotProof",
            str(copy),
            keys[1],
            keys[0],
        ],
        capture_output=True,
        text=True,
        timeout=6,
    )
    line = next((r for r in proc.stdout.splitlines() if r.startswith("P18-QUEST-SNAPSHOT\t")), "")
    if proc.returncode or not line:
        raise ValueError("production snapshot witness failed: " + (proc.stderr + proc.stdout)[-420:])
    _, total, unique, scope = line.split("\t")
    assert int(total) == int(unique) and scope == "archived-first"
    with closing(open_graph(args.graph)) as canonical:
        n = canonical.execute("SELECT count(*) FROM quest WHERE category='MAIN' AND reachable=1").fetchone()[
            0
        ]
    stats.update(
        original_reachable_main=n,
        unique_java_snapshot_rows=int(unique),
        archive_timestamp_priority=True,
        tested_db_scope="fresh synthetic fixture using upstream game/quest table definitions only",
        original_graph_sha256=args.graph_sha256,
        wall_seconds=round(monotonic() - start, 3),
    )
    with args.evidence.open("x", encoding="utf8") as out:
        out.write(json.dumps(stats, indent=2) + "\n")
    print(json.dumps(stats))


if __name__ == "__main__":
    main()
