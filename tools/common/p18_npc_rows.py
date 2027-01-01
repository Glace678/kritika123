"""【模块职责】保留原版 NPC 决策条件的顺序、原值和来源，不推想碰撞盒或受击帧。
【上下游】解析一份已注册的 NPC XML，写入单连接、无玩家资料的派生 SQLite。
【不变量】缺字段保留为空；未识别对象、缺正本和解析异常不能冒充成功解析。
【修改指南】遇到新原生类型先保留统计，再按真实字段单独支持。
"""

from collections import Counter
import hashlib
from xml.etree import ElementTree as ET

NORMAL = "Apple::Sdb::Npc"
NAMED = "Apple::Sdb::NamedNpc"
BAND = "Apple::StaticDatabase::Npc::ActionCondition"
CHOICE = BAND + "::ProbabilityTable"

SCHEMA = """
PRAGMA application_id=1345402958;
PRAGMA user_version=1;
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE registry(family TEXT,ord INTEGER,path TEXT,alias TEXT,stem TEXT,loose_exact INTEGER,PRIMARY KEY(family,ord)) WITHOUT ROWID;
CREATE INDEX reg_stem ON registry(family,stem);
CREATE TABLE signal(family TEXT,ord INTEGER,id TEXT,PRIMARY KEY(family,ord)) WITHOUT ROWID;
CREATE TABLE source(path TEXT PRIMARY KEY,actual TEXT,match TEXT,bytes INTEGER,sha256 TEXT,parse TEXT) WITHOUT ROWID;
CREATE TABLE npc(source TEXT,ord INTEGER,id TEXT,kind TEXT,rank TEXT,action_list TEXT,default_action TEXT,sight TEXT,radius TEXT,height TEXT,base_id TEXT,
PRIMARY KEY(source,ord)) WITHOUT ROWID;
CREATE INDEX npc_name ON npc(id);
CREATE TABLE band(source TEXT,npc_ord INTEGER,ord INTEGER,distance TEXT,PRIMARY KEY(source,npc_ord,ord)) WITHOUT ROWID;
CREATE TABLE choice(source TEXT,npc_ord INTEGER,band_ord INTEGER,ord INTEGER,action_id TEXT,probability TEXT,PRIMARY KEY(source,npc_ord,band_ord,ord)) WITHOUT ROWID;
CREATE TABLE type_count(source TEXT,kind TEXT,n INTEGER,PRIMARY KEY(source,kind)) WITHOUT ROWID;
"""


def value(row, field):
    item = row.find(field)
    return None if item is None else item.get("value")


def insert_table(db, path, data):
    sha = hashlib.sha256(data).hexdigest()
    try:
        root = ET.fromstring(data)
    except ET.ParseError as problem:
        line, col = problem.position
        db.execute(
            "UPDATE source SET bytes=?,sha256=?,parse=? WHERE path=?",
            (len(data), sha, f"xml_error:{line}:{col}", path),
        )
        return sha
    census = Counter()
    ordinal = 0
    for group in root:
        for item in group.findall("item"):
            kind = item.get("type", "")
            census[kind] += 1
            if kind in (NORMAL, NAMED):
                insert_actor(db, path, ordinal, item, kind)
            ordinal += 1
    db.executemany("INSERT INTO type_count VALUES(?,?,?)", ((path, k, v) for k, v in sorted(census.items())))
    db.execute("UPDATE source SET bytes=?,sha256=?,parse='parsed' WHERE path=?", (len(data), sha, path))
    return sha


def insert_actor(db, path, ord_, item, kind):
    fields = (
        "Id",
        "Rank",
        "ActionListId",
        "DefaultActionId",
        "Sight",
        "CollisionShape/Radius",
        "CollisionShape/Height",
        "BaseNpcId",
    )
    key, rank, action, default, sight, rad, height, base = (value(item, name) for name in fields)
    db.execute(
        "INSERT INTO npc VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (path, ord_, key, kind, rank, action, default, sight, rad, height, base),
    )
    for index, band in enumerate(item.findall("ActionConditions/item")):
        if band.get("type") == BAND:
            insert_band(db, path, ord_, index, band)


def insert_band(db, path, npc, idx, band):
    db.execute("INSERT INTO band VALUES(?,?,?,?)", (path, npc, idx, value(band, "Distance")))
    for number, row in enumerate(band.findall("ProbabilityTables/item")):
        if row.get("type") == CHOICE:
            db.execute(
                "INSERT INTO choice VALUES(?,?,?,?,?,?)",
                (path, npc, idx, number, value(row, "ActionId"), value(row, "Probability")),
            )
