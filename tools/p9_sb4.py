"""Bounded field vector reader and writer for documented FE126/SB4 asset data."""

from dataclasses import dataclass
from struct import unpack_from, pack
from types import SimpleNamespace


class AllmError(ValueError):
    pass


def chunk_name_hash(name):
    h = 0
    encoded = name.encode("utf-16le")
    for n in range(0, len(encoded), 2):
        h = (h * 31 + unpack_from("<H", encoded, n)[0] % 31) % 64000000
    return h


@dataclass
class Entry:
    name_hash: int
    field4: int
    vec_a: tuple
    vec_b: tuple


@dataclass
class Node:
    entries: list
    children: list

    def field(self, name):
        h = chunk_name_hash(name)
        return next((e for e in self.entries if e.name_hash == h), None)

    def child(self, name, index=0):
        item = self.field(name)
        if not item or index >= len(item.vec_b):
            return None
        return self.children[item.vec_b[index]]

    def dump(self):
        out = bytearray(pack("<I", len(self.entries)))
        for field in self.entries:
            n = len(field.vec_a)
            if n != len(field.vec_b):
                raise AllmError("SB4 vector cardinality")
            out += pack(f"<{3 + 2 * n}I", field.name_hash, field.field4, n, *field.vec_a, *field.vec_b)
        out += pack("<I", len(self.children))
        for child in self.children:
            out += child.dump()
        return out


def parse_structured(data):
    v, offset = unpack_from("<II", data)
    if v != 0xFE126 or not 20 <= offset <= len(data) - 8:
        raise AllmError("invalid FE126 envelope")
    return SimpleNamespace(version=v, field2=offset)


def parse_sb4_node(data, start):
    at = start

    def get(n):
        nonlocal at
        if not 0 <= n <= min(1000000, (len(data) - at) // 4):
            raise AllmError(f"invalid vector count at {at}: {n}")
        v = unpack_from(f"<{n}I", data, at)
        at += 4 * n
        return v

    def walk(depth):
        if depth > 48:
            raise AllmError("SB4 nesting")
        fields = []
        for _ in range(get(1)[0]):
            name, flag, n = get(3)
            a, b = get(n), get(n)
            if any(not 8 <= offset < start for offset in a):
                raise AllmError(f"invalid data offset at {at}: {a[:3]}")
            fields.append(Entry(name, flag, a, b))
        return Node(fields, [walk(depth + 1) for _ in range(get(1)[0])])

    return walk(0), at
