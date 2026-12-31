"""【职责】一份私有 SQLite 保管清单、BLAKE3 寻址 Zstd 块、30 个时间点和垃圾回收；不发网络。
【上下游】输入仅为已限定单角色的稳定记录；每次恢复同时校验分块与整个 SHA-256。
【不变量】SQLite FULL 同步；对象、索引、引用、30 份滚动与回收在同一事务提交，外部文件不删。
【修改指南】CRC 仅用于内容定义的记录边界，绝非安全校验；完整性使用标准 BLAKE3 和 SHA-256 库。
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import sqlite3
import zlib
from .p18_save_projection import LIMIT, digest

APP = 0x50315356
MIN = 8 * 1024
TARGET = 24 * 1024
MAX = 48 * 1024
EXTRA_MAX = MAX + 96 * 1024


def libraries():
    try:
        from blake3 import blake3
        import zstandard
    except ImportError as err:
        raise ValueError(
            "save-vault requires the published blake3 and zstandard packages"
        ) from err
    return blake3, zstandard


def prepare(path):
    path = Path(path)
    if path.is_symlink() or not path.parent.is_dir() or path.parent.is_symlink():
        raise ValueError("select an existing private directory and regular vault file")
    fresh = False
    created = None
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        created = os.fstat(fd)
        os.close(fd)
        fresh = True
    except FileExistsError:
        if not path.is_file():
            raise ValueError("not an ordinary owner vault")
    db = None
    try:
        db = sqlite3.connect(path, timeout=3, isolation_level=None)
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        if fresh:
            db.executescript(f"""BEGIN IMMEDIATE; PRAGMA application_id={APP}; PRAGMA user_version=1;
              CREATE TABLE chunk(h TEXT PRIMARY KEY,raw_size INTEGER NOT NULL,packed BLOB NOT NULL) WITHOUT ROWID;
              CREATE TABLE snapshot(id INTEGER PRIMARY KEY AUTOINCREMENT,owner INTEGER NOT NULL,utc TEXT NOT NULL,
                    sha256 TEXT NOT NULL,raw_size INTEGER NOT NULL);
              CREATE INDEX recent ON snapshot(owner,id DESC);
              CREATE TABLE part(snap INTEGER REFERENCES snapshot(id) ON DELETE CASCADE,pos INTEGER NOT NULL,
                 h TEXT NOT NULL REFERENCES chunk(h),PRIMARY KEY(snap,pos)) WITHOUT ROWID;
              CREATE INDEX used ON part(h); COMMIT;""")
        if (
            db.execute("PRAGMA application_id").fetchone()[0] != APP
            or db.execute("PRAGMA user_version").fetchone()[0] != 1
        ):
            raise ValueError("selected file is not a Phase 18 private save vault")
        return db
    except BaseException:
        if db is not None:
            db.close()
        if fresh and path.exists() and os.path.samestat(created, path.stat(follow_symlinks=False)):
            path.unlink()
        raise


@contextmanager
def transaction(db, write=False):
    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield
        db.commit()
    except BaseException as failure:
        try:
            db.rollback()
        except sqlite3.Error as rollback_failure:
            failure.add_note(f"Save transaction rollback failed: {rollback_failure}")
        raise


def chunks(lines):
    buf = bytearray()
    for row in lines:
        if len(row) > 96 * 1024:
            raise ValueError("oversized owner record")
        buf.extend(row)
        if len(buf) < MIN:
            continue
        # The boundary follows record content; insertion usually stabilizes at the next anchor.
        anchor = zlib.crc32(row) & 63
        if len(buf) >= MAX or (len(buf) >= TARGET and anchor < 4) or anchor == 0:
            yield bytes(buf)
            buf.clear()
    if buf:
        yield bytes(buf)


def equal_chunk(previous, raw, zstd):
    n, compressed = previous
    if n != len(raw) or zstd.frame_content_size(compressed) != n:
        return False
    return (
        zstd.ZstdDecompressor().decompress(
            compressed, max_output_size=n, allow_extra_data=False
        )
        == raw
    )


def pack(db, owner, lines):
    b3, zstd = libraries()
    codec = zstd.ZstdCompressor(level=6, threads=0, write_content_size=True)
    raw_size = sum(map(len, lines))
    if not 0 < raw_size <= LIMIT:
        raise ValueError("save size outside the supported range")
    sha = digest(lines)
    added = written = used = 0
    with transaction(db, True):
        now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        cursor = db.execute(
            "INSERT INTO snapshot(owner,utc,sha256,raw_size) VALUES(?,?,?,?)",
            (owner, now, sha, raw_size),
        )
        if cursor.rowcount != 1:
            raise sqlite3.IntegrityError("save snapshot was not stored")
        snap = cursor.lastrowid
        expected_parts = []
        for i, raw in enumerate(chunks(lines)):
            key = b3(raw).hexdigest()
            size, stored_sha = store_chunk(db, raw, key, codec, zstd)
            written += size
            added += bool(size)
            insert = db.execute("INSERT INTO part VALUES(?,?,?)", (snap, i, key))
            if insert.rowcount != 1:
                raise sqlite3.IntegrityError("save snapshot part was not stored")
            expected_parts.append((i, key, len(raw), stored_sha))
            used += 1
        rotate_snapshots(db, owner)
        confirm_snapshot(db, snap, (owner, now, sha, raw_size), expected_parts)
    return dict(
        snapshot=snap,
        owner=owner,
        sha256=sha,
        logical_bytes=raw_size,
        new_compressed_payload_bytes=written,
        new_chunks=added,
        chunks=used,
        scope="private character gameplay only; no cloud upload",
    )


def store_chunk(db, raw, key, codec, zstd):
    previous = db.execute("SELECT raw_size,packed FROM chunk WHERE h=?", (key,)).fetchone()
    if previous is not None:
        if not equal_chunk(previous, raw, zstd):
            raise ValueError("existing immutable save chunk differs")
        return 0, hashlib.sha256(previous[1]).digest()
    blob = codec.compress(raw)
    insert = db.execute("INSERT INTO chunk VALUES(?,?,?)", (key, len(raw), blob))
    if insert.rowcount != 1:
        raise sqlite3.IntegrityError("immutable save chunk was not stored")
    return len(blob), hashlib.sha256(blob).digest()


def confirm_snapshot(db, snap, expected_header, expected_parts):
    # The receipt describes committed bytes, including SQLite-triggered changes to an earlier insert.
    header = db.execute(
        "SELECT owner,utc,sha256,raw_size FROM snapshot WHERE id=?", (snap,)
    ).fetchone()
    if header != expected_header:
        raise sqlite3.IntegrityError("save snapshot readback differs")
    query = (
        "SELECT p.pos,c.h,c.raw_size,c.packed FROM part p JOIN chunk c ON p.h=c.h "
        "WHERE p.snap=? ORDER BY p.pos"
    )
    actual = [
        (pos, key, size, hashlib.sha256(blob).digest())
        for pos, key, size, blob in db.execute(query, (snap,))
    ]
    if actual != expected_parts:
        raise sqlite3.IntegrityError("save snapshot part readback differs")


def rotate_snapshots(db, owner):
    db.execute(
        "DELETE FROM snapshot WHERE owner=? AND id NOT IN "
        "(SELECT id FROM snapshot WHERE owner=? ORDER BY id DESC LIMIT 30)",
        (owner, owner),
    )
    excess = db.execute(
        "SELECT 1 FROM snapshot WHERE owner=? LIMIT 1 OFFSET 30", (owner,)
    ).fetchone()
    if excess is not None:
        raise sqlite3.IntegrityError("save vault rotation exceeded 30 retained snapshots")
    orphan = "NOT EXISTS(SELECT 1 FROM part WHERE part.h=chunk.h)"
    db.execute("DELETE FROM chunk WHERE " + orphan)
    if db.execute("SELECT 1 FROM chunk WHERE " + orphan + " LIMIT 1").fetchone():
        raise sqlite3.IntegrityError("save vault retained an orphan chunk")


def unpack(db, owner, snap):
    with transaction(db):
        return read_snapshot(db, owner, snap)


def read_snapshot(db, owner, snap):
    # Export can verify and stream the same SQLite read snapshot without reopening it.
    b3, zstd = libraries()
    decomp = zstd.ZstdDecompressor()
    buf = bytearray()
    row = db.execute(
        "SELECT sha256,raw_size FROM snapshot WHERE owner=? AND id=?", (owner, snap)
    ).fetchone()
    if not row or not 0 < row[1] <= LIMIT:
        raise ValueError("no retained owner snapshot with that id and size")
    q = "SELECT p.pos,c.h,c.raw_size,c.packed FROM part p JOIN chunk c ON p.h=c.h WHERE p.snap=? ORDER BY p.pos"
    for expected, (pos, key, size, blob) in enumerate(db.execute(q, (snap,))):
        if pos != expected or not 0 < size <= EXTRA_MAX or len(buf) + size > row[1]:
            raise ValueError("invalid chunk geometry")
        if zstd.frame_content_size(blob) != size:
            raise ValueError("unexpected declared frame size")
        data = decomp.decompress(blob, max_output_size=size, allow_extra_data=False)
        if len(data) != size or b3(data).hexdigest() != key:
            raise ValueError("chunk does not match BLAKE3")
        buf.extend(data)
    if len(buf) != row[1] or hashlib.sha256(buf).hexdigest() != row[0]:
        raise ValueError("whole owner save SHA-256 differs")
    return bytes(buf), row[0]
