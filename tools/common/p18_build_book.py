"""【模块职责】建立第 23 柱的独立只读攻略真值库，列出能确认和无法确认的注册数据。
【上下游】命令 build-book 接受小型原版明文包和独立摘要；生成全新私有 SQLite，供 Java 再核对。
【不变量】缺源和大小写候选永久保留；绝不写游戏目录、数据库或用户攻略；操作无外部 API。
【修改指南】表设计按引用场景组织，来源声明／实际读取名／唯一 ID／职业兼容性分别计数。
"""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from .p18_npc_sources import source_bytes
from .p18_build_sources import read_registered
from .p18_build_rows import visit
from .p18_build_presets import generate

APP = 0x50313842
SCHEMA = """
CREATE TABLE preset(role TEXT PRIMARY KEY,card TEXT NOT NULL);
CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE registry(kind TEXT PRIMARY KEY,tag TEXT,declared TEXT,listed INTEGER);
CREATE TABLE anchor(path TEXT PRIMARY KEY, bytes INTEGER, sha256 TEXT);
CREATE TABLE source(kind TEXT,declared TEXT,actual TEXT,match TEXT,bytes INTEGER,sha256 TEXT,records INTEGER,
 PRIMARY KEY(kind,declared));
CREATE TABLE native_class(id TEXT,src TEXT,class_type INTEGER,label TEXT);
CREATE TABLE class_link(class_id TEXT,src TEXT,kind TEXT,ord INTEGER,target TEXT);
CREATE TABLE skill(id TEXT,src TEXT,owner TEXT,kind TEXT,min_level INTEGER,max_rank INTEGER,sp INTEGER,
 learn_interval INTEGER,cooldown REAL,hits INTEGER,power_rate REAL,power_growth REAL,mp REAL,element TEXT,physical TEXT);
CREATE TABLE usable(id TEXT,src TEXT,class_id TEXT);
CREATE TABLE prerequisite(id TEXT,src TEXT,prior TEXT,rank INTEGER);
CREATE TABLE item(id TEXT,src TEXT,item_level INTEGER,part TEXT,category TEXT,min_level INTEGER,max_level INTEGER);
CREATE TABLE native_set(id TEXT,src TEXT);
CREATE TABLE set_member(set_id TEXT,src TEXT,item_id TEXT);
CREATE TABLE set_threshold(set_id TEXT,src TEXT,pieces INTEGER);
CREATE TABLE imprint(id TEXT,src TEXT,target_class TEXT,target_skill TEXT);
CREATE TABLE sp(class_id TEXT,src TEXT,from_level INTEGER,to_level INTEGER,per_level INTEGER);
CREATE TABLE attachment(kind TEXT,id TEXT,src TEXT);
CREATE TABLE support(kind TEXT,src TEXT,field TEXT,child_count INTEGER);
"""
INDEXES = """
CREATE INDEX class_key ON native_class(id);
CREATE INDEX link_target ON class_link(class_id,kind,target);
CREATE INDEX skill_key ON skill(id);
CREATE INDEX usable_class ON usable(class_id,id,src);
CREATE INDEX pre_skill ON prerequisite(id,src);
CREATE INDEX item_key ON item(id);
CREATE INDEX item_choose ON item(category,part,min_level);
CREATE INDEX set_key ON native_set(id);
CREATE INDEX set_items ON set_member(set_id,src);
CREATE INDEX imprint_key ON imprint(id);
CREATE INDEX imprint_by_skill ON imprint(target_class,target_skill);
CREATE INDEX points_class ON sp(class_id);
"""
KINDS = ("native_class", "skill", "item", "native_set", "imprint")


def schema(db, expected):
    db.executescript(SCHEMA)
    db.execute(f"PRAGMA application_id={APP}")
    db.execute("PRAGMA user_version=1")
    db.execute("INSERT INTO meta VALUES('source_sha256',?)", (expected,))
    db.execute("INSERT INTO meta VALUES('purpose','private_registered_nonplayer_guide_index')")


