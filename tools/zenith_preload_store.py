# 【模块职责】只读打开原始 SDB；在全新的隔离目录写同结构的出生分层和后续分层。
# 【上游入口与下游输出】读取 Preload.db 与 StageList.db；逐行按有符号主键和 SHA-256 绑定，拒绝动态表名。
# 【线程模型与不变量】输入不执行数据库脚本；静态单文件、无日志、已完成导出才接受。构造失败的目录不含就绪清单。
# 【安全修改指南（供人类与轻量 AI 阅读）】先跑 test_zenith_preload.py。不可把分层库当原件安装；只有配对重读能还原原始记录。

import hashlib
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from zenith_preload_sdb import MAX_ROW, require, stage_identity

STAGES = "StagePreloadingList"
CLASSES = "ClassPreloadingList"
IDLE = "IdlePreloadingList"
INDEX = "StageList"
AVATARS = "ClassList"
PRELOAD = (CLASSES, STAGES, IDLE)
NPCS = "NpcList"
TABLES = set(PRELOAD) | {INDEX, AVATARS, NPCS}
COLUMNS = "(Hash INTEGER PRIMARY KEY, SerializedBinary BLOB)"


def sha(path):
    with Path(path).open("rb") as fd:
        return hashlib.file_digest(fd, "sha256").hexdigest()


def signature(key, binary):
    row = hashlib.sha256(binary).hexdigest()
    return [key, len(binary), row]


def single_file(path):
    path = Path(path).resolve(strict=True)
    require(path.is_file(), "SDB must be a regular file")
    require(0 < path.stat().st_size <= 512 * 1024 * 1024, "unexpected database size")
    for suffix in ("-wal", "-shm", "-journal"):
        require(not path.with_name(path.name + suffix).exists(), "expected an offline export")
    return path


def validate_schema(db, tables):
    require(set(tables) <= TABLES, "unknown table")
    expected = {("table", t) for t in tables}
    require(set(db.execute("SELECT type, name FROM sqlite_master")) == expected, "unexpected schema")
    for table in tables:
        columns = list(db.execute(f"PRAGMA table_xinfo({table})"))
        require(len(columns) == 2, "row shape")
        identity, binary = columns
        require(identity[1:] == ("Hash", "INTEGER", 0, None, 1, 0), "row key")
        require(binary[1:] == ("SerializedBinary", "BLOB", 0, None, 0, 0), "row content")
    require(list(db.execute("PRAGMA quick_check")) == [("ok",)], "invalid database")


@contextmanager
def reader(path, tables):
    source = single_file(path)
    url = source.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(url, uri=True)) as db:
        db.execute("PRAGMA query_only = ON")
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("PRAGMA temp_store = MEMORY")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_ROW + 256)
        validate_schema(db, tables)
        yield db


@contextmanager
def fresh(path, tables):
    require(tables in (PRELOAD, (STAGES,)), "invalid preview schema")
    with Path(path).open("xb"):
        pass
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA page_size = 1024")
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("PRAGMA temp_store = MEMORY")
        db.execute("BEGIN IMMEDIATE")
        for table in tables:
            db.execute(f"CREATE TABLE '{table}' {COLUMNS}")
        yield db
        db.commit()


def rows(db, table):
    require(table in TABLES, "unknown table")
    count = 0
    for key, blob in db.execute(f"SELECT Hash, SerializedBinary FROM {table} ORDER BY Hash"):
        require(-(1 << 31) <= key < (1 << 31), "invalid SDBM key")
        require(type(blob) is bytes and 0 < len(blob) <= MAX_ROW, "invalid row")
        count += 1
        require(count <= 65536, "too many rows")
        yield key, blob
    require(count, "missing rows")


def index_data(path):
    with reader(path, (INDEX,)) as db:
        return {key: stage_identity(key, blob) for key, blob in rows(db, INDEX)}


def by_key(db, table, key):
    require(table in TABLES, "unknown table")
    row = db.execute(f"SELECT SerializedBinary FROM {table} WHERE Hash=?", (key,)).fetchone()
    require(row is not None, "row missing")
    return row[0]


def add(db, table, key, blob):
    require(table in PRELOAD, "invalid table")
    db.execute(f"INSERT INTO {table} (Hash, SerializedBinary) VALUES (?,?)", (key, blob))
