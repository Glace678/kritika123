# 【模块职责】独立按表结构解包静态 Buff 与属性增量，重新编码所有字段，比对 Java 生产解码器的摘要。
# 【上游入口与下游输出】供 zenith_effect_audit 使用；输入封存数据库，不输出原文、路径或商业资源。
# 【线程模型与不变量】单线程按键增序读取；计数有界、数值有限、键唯一，容器按原序、字典按键规范化。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增布局用新版本显式解析，不能吞掉尾字节，不能将识别结构等同于玩法。
"""Independent typed replay of two static effect archives."""
from collections import Counter
import hashlib
import math
import struct

from zenith_skill_archive import Cursor, closed_table, require, signed_key


def text(value):
    encoded = value.encode("utf-8")
    return struct.pack(">I", len(encoded)) + encoded


class Row(Cursor):
    def __init__(self, key, payload):
        super().__init__(payload)
        require(0 < len(payload) <= 65536 and len(payload) % 1024 == 0, "effect block")
        self.saved = bytearray(struct.pack(">iI", key, len(payload)))
        self.name = self.wide()
        require(signed_key(self.name) == key, "effect hash")

    def narrow(self):
        count = self.integer()
        require(1 <= count <= 1024, "narrow length")
        data = self.take(count)
        require(data[-1] == 0 and 0 not in data[:-1], "narrow terminator")
        return data[:-1].decode("ascii")

    def wide(self):
        value = self.string(optional=True)
        self.saved.extend(text(value))
        return value

    def read(self, layout):
        fields = struct.unpack("<" + layout, self.take(struct.calcsize("<" + layout)))
        self.saved.extend(struct.pack(">" + layout, *fields))
        for code, value in zip(layout, fields, strict=True):
            if code == "B":
                require(value in (0, 1), "boolean flag")
            elif code == "f":
                require(math.isfinite(value), "finite float")
        return fields

    def times(self, limit):
        count, = self.read("I")
        require(count <= limit, "collection count")
        return range(count)

    def mapping(self, layout):
        entries = {}
        for _ in self.times(256):
            if layout == "short":
                key = self.narrow()
                value = self.narrow()
            elif layout == "double":
                key = self.string(True)
                value, = struct.unpack("<d", self.take(8))
                require(math.isfinite(value), "finite double")
            else:
                key = self.string(True)
                value = self.string(True)
            require(key not in entries, "repeated parameter")
            entries[key] = value
        for key, value in sorted(entries.items()):
            self.saved.extend(text(key))
            if layout == "double":
                self.saved.extend(struct.pack(">d", value))
            else:
                self.saved.extend(text(value))
        return entries

    def record(self, digest):
        require(not any(self.raw[self.offset:]), "nonzero trailing data")
        self.saved.extend(struct.pack(">I", self.offset))
        digest.update(self.saved)
        return self.offset


def levels(row, stats):
    entries = {}
    for _ in row.times(256):
        rank, chance, seconds = row.read("iff")
        require(0 < rank <= 65535 and rank not in entries, "effect level")
        values = row.mapping("short")
        entries[rank] = (chance, seconds, values, row.wide())
        stats.update(levels=1, parameters=len(values))
    require(entries, "missing level")
    return entries


def visual_and_overrides(row, stats):
    for _ in row.times(32):
        for _ in range(4):
            row.wide()
        row.read("iff")
        row.wide()
        row.read("BBBB")
        stats.update(visuals=1)
    row.wide()
    for _ in row.times(32):
        row.wide()
        row.read("iiiiffi")
        row.wide()
        stats.update(overrides=1)


def buff(row, stats):
    _, category, kind, global_type, addition = (row.wide() for _ in range(5))
    _, visible, timer = row.read("fBB")
    state = row.narrow()
    row.saved.extend(text(state))
    row.wide()
    stacks, sector, death, stage, level, resurrection = row.read("iBBBBB")
    require(0 < stacks <= 65535, "stack count")
    attributes = levels(row, stats)
    visual_and_overrides(row, stats)
    row.read("B")
    gauge = row.wide()
    row.read("ii")
    for _ in range(3):
        row.wide()
    _, no_remove, no_add = row.read("fBB")
    row.wide()
    row.read("B")
    row.wide()
    row.read("iB")
    delta = row.wide()
    identity = {
        "Category": category, "BuffType": kind, "GlobalBuffType": global_type, "AddType": addition,
        "StateId": state, "MaxDuplicationCount": stacks, "ChangeHpGaugeType": gauge, "StatusDeltaInfoId": delta,
        "ShowUi": visible, "ShowUiTime": timer, "RemoveWhenSectorChanged": sector, "RemoveWhenDie": death,
        "RemoveBuffWhenStageEnd": stage, "RemoveBuffWhenLevelUp": level, "IsResurrectionBuff": resurrection,
        "CannotRemoveByScript": no_remove, "CannotAddByScript": no_add,
    }
    return identity, attributes


def delta(row, stats):
    kind, mode = row.wide(), row.wide()
    tags = row.mapping("text")
    values = row.mapping("double")
    stats.update(text_keys=len(tags), numeric_keys=len(values))
    return kind, mode, tags, values


def table(folder, name):
    decode = {"StatusDeltaInfo": delta, "BuffList": buff}[name]
    digest = hashlib.sha256()
    statistics = Counter()
    records = {}
    total = 0
    used = 0
    previous = -(1 << 31) - 1
    with closed_table(folder / (name + ".db")) as db:
        sql = f"SELECT Hash, length(SerializedBinary), substr(SerializedBinary,1,65537) FROM {name} ORDER BY Hash"
        for key, length, data in db.execute(sql):
            require(previous < key and length == len(data), "effect order or size")
            previous = key
            row = Row(key, data)
            require(row.name not in records, "ambiguous key")
            records[row.name] = decode(row, statistics)
            used += row.record(digest)
            total += length
    require(records and total >= used > 0, "empty archive")
    identity = dict(sha256=digest.hexdigest(), total=total, rows=len(records), used=used)
    return records, identity, statistics