def summary(db):
    out = {}
    for table in KINDS:
        r = db.execute(f"SELECT count(*),count(DISTINCT id) FROM {table}").fetchone()
        grouped = f"SELECT count(*) n FROM {table} GROUP BY id HAVING count(*)>1"
        dup = db.execute("SELECT count(*) FROM (" + grouped + ")").fetchone()[0]
        out[table] = {"rows": r[0], "distinct": r[1], "ambiguous_ids": dup}
    q = "SELECT kind,match,count(*) FROM source GROUP BY kind,match ORDER BY kind,match"
    return {
        "tables": out,
        "sources": list(db.execute(q)),
        "sp_ranges": count(db, "sp"),
        "prerequisite_edges": count(db, "prerequisite"),
        "set_member_refs": count(db, "set_member"),
        "recognized_item_definitions": count(db, "item"),
        "verified_equipment_definitions": count(db, "item WHERE part IS NOT NULL"),
        "supplemental_defined_ids": list(db.execute("SELECT kind,count(*) FROM attachment GROUP BY kind")),
        "source_metadata_only": list(db.execute("SELECT kind,count(*) FROM support GROUP BY kind")),
    }


def count(db, e):
    return db.execute("SELECT count(*) FROM " + e).fetchone()[0]


def bake(archive, expected, target):
    if not expected:
        raise ValueError("--sha256 is required for archive input")
    return publish(target, expected, lambda db: read_registered(source_bytes(archive, expected), db, visit))


def bake_directory(directory, static, target, expected=None):
    from .p18_build_directory import directory_rows

    if static is None or not directory.is_dir() or not static.is_file():
        raise ValueError("supply --database-dir and a readable --static-db")
    if target.resolve().is_relative_to(directory.resolve()) or target.resolve() == static.resolve():
        raise ValueError("publish outside the original sources")
    return publish(target, expected, lambda db: directory_rows(directory, db), static)


def publish(target, expected, populate, static=None):
    if target.exists() or target.is_symlink():
        raise ValueError("new private destination required")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / "guide.sqlite"
        with closing(sqlite3.connect(stage)) as db:
            # An optional expectation must not change the physical bytes of a directory build.
            schema(db, "" if static is not None else expected)
            verified = populate(db)
            if static is not None:
                if expected and expected != verified:
                    raise ValueError("registered directory manifest differs from --sha256")
                expected = verified
                db.execute("UPDATE meta SET value=? WHERE key='source_sha256'", (expected,))
            db.executescript(INDEXES)
            generate(db)
            report = summary(db)
            report["reference_guides"] = count(db, "preset")
            if static is not None:
                from .p18_build_directory import static_check

                report["static_check"] = static_check(db, static)
                report["source_mode"] = "registered_loose_xml_and_read_only_static_database"
            db.commit()
        os.chmod(stage, 0o600)
        sha = hashlib.sha256(stage.read_bytes()).hexdigest()
        os.link(stage, target)
    return dict(report, index_bytes=target.stat().st_size, index_sha256=sha, source_sha256=expected)


def register(commands):
    p = commands.add_parser("build-book", help="从正常原始 XML 注册表生成私有攻略真值对照库")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path)
    source.add_argument("--database-dir", type=Path, help="原始明文 Common/Database")
    p.add_argument("--static-db", type=Path, help="目录模式下独立只读核对 jfzr_static.db")
    p.add_argument("--sha256", help="归档摘要，或可选的上次目录登记清单摘要")
    p.add_argument("--output", type=Path, required=True)
    p.set_defaults(run=run)


def run(args):
    if args.database_dir is not None:
        return bake_directory(args.database_dir, args.static_db, args.output, args.sha256)
    if args.static_db is not None:
        raise ValueError("--static-db goes with --database-dir")
    return bake(args.archive, args.sha256, args.output)
