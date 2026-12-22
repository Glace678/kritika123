"""【模块职责】按原版 DBList 构建可审计的 NPC 决策目录，供道场独立读取。
【上下游】接收私有小型资源包与独立摘要，原子发布用户选择的新索引，回报真正读取的规模。
【不变量】私有派生结果不含脚本、贴图、原版资产字节、玩家记录或任何伪造的出招判定。
【修改指南】行动注册、具体表、行动条件、命中帧分别记录，不能将登记等同于已能扣血。
"""

from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile

from . import p18_npc_rows as rows
from . import p18_npc_sources as sources


def grouped(db, sql):
    return dict(db.execute(sql))


def count(db, sql):
    return db.execute(sql).fetchone()[0]


def summary(db):
    total = lambda table: count(db, "SELECT count(*) FROM " + table)
    return {
        "scope": "registered exact loose NPC XML and action conditions; no attack-frame authority",
        "registrations": grouped(db, "SELECT family,count(*) FROM registry GROUP BY family"),
        "registered_npc_file_availability": grouped(db, "SELECT match,count(*) FROM source GROUP BY match"),
        "registered_npc_file_parse": grouped(
            db, "SELECT coalesce(parse,'not_read'),count(*) FROM source GROUP BY 1"
        ),
        "npc_rows_by_type": grouped(db, "SELECT kind,count(*) FROM npc GROUP BY kind"),
        "distinct_normal_ids": count(db, "SELECT count(DISTINCT id) FROM npc WHERE kind='Apple::Sdb::Npc'"),
        "normal_id_repeated_across_rows": count(
            db,
            "SELECT count(*) FROM (SELECT id FROM npc WHERE kind='Apple::Sdb::Npc' GROUP BY id HAVING count(*)>1)",
        ),
        "normal_and_named_with_exact_sight_and_shape": count(
            db,
            "SELECT count(*) FROM npc WHERE sight IS NOT NULL AND radius IS NOT NULL AND height IS NOT NULL",
        ),
        "decision_bands": total("band"),
        "weighted_action_options": total("choice"),
        "distinct_weighted_actions": count(db, "SELECT count(DISTINCT action_id) FROM choice"),
        "stock_visual_gauge_ids": grouped(db, "SELECT family,count(*) FROM signal GROUP BY family"),
        "action_body_exact_paths_in_loose_archive": count(
            db, "SELECT count(*) FROM registry WHERE family='ActionListFilePath' AND loose_exact=1"
        ),
        "parsed_source_bytes": count(db, "SELECT coalesce(sum(bytes),0) FROM source WHERE parse='parsed'"),
        "original_process_or_live_game_writes": False,
        "verified_attack_frame_windows": 0,
    }


def bake(db, raw, expected):
    db.executescript(rows.SCHEMA)
    blobs, names = sources.inventory(raw)
    requested = sources.index_anchors(db, blobs, names)
    sources.register_sources(db, requested, names)
    exact = {p for p in requested if p in names}
    sources.materialize(db, raw, exact)
    db.execute("INSERT INTO meta VALUES('archive_sha256',?)", (expected,))
    for path, data in sorted(blobs.items()):
        db.execute("INSERT INTO meta VALUES(?,?)", ("anchor:" + path, hashlib.sha256(data).hexdigest()))
    db.commit()
    if count(db, "PRAGMA integrity_check") != "ok":
        raise ValueError("new NPC index failed SQLite integrity check")
    return summary(db)


def build(args):
    if getattr(args, "database_dir", None) is not None:
        if args.expect_archive_sha256:
            raise ValueError("archive digest does not apply to a directory")
        from .p22_npc_directory import build as from_directory
        return from_directory(args.database_dir, args.output, summary)
    if not args.expect_archive_sha256:
        raise ValueError("a digest is required for an archive")
    raw = sources.source_bytes(args.archive, args.expect_archive_sha256)
    dest = args.output
    if dest.is_symlink() or dest.exists():
        raise ValueError("choose a new private output file")
    with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
        staged = Path(folder) / "npc.sqlite"
        with closing(sqlite3.connect(staged)) as db:
            result = bake(db, raw, args.expect_archive_sha256)
        with staged.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        result.update(index_bytes=staged.stat().st_size, index_sha256=digest)
        os.link(staged, dest)
    return result


def register(sub):
    command = sub.add_parser(
        "codex-npcs", help="用原版 DBList 与明文 NPC 条件表构建只读道场索引，不猜测出招帧"
    )
    source = command.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path)
    source.add_argument("--database-dir", type=Path)
    command.add_argument("--expect-archive-sha256")
    command.add_argument("--output", type=Path, required=True)
    command.set_defaults(run=build)
