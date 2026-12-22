"""【职责】从指定的本地明文 Database 目录生成与既有 NPC 目录相同的只读数据库。
【输入输出】只打开 DBList 锚点及其登记的精确相对路径；不需要旧归档。
【不变量】不改输入；大小写候选与缺失仍分开；按实际输入内容留摘要，不声称这是档案摘要。
【复核】配合 codex-npcs --database-dir 和 JDK 原始道场验证。
"""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from . import p18_npc_rows as rows
from . import p18_npc_sources as sources


def read_xml(path, base):
    real = path.resolve(strict=True)
    if not real.is_relative_to(base) or path.is_symlink() or not path.is_file():
        raise ValueError("NPC source outside selected tree")
    size = path.stat().st_size
    if not 0 < size <= sources.MAX_TABLE:
        raise ValueError("invalid size: " + path.name)
    data = path.read_bytes()
    if len(data) != size or b"<!DOCTYPE" in data.upper().replace(b"\0", b""):
        raise ValueError("expected standalone XML: " + path.name)
    return data


def directory_sources(base):
    names = {}
    for path in base.rglob("*.xml"):
        if not path.is_symlink() and path.is_file():
            names["/Database/" + path.relative_to(base).as_posix()] = path
    needed = {sources.ROOT, *sources.TABLES.values()}
    if not needed.issubset(names):
        raise ValueError("DBList or one of its exact anchor files is missing")
    return names, {key: read_xml(names[key], base) for key in sorted(needed)}


def populate(db, base):
    db.executescript(rows.SCHEMA)
    names, anchors = directory_sources(base)
    requested = sources.index_anchors(db, anchors, names)
    sources.register_sources(db, requested, names)
    stamps = {key: hashlib.sha256(data).hexdigest() for key, data in anchors.items()}
    for key in sorted(requested & names.keys()):
        data = read_xml(names[key], base)
        stamps[key] = hashlib.sha256(data).hexdigest()
        rows.insert_table(db, key, data)
    raw = json.dumps(stamps, sort_keys=True, separators=(",", ":")).encode("utf8")
    digest = hashlib.sha256(raw).hexdigest()
    db.execute("INSERT INTO meta VALUES('directory_input_set_sha256',?)", (digest,))
    db.commit()
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("new NPC index failed SQLite integrity_check")
    return digest, len(stamps)


def build(base, output, summarize):
    base = base.resolve(strict=True)
    if not base.is_dir() or output.is_symlink() or output.exists():
        raise ValueError("expected one existing input directory and a new private output file")
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        staged = Path(work) / "npc.sqlite"
        with closing(sqlite3.connect(staged)) as db:
            stamp, count = populate(db, base)
            result = summarize(db)
        digest = hashlib.sha256(staged.read_bytes()).hexdigest()
        result.update(
            input_mode="loose_directory",
            input_set_sha256=stamp,
            input_files=count,
            index_sha256=digest,
            index_bytes=staged.stat().st_size,
        )
        os.link(staged, output)
    return result
