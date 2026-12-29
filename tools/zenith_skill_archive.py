# 【模块职责】只读拆出 SkillList 主动技能的标识、静态数值投影、逐级记录和动作引用。
# 【上游入口与下游输出】zenith_skill_parity 读取本地 SkillList、ActionList；不复制归档或展开素材。
# 【线程模型与不变量】只接收封存数据库；所有读取有边界，逐条校验标识与 32 位键，未知尾部明确计数。
# 【安全修改指南（供人类与轻量 AI 阅读）】字段顺序变更先以 XML、等级行及动作表三方对账，不可按标记跳读。
"""Inspect the observed skill layout up to (but not including) post-action metadata.

Candidate field meanings are evidence, not a native execution contract.
In particular, per-level override rows are preserved separately, never
summed with the default growth model.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
import math
from pathlib import Path
import sqlite3
import struct

DETAIL_FIELDS = (
    "MaxLevel", "MinLevelToLearn", "ConsumeMp", "Cooldown",
    "AttackPowerRate", "AttackPowerRatePerLevel", "AttackNum",
)
HEADER = struct.Struct("<8I6f5I")
LEVEL = struct.Struct("<IIifiIIf")
UINT = struct.Struct("<I")


def require(condition, field):
    if not condition:
        raise ValueError("skill audit: " + field)


def hash_id(key):
    require(bool(key) and "\0" not in key, "blank or terminated key")
    total = 0
    for unit, in struct.iter_unpack("<H", key.encode("utf-16le")):
        total = (total * 65599 + unit) & 0xffffffff
    return total


def signed_key(key):
    unsigned = hash_id(key)
    return int.from_bytes(unsigned.to_bytes(4, "little"), "little", signed=True)


@contextmanager
def closed_table(file):
    require(file.is_file() and not file.is_symlink(), "missing static database")
    for extension in ("-journal", "-wal", "-shm"):
        require(not Path(str(file) + extension).exists(), "expected a closed copy")
    uri = file.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        yield connection


class Cursor:
    def __init__(self, payload):
        require(isinstance(payload, bytes) and len(payload) <= 65536, "skill record size")
        self.raw = payload
        self.offset = 0

    def take(self, size):
        end = self.offset + size
        require(0 <= size and end <= len(self.raw), "incomplete data")
        result = self.raw[self.offset:end]
        self.offset = end
        return result

    def integer(self):
        return UINT.unpack(self.take(UINT.size))[0]

    def string(self, optional=False):
        length = self.integer()
        require(1 <= length <= 1024, "text length")
        data = self.take(length * 2)
        require(data[-2:] == b"\0\0", "text terminator")
        text = data[:-2].decode("utf-16le")
        require("\0" not in text and (text or optional), "text value")
        return text


@dataclass(frozen=True)
class Skill:
    key: str
    title: str
    detail: tuple
    start: str
    actions: tuple


@dataclass(frozen=True)
class Active:
    skill: Skill
    levels: tuple
    consumed: int
    tail: int


def active(cursor, key, title):
    require(cursor.take(23) == bytes(23), "active extension")
    row = HEADER.unpack(cursor.take(HEADER.size))
    detail = (row[0], row[3], row[8], row[13], row[14], row[15], row[16])
    require(all(math.isfinite(item) for item in row[8:14]), "numeric header")
    require(0 < row[0] <= 1024 and row[17] == 0 and row[18] <= 1024, "level bounds")
    levels = []
    previous = 0
    for _index in range(row[18]):
        values = LEVEL.unpack(cursor.take(LEVEL.size))
        require(values[0] == values[1] and values[0] > previous, "level key and order")
        require(math.isfinite(values[3]) and math.isfinite(values[7]), "numeric level")
        previous = values[0]
        levels.append(values)
    require(cursor.take(8) == bytes(8), "action boundary")
    start = cursor.string()
    count = cursor.integer()
    require(count <= 1024, "action count")
    actions = tuple(cursor.string() for index in range(count))
    skill = Skill(key, title, detail, start, actions)
    return Active(skill, tuple(levels), cursor.offset, len(cursor.raw) - cursor.offset)


def record(key_hash, payload):
    cursor = Cursor(payload)
    key = cursor.string()
    require(signed_key(key) == key_hash, "SDBM identifier")
    title = cursor.string(optional=True)
    require(cursor.take(5) == bytes.fromhex("00ffff7f7f"), "attribute header")
    cursor.string(optional=True)
    cursor.string(optional=True)
    require(cursor.take(6) == bytes.fromhex("010000000000"), "type header")
    kind = cursor.string()
    require(kind in {"ACTIVE", "PASSIVE", "SPECIAL"}, "unknown skill type")
    item = None
    if kind == "ACTIVE":
        item = active(cursor, key, title)
    return key, kind, item


def catalog(folder):
    declarations = {}
    acts = {}
    with closed_table(folder / "SkillList.db") as db:
        query = "SELECT Hash, substr(SerializedBinary,1,65537) FROM SkillList ORDER BY Hash"
        for code, contents in db.execute(query):
            name, kind, definition = record(code, contents)
            require(name not in declarations, "duplicate record")
            declarations[name] = kind
            if definition is not None:
                acts[name] = definition
    require(acts and declarations, "empty catalog")
    return declarations, acts


class ActionLookup:
    """Only count exact ClassInfo.ActionListId + action name references."""

    def __init__(self, db):
        self.db = db
        self.found = {}

    def resolves(self, group, name):
        if not name:
            return False
        key = (group, name)
        if key not in self.found:
            reference = signed_key(group + name)
            data = (name + "\0").encode("utf-16le")
            prefix = UINT.pack(len(data) // 2) + data
            query = "SELECT substr(SerializedBinary,1,?) FROM ActionList WHERE Hash=?"
            hits = self.db.execute(query, (len(prefix), reference)).fetchmany(2)
            self.found[key] = len(hits) == 1 and hits[0][0] == prefix
        return self.found[key]
