"""【模块职责】为关闭的角色数据库制作保守的任务历史修复副本，原件永不写。
【上下游】选定角色、两份独立 SHA 和原版任务图；先预览，若指定新目录才发布副本和回执。
【不变量】只补有持久完成回执的 MAIN 归档记录；不给经验、金币、道具、等级、资格或新回执。
【修改指南】业务状态、重复任务、缺依赖和冲突交人工核实；不能用本工具重放奖励。
"""

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from .p18_quest_codex import digest, fingerprint, open_graph
from .p18_quest_history_rows import insert_history, plan, writes


def file_check(path, expected):
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected a standalone regular SQLite file")
    if any(Path(str(path) + tail).exists() for tail in ("-wal", "-journal", "-shm")):
        raise ValueError("close and export the SQLite snapshot before running recovery")
    if digest(path) != expected:
        raise ValueError("snapshot or graph differs from its independent SHA-256")


def indexed(graph, expected):
    file_check(graph, expected)
    with closing(open_graph(graph)) as db:
        ids = {row[0] for row in db.execute("SELECT id FROM quest WHERE category='MAIN' AND reachable=1")}
        return ids, fingerprint(db)


def readonly(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA query_only=ON")
    return db


def metadata(args, fp, candidates, counts):
    return {
        "scope": "offline existing once-only completion receipts; never a live-game patch",
        "role": args.role,
        "source_snapshot_sha256": args.expect_snapshot_sha256,
        "canonical_graph_sha256": args.expect_graph_sha256,
        "original_xml_fingerprint": fp,
        "eligible_archive_rows": len(candidates),
        "candidates": candidates,
        "reasons": counts,
        "source_updated": False,
        "rewards_granted": 0,
        "quest_acceptances_created": 0,
        "new_completion_receipts": 0,
        "player_data_sent_anywhere": False,
    }


def repair_copy(path, args, known, candidates):
    shutil.copyfile(args.snapshot, path)
    os.chmod(path, 0o600)
    if digest(path) != args.expect_snapshot_sha256:
        raise ValueError("source changed while copying")
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        current, _ = plan(db, args.role, known)
        if current != candidates:
            raise ValueError("staged history plan differs from reviewed receipts")
        db.set_authorizer(writes)
        try:
            insert_history(db, args.role, current)
            db.execute("COMMIT")
        finally:
            db.set_authorizer(None)
    with closing(readonly(path)) as out:
        after, _ = plan(out, args.role, known)
        if after:
            raise ValueError("copy still needs the same repair")
    return digest(path)


def publish(stage, dest):
    # Reserve an entirely new private directory. Never replace an existing file or directory.
    dest.mkdir(mode=0o700)
    names = ("character.sqlite", "QUEST_HEAL_RECEIPT.json")
    placed = []
    try:
        for name in names:
            target = dest / name
            os.link(stage / name, target)
            placed.append(target)
    except OSError:
        for target in placed:
            target.unlink()
        dest.rmdir()
        raise


def run(args):
    if args.role <= 0:
        raise ValueError("choose one existing positive character ID")
    file_check(args.snapshot, args.expect_snapshot_sha256)
    known, fp = indexed(args.graph, args.expect_graph_sha256)
    with closing(readonly(args.snapshot)) as db:
        candidates, counts = plan(db, args.role, known)
    receipt = metadata(args, fp, candidates, counts)
    receipt["staged"] = False
    if args.output is None:
        return receipt
    if args.output.exists() or args.output.is_symlink():
        raise ValueError("a fresh output directory is required")
    with tempfile.TemporaryDirectory(dir=args.output.parent) as name:
        stage = Path(name)
        sha = repair_copy(stage / "character.sqlite", args, known, candidates)
        receipt.update(
            staged=True,
            rows_written=len(candidates),
            staged_sha256=sha,
            verified_idempotent=True,
            verified_utc=datetime.now(timezone.utc).isoformat(),
        )
        audit = stage / "QUEST_HEAL_RECEIPT.json"
        audit.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
        os.chmod(audit, 0o600)
        publish(stage, args.output)
    return receipt


def register(cmds):
    quest = cmds.add_parser("quest", help="角色快照恢复操作；不连接游戏").add_subparsers(required=True)
    p = quest.add_parser("heal", help="只按既存 MAIN 完成回执补历史；默认只看，指定新目录才生成副本")
    for name in ("snapshot", "graph"):
        p.add_argument("--" + name, required=True, type=Path)
    for name in ("expect-snapshot-sha256", "expect-graph-sha256"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--role", required=True, type=int)
    p.add_argument("--output", type=Path)
    p.set_defaults(run=run)
