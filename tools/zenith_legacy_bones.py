# 【模块职责】严格读取业主旧版 FE124 骨骼四列封套，给预加载诊断提供结构证据。
# 【上游入口与下游输出】只接收外部清单已验证的只读字节；返回骨骼名、层级、矩阵及未释义列。
# 【线程模型与不变量】无可变全局状态；不允许交叉引用、不重排节点、不接受未消费字节。
# 【安全修改指南】不得把锚点结构当作可见性/渲染成功；FE125、FE126 不是这个格式。

from dataclasses import dataclass
from hashlib import sha256
import math
import struct

from p9_sb4 import chunk_name_hash as field

MAX_BYTES = 16 << 20
MAX_JOINTS = 65535
VERSION = 0xFE124
MATRIX_FIELD = 0xD3BE6D
EXTRA_FIELD = 0x357DAD6
COLUMNS = (field("Names"), MATRIX_FIELD, field("Hierarchy"), EXTRA_FIELD)
ARRAY = struct.pack("<III", field("array"), 0, 0)
MATRIX = struct.pack("<III", field("float4x4"), 0, 0)


def require(valid, reason):
    if not valid:
        raise ValueError(reason)


class Cursor:
    def __init__(self, blob):
        self.blob = memoryview(blob)
        self.index = 0

    def take(self, size):
        end = self.index + size
        require(size >= 0 and end <= len(self.blob), "short bone record")
        result = self.blob[self.index:end]
        self.index = end
        return result

    def number(self):
        return struct.unpack("<I", self.take(4))[0]

    def section(self, expected):
        require(self.number() == expected, "wrong field or order")
        return self.take(self.number())

    def done(self):
        return self.index == len(self.blob)


def name(raw):
    require(4 <= len(raw) <= 4096 and len(raw) % 2 == 0, "invalid UTF-16 label extent")
    value = bytes(raw).decode("utf-16le")
    require(value.endswith("\0") and "\0" not in value[:-1], "expected one terminator")
    return value[:-1]


def matrix(raw):
    reader = Cursor(raw)
    require(reader.take(len(MATRIX)) == MATRIX, "missing matrix descriptor")
    values = []
    for row in range(1, 5):
        data = reader.section(field("Row" + str(row)))
        require(len(data) == 16, "bad matrix row extent")
        values.extend(struct.unpack("<4f", data))
    require(reader.done() and all(map(math.isfinite, values)), "invalid matrix body")
    require(values[3::4] == [0, 0, 0, 1], "unrecognized homogeneous column")
    return tuple(values)


def parent(raw):
    require(len(raw) == 4, "bad parent extent")
    return struct.unpack("<i", raw)[0]


def extra(raw):
    require(len(raw) == 2, "unknown extra extent")
    return bytes(raw)


def column(reader, key, decode):
    group = Cursor(reader.section(key))
    require(group.take(len(ARRAY)) == ARRAY, "bad field envelope")
    entries = []
    while not group.done():
        require(len(entries) < MAX_JOINTS, "too many joints")
        entries.append(decode(group.section(field("item"))))
    return tuple(entries)


@dataclass(frozen=True)
class Skeleton:
    labels: tuple
    matrices: tuple
    parents: tuple
    extra_words: tuple
    version: int

    def evidence(self):
        opaque = b"".join(self.extra_words)
        return dict(joints=len(self.labels), roots=self.parents.count(-1), version=self.version,
                    opaque_column_sha256=sha256(opaque).hexdigest(), matrix_semantics_certified=False,
                    all_fields_certified=False, runtime_visibility="unknown", formal_acceptance=False)


def read_bone(data):
    require(type(data) is bytes and 24 <= len(data) <= MAX_BYTES, "bad bone extent")
    file = Cursor(data)
    require(file.number() == VERSION, "not FE124")
    reader = Cursor(file.section(field("Skeleton")))
    require(file.done(), "unaccounted outer bytes")
    require(reader.number() == field("Skeleton") and reader.number() == 0, "invalid nested header")
    version = reader.number()
    require(version in (2, 3), "unrecognized skeleton version")
    columns = [column(reader, key, parse) for key, parse in zip(COLUMNS, (name, matrix, parent, extra))]
    require(reader.done(), "unaccounted body bytes")
    result = Skeleton(*columns, version)
    size = len(result.labels)
    require(size and len(set(result.labels)) == size, "missing or repeated label")
    require(all(len(c) == size for c in columns), "skeleton columns have different lengths")
    for index, ancestor in enumerate(result.parents):
        require(-1 <= ancestor < index, "parent must precede its child or mark a root")
    return result
