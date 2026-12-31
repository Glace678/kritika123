"""【模块职责】管理一个机主私有的 KD2 录像库；收藏与最近五十场分开，原始选定文件不删除。
【上下游】显式新 SQLite 文件、比赛 ID、原格式和哈希已经核对的新录像；写入自己的表。
【不变量】只清理本库的 BLOB，固定文件类型；收藏不被轮换，重复同录像登记不改变时间或状态。
【修改指南】不能把购买、账户或原始网络资料塞进目录；导出以新文件和内部摘要验证。
"""

from contextlib import closing, contextmanager
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from time import time_ns
from .p18_replay_reader import UNKNOWN, Replay

APP = 0x50314B32
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}")
COLUMNS = "match_id,finished_ms,sha256,bytes,source,rate_hz,tracks,frames,pinned"
TABLE = "p18_match_replays"


def check_id(key):
    if not isinstance(key, str) or not ID.fullmatch(key):
        raise ValueError("invalid local match ID")
    return key


def init(path):
    path = Path(path)
    with path.open("xb"):
        pass
    try:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA application_id=" + str(APP))
            db.execute("PRAGMA user_version=1")
            db.execute("""CREATE TABLE p18_match_replays(
                match_id TEXT UNIQUE NOT NULL,finished_ms INTEGER NOT NULL,sha256 TEXT NOT NULL,
                bytes INTEGER NOT NULL,source TEXT NOT NULL,rate_hz INTEGER NOT NULL,tracks INTEGER NOT NULL,
                frames INTEGER NOT NULL,pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN(0,1)),
                kd2 BLOB NOT NULL)""")
            db.execute(
                "CREATE INDEX replay_recent ON p18_match_replays(pinned,finished_ms DESC,match_id DESC)"
            )
        return {"new_library": True, "keep_unpinned": 50}
    except BaseException:
        path.unlink(missing_ok=True)
        raise


@contextmanager
def opened(path, write=False):
    p = Path(path)
    if p.is_symlink() or not p.is_file():
        raise ValueError("expected an existing private replay library")
    db = sqlite3.connect(p.resolve().as_uri() + "?mode=" + ("rw" if write else "ro"), uri=True)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        if not write:
            db.execute("PRAGMA query_only=ON")
        db.row_factory = sqlite3.Row
        # Keep the selected match and its bytes in one snapshot even when another window unpins it.
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if (
            db.execute("PRAGMA application_id").fetchone()[0] != APP
            or db.execute("PRAGMA user_version").fetchone()[0] != 1
        ):
            raise ValueError("not a local P18 match library")
        yield db
        if write:
            db.commit()
    finally:
        db.close()


def catalogue(path):
    with opened(path) as db:
        rows = db.execute(
            "SELECT "
            + COLUMNS
            + " FROM p18_match_replays ORDER BY pinned DESC,finished_ms DESC,match_id DESC"
        )
        return [dict(r) for r in rows]


def pin(path, key, flag=True):
    with opened(path, True) as db:
        changes = db.total_changes
        row = db.execute(
            "UPDATE p18_match_replays SET pinned=? WHERE match_id=?", (int(flag), check_id(key))
        )
        if row.rowcount != 1:
            raise ValueError("unknown local match")
        stored = db.execute("SELECT pinned FROM p18_match_replays WHERE match_id=?", (key,)).fetchone()
        if stored is None or stored[0] != int(flag):
            raise sqlite3.IntegrityError("replay pin was not stored")
        if db.total_changes != changes + 1:
            raise sqlite3.IntegrityError("replay pin modified unrelated rows")
        if not flag:
            trim_history(db)
        return {"match_id": key, "pinned": bool(flag)}


def copy_checked(src, dst, n):
    sha = hashlib.sha256()
    count = 0
    while count < n:
        chunk = src.read(min(n - count, 262144))
        if not chunk:
            raise ValueError("incomplete source replay")
        if dst is not None:
            dst.write(chunk)
        sha.update(chunk)
        count += len(chunk)
    return sha.hexdigest()


def add(path, key, file, expected, finished_ms=None):
    check_id(key)
    with Replay(file, expected) as replay:
        info = replay.metadata()
        for i in range(len(replay.entries)):
            replay.block(i)
        replay.file.seek(0)
        with opened(path, True) as db:
            return store_in(db, key, replay, info, expected, finished_ms)


def stored_replay(db, key):
    return db.execute(
        "SELECT rowid," + COLUMNS + ",length(kd2) AS blob_bytes FROM p18_match_replays WHERE match_id=?",
        (key,),
    ).fetchone()


def verified_metadata(row, info):
    fields = ("sha256", "bytes", "source", "rate_hz", "tracks", "frames")
    if row is None or any(row[field] != info[field] for field in fields):
        raise sqlite3.IntegrityError("replay metadata does not match verified source")
    if row["blob_bytes"] != info["bytes"]:
        raise sqlite3.IntegrityError("replay payload length does not match verified source")


def verified_duplicate(db, key, previous, info, expected):
    if previous["sha256"] != expected:
        raise ValueError("match ID already refers to a different file")
    verified_metadata(previous, info)
    with db.blobopen(TABLE, "kd2", previous["rowid"], readonly=True) as stored:
        if copy_checked(stored, None, info["bytes"]) != expected:
            raise sqlite3.IntegrityError("stored duplicate replay differs from verified source")
    return {"match_id": key, "inserted": False}


