"""【模块职责】只从既存的一次性主线完成回执判断哪些历史投影可修，不执行发奖。
【上下游】读取选定角色的正式 SQLite 表，以及核验过的原版 MAIN 任务 ID 集。
【不变量】没回执、非唯一周期、非主线、仍在途或原图未闭合的情况均不新建完成记录。
【修改指南】不按等级猜完成；不同时间的归档和活动副本不应变成两次完成。
"""

from collections import Counter
from datetime import datetime
import sqlite3

NEEDED = {
    "game_character": {"id"},
    "character_quest": {"character_id", "quest_id", "state", "accepted_at", "completed_at"},
    "character_quest_history": {"character_id", "quest_id", "state", "accepted_at", "completed_at", "source"},
    "character_quest_reward_event": {"character_id", "quest_id", "event", "cycle", "created_at"},
    "quest_rule_definition": {"quest_id", "category"},
}
QUERY = """
SELECT e.quest_id, e.created_at, d.category, h.state, a.state, a.accepted_at, a.completed_at,
  EXISTS(SELECT 1 FROM character_quest_reward_event later
         WHERE later.character_id=e.character_id AND later.quest_id=e.quest_id
           AND later.event='COMPLETE' AND later.cycle<>'once')
FROM character_quest_reward_event e
LEFT JOIN quest_rule_definition d ON d.quest_id=e.quest_id
LEFT JOIN character_quest_history h ON h.character_id=e.character_id AND h.quest_id=e.quest_id
LEFT JOIN character_quest a ON a.character_id=e.character_id AND a.quest_id=e.quest_id
WHERE e.character_id=? AND e.event='COMPLETE' AND e.cycle='once'
ORDER BY e.quest_id
"""
TAG = "p18-heal:existing-COMPLETE-once"


def required_schema(db):
    for name, columns in NEEDED.items():
        # Only program constants reach this PRAGMA; identifiers are not user parameters.
        info = db.execute(
            "SELECT type FROM pragma_table_list WHERE schema='main' AND name=?", (name,)
        ).fetchall()
        if info != [("table",)]:
            raise ValueError("missing ordinary game table: " + name)
        actual = {row[1] for row in db.execute("PRAGMA main.table_info(" + name + ")")}
        if not columns <= actual:
            raise ValueError("missing original quest-history columns in " + name)
    if db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name='character_quest_history' LIMIT 1"
    ).fetchone():
        raise ValueError("history target has a trigger; keep file unchanged for manual review")


def stamp(raw):
    if not isinstance(raw, str) or len(raw) > 32:
        return None
    try:
        val = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if val.tzinfo is not None or not (len(raw) >= 19 and raw[10] in " T"):
        return None
    return val


def candidate(row, known):
    quest, event, category, history, active, accepted, completed, mixed = row
    if history is not None:
        return ("already_archived" if history == "COMPLETED" else "conflicting_history"), None
    if category != "MAIN" or quest not in known:
        return "not_confirmed_reachable_native_main", None
    if mixed:
        return "mixed_completion_cycles", None
    if active is not None and active != "COMPLETED":
        return "nonterminal_active_state", None
    when = stamp(event)
    if when is None:
        return "invalid_receipt_timestamp", None
    if accepted and (stamp(accepted) is None or stamp(accepted) > when):
        return "conflicting_source_dates", None
    if completed and (stamp(completed) is None or stamp(completed) > when):
        return "conflicting_source_dates", None
    return "recoverable", {
        "quest": quest,
        "accepted_at": accepted,
        "completed_at": completed or event,
        "receipt_at": event,
    }


def plan(db, role, known):
    required_schema(db)
    if db.execute("SELECT count(*) FROM game_character WHERE id=?", (role,)).fetchone()[0] != 1:
        raise ValueError("the chosen character does not exist exactly once")
    found = set()
    results = []
    counts = Counter()
    for row in db.execute(QUERY, (role,)):
        if row[0] in found:
            raise ValueError("ambiguous per-character completion receipts")
        found.add(row[0])
        reason, value = candidate(row, known)
        counts[reason] += 1
        if value is not None:
            results.append(value)
    return results, dict(sorted(counts.items()))


def insert_history(db, role, records):
    # One statement and one authorized table. Original submitted time and reward are unknown.
    query = """INSERT INTO character_quest_history
      (character_id,quest_id,state,accepted_at,completed_at,source)
      VALUES(?,?,'COMPLETED',?,?,?)"""
    for r in records:
        db.execute(query, (role, r["quest"], r["accepted_at"], r["completed_at"], TAG))


def writes(action, target, arg2, db_name, trigger):
    if trigger:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_INSERT and target == "character_quest_history" and db_name == "main":
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION:
        builtin = (arg2 or "").casefold()
        return sqlite3.SQLITE_OK if builtin in {"current_timestamp", "datetime"} else sqlite3.SQLITE_DENY
    read = (sqlite3.SQLITE_READ, sqlite3.SQLITE_SELECT, sqlite3.SQLITE_TRANSACTION)
    return sqlite3.SQLITE_OK if action in read else sqlite3.SQLITE_DENY