def store_in(db, key, replay, info, expected, finished_ms):
    prior = stored_replay(db, key)
    if prior:
        return verified_duplicate(db, key, prior, info, expected)
    stamp = time_ns() // 1_000_000 if finished_ms is None else int(finished_ms)
    row = insert_row(db, key, info, stamp)
    stored = stored_replay(db, key)
    verified_metadata(stored, info)
    if stored["rowid"] != row or stored["finished_ms"] != stamp or stored["pinned"] != 0:
        raise sqlite3.IntegrityError("new replay row does not match verified source")
    with db.blobopen(TABLE, "kd2", row) as dest:
        if copy_checked(replay.file, dest, info["bytes"]) != expected:
            raise ValueError("replay changed during import")
    return {"match_id": key, "inserted": True, "expired_unpinned_rows": trim_history(db)}


def trim_history(db):
    """The unpinned window changes on import and on unpin, in the same transaction."""
    changes = db.total_changes
    removed = db.execute("""DELETE FROM p18_match_replays WHERE rowid IN(
        SELECT rowid FROM p18_match_replays WHERE pinned=0
        ORDER BY finished_ms DESC,match_id DESC LIMIT -1 OFFSET 50)""").rowcount
    if db.total_changes != changes + removed:
        raise sqlite3.IntegrityError("replay rotation modified unrelated rows")
    extra = db.execute("SELECT 1 FROM p18_match_replays WHERE pinned=0 LIMIT 1 OFFSET 50").fetchone()
    if extra is not None:
        raise sqlite3.IntegrityError("replay rotation did not retain exactly the newest window")
    return removed


def insert_row(db, k, o, stamp):
    sql = """INSERT INTO p18_match_replays(match_id,finished_ms,sha256,bytes,source,rate_hz,tracks,frames,kd2)
              VALUES(?,?,?,?,?,?,?,?,zeroblob(?))"""
    changes = db.total_changes
    cursor = db.execute(
        sql,
        (
            k,
            stamp,
            o["sha256"],
            o["bytes"],
            o["source"],
            o["rate_hz"],
            o["tracks"],
            o["frames"],
            o["bytes"],
        ),
    )
    if cursor.rowcount != 1 or db.total_changes != changes + 1:
        raise sqlite3.IntegrityError("new replay row was not stored alone")
    return cursor.lastrowid


def copy_saved_replay(db, row, stage):
    with db.blobopen(TABLE, "kd2", row[0], readonly=True) as blob, stage.open("xb") as output:
        if len(blob) != row[1]:
            raise ValueError("stored replay length differs from recorded bytes")
        return copy_checked(blob, output, row[1])


def extract(path, key, target):
    dest = Path(target)
    if dest.exists() or dest.is_symlink():
        raise ValueError("new replay destination required")
    with opened(path) as db:
        row = db.execute(
            "SELECT rowid,bytes,sha256 FROM p18_match_replays WHERE match_id=?", (check_id(key),)
        ).fetchone()
        if not row:
            raise ValueError("unknown local match")
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            stage = Path(tmp) / "replay.kd2"
            hashed = copy_saved_replay(db, row, stage)
            if hashed != row[2]:
                raise ValueError("stored replay does not match recorded bytes")
            os.link(stage, dest)
    return {"match_id": key, "sha256": hashed, "bytes": row[1]}


def register(commands):
    p = commands.add_parser("replay", help="查看新格式 KD2、管理本机历史与收藏，不接收别人的会话")
    sub = p.add_subparsers(dest="operation", required=True)
    for name in ("init", "list", "pin", "unpin", "import", "export", "info", "frame", "events", "film"):
        q = sub.add_parser(name)
        if name not in ("info", "frame", "events", "film"):
            q.add_argument("--library", type=Path, required=True)
        if name in ("pin", "unpin", "import", "export"):
            q.add_argument("--id", required=True)
        if name in ("import", "info", "frame", "events", "film"):
            q.add_argument("--file", type=Path, required=True)
            q.add_argument("--sha256", required=True)
        if name in ("export", "film"):
            q.add_argument("--output", type=Path, required=True)
        if name == "film":
            q.add_argument("--height", type=int, choices=(1080, 2160), default=1080)
            q.add_argument("--seconds", type=float, default=6)
        if name == "frame":
            q.add_argument("--tick", type=int, required=True)
        q.set_defaults(run=command)


def command(a):
    name = a.operation
    if name == "init":
        return init(a.library)
    if name == "list":
        return catalogue(a.library)
    if name in ("pin", "unpin"):
        return pin(a.library, a.id, name == "pin")
    if name == "import":
        return add(a.library, a.id, a.file, a.sha256)
    if name == "export":
        return extract(a.library, a.id, a.output)
    if name == "film":
        from .p18_replay_film import export

        return export(a.file, a.sha256, a.output, a.height, a.seconds)
    with Replay(a.file, a.sha256) as r:
        if name == "events":
            from .p18_replay_director import analyse

            return analyse(r)
        if name == "info":
            return r.metadata()
        return {
            "tick": a.tick,
            "tracks": [
                {k: None if v == UNKNOWN else v for k, v in zip(r.metadata()["channels"], row)}
                for row in r.frame(a.tick)
            ],
        }
