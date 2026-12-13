#!/usr/bin/env python3
"""Inspect split GKPA metadata. Plain index records: names and metadata; opaque index:
framing metadata only. Never reads data payloads, extracts files or decodes protected records.
"""

import argparse
import json
import struct
from pathlib import Path

MAX_INDEX = 64 << 20
MAX_RECORDS = 100_000
MAX_DEPTH = 48
MAX_NAME = 4096


class BadArchive(ValueError):
    pass


class Reader:
    def __init__(self, buf, pos):
        self.b = buf
        self.p = pos

    def get(self, n):
        if n < 0 or n > len(self.b) - self.p:
            raise BadArchive(f"truncated index at 0x{self.p:X}")
        i = self.p
        self.p += n
        return self.b[i : self.p]

    def uint(self, n):
        return int.from_bytes(self.get(n), "little")

    def name(self):
        count = self.uint(2)
        if count > MAX_NAME:
            raise BadArchive("name limit exceeded")
        s = self.get(2 * count).decode("utf-16le")
        if "\0" in s:
            raise BadArchive("embedded NUL in name")
        return s


def read_plain_files(r, full, leaves, versioned, data_size, add, join):
    for _ in range(leaves):
        at = r.p
        if r.get(4) != b"FGKP":
            raise BadArchive("expected file record signature")
        version = r.uint(2) if versioned else 0
        if version > 4:
            raise BadArchive("unsupported file record version")
        if version >= 4:
            r.get(1)
        r.get(5)
        offset, length0, length1 = r.uint(4), r.uint(4), r.uint(4)
        r.get(4)
        r.get(4)
        if version >= 1:
            r.get(4)
        label = join(full, r.name())
        if data_size is not None and offset > data_size:
            raise BadArchive("data offset beyond paired file")
        add(
            {
                "kind": "file",
                "label": label,
                "index_offset": at,
                "data_offset": offset,
                "length_fields": [length0, length1],
                "version": version,
            }
        )
    return leaves


def read_plain_index(r, versioned, data_size, add, join, total_records):
    files = 0
    dirs = 0

    def plain_dir(parent, depth):
        nonlocal files, dirs
        if depth > MAX_DEPTH:
            raise BadArchive("directory depth limit")
        at = r.p
        if r.get(4) != b"DGKP":
            raise BadArchive("expected directory record signature")
        version = r.uint(2) if versioned else 0
        if version > 4:
            raise BadArchive("unsupported directory record version")
        children, leaves = r.uint(4), r.uint(4)
        if children + leaves > MAX_RECORDS - total_records():
            raise BadArchive("declared record count limit")
        name = r.name()
        full = join(parent, name)
        if len(full) > MAX_NAME * 2:
            raise BadArchive("combined directory label limit")
        dirs += 1
        add(
            {
                "kind": "directory",
                "label": full,
                "index_offset": at,
                "subdirectories": children,
                "files": leaves,
                "version": version,
            }
        )
        for _ in range(children):
            plain_dir(full, depth + 1)
        files += read_plain_files(r, full, leaves, versioned, data_size, add, join)

    plain_dir("", 0)
    return files, dirs


def index_info(buf, data_head=None, data_size=None, require_names=False, limit=200):
    if len(buf) > MAX_INDEX or len(buf) < 20 or buf[:6] != b"GKPA\x04\x00":
        raise BadArchive("only split GKPA v4 index headers supported")
    start, framed, pair, versioned = struct.unpack_from("<QBIB", buf, 6)
    if not 20 <= start < len(buf) or framed not in (0, 1) or versioned not in (0, 1):
        raise BadArchive("invalid index offset or unrecognised mode flags")
    if data_head is not None:
        if len(data_head) != 10 or data_head[:6] != b"GKPA\x03\x00":
            raise BadArchive("expected split data header v3")
        if int.from_bytes(data_head[6:], "little") != pair:
            raise BadArchive("index/data pair id mismatch")
    if not 0 <= limit <= MAX_RECORDS:
        raise BadArchive("invalid preview limit")
    r = Reader(buf, start)
    entries = []
    count = 0
    files = 0
    dirs = 0

    def add(row):
        nonlocal count
        count += 1
        if count > MAX_RECORDS:
            raise BadArchive("record count limit")
        if len(entries) < limit:
            entries.append(row)

    def join(parent, child):
        # Only display a JSON label. Never use archive-supplied names as filesystem paths.
        return parent + "/" + child if parent else child

    if framed:
        if require_names:
            raise BadArchive("wrapped index: names unavailable; use a plaintext index from the owner")
        while r.p < len(buf):
            at = r.p
            n = r.uint(4)
            if n < 1 or n > len(buf) - r.p:
                raise BadArchive(f"invalid wrapped record length at 0x{at:X}")
            # Skip opaque bytes without inspecting, decoding or exposing them.
            r.p += n
            add({"kind": "opaque-record", "index_offset": at, "stored_bytes": n})
    else:
        files, dirs = read_plain_index(r, versioned, data_size, add, join, lambda: count)
    if r.p != len(buf):
        raise BadArchive("unparsed trailing bytes")
    return {
        "index_version": 4,
        "index_bytes": len(buf),
        "data_bytes": data_size,
        "pair_verified": data_head is not None,
        "index_offset": start,
        "mode": "opaque-framed" if framed else "plain",
        "names_available": not bool(framed),
        "records": count,
        "directories": None if framed else dirs,
        "files": None if framed else files,
        "shown": len(entries),
        "entries": entries,
    }


def inspect(path, paired=None, require_names=False, limit=200):
    if path.suffix.lower() == ".alp":
        if paired:
            raise BadArchive("for explicit pairing pass .alph as the primary input")
        paired = path
        path = path.with_suffix(".alph")
    elif path.suffix.lower() != ".alph":
        raise BadArchive("expected local .alph or .alp")
    if not path.is_file() or not 20 <= path.stat().st_size <= MAX_INDEX:
        raise BadArchive("missing or oversized index")
    data_head = None
    data_size = None
    if paired is None and path.with_suffix(".alp").is_file():
        paired = path.with_suffix(".alp")
    if paired is not None:
        if not paired.is_file():
            raise BadArchive("missing data companion")
        data_size = paired.stat().st_size
        with paired.open("rb") as f:
            data_head = f.read(10)
    return index_info(path.read_bytes(), data_head, data_size, require_names, limit)


def self_test():
    pair = 7
    data = b"GKPA" + struct.pack("<HI", 3, pair)
    header = lambda framed: b"GKPA" + struct.pack("<HQBIB", 4, 20, framed, pair, 1)

    def name(s):
        return struct.pack("<H", len(s.encode("utf-16le")) // 2) + s.encode("utf-16le")

    d = lambda n, a, b: b"DGKP" + struct.pack("<HII", 1, a, b) + name(n)
    f = b"FGKP" + struct.pack("<HB5xIIIHHII", 4, 0, 10, 3, 3, 0, 0, 0, 0) + name("note.txt")
    plain = header(0) + d("", 1, 0) + d("界面", 0, 1) + f
    p = index_info(plain, data, 13)
    assert p["files"] == 1 and p["directories"] == 2 and p["entries"][-1]["label"] == "界面/note.txt"
    opaque = header(1) + struct.pack("<I", 4) + b"test"
    assert index_info(opaque, data, 10, limit=0)["records"] == 1
    invalid = [
        (plain[:-1], data, False),
        (plain + b".", data, False),
        (opaque[:-1], data, False),
        (opaque, data, True),
        (opaque, b"GKPA\x03\x00" + bytes(4), False),
        (header(0) + b"junk", data, False),
        (header(0) + d("", MAX_RECORDS, 1), data, False),
        (b"GKPA\x07\0" + plain[6:], data, False),
        (header(1) + struct.pack("<I", 0), data, False),
    ]
    for bad, head, names in invalid:
        try:
            index_info(bad, head, 13, require_names=names)
        except (BadArchive, UnicodeError):
            pass
        else:
            raise AssertionError("accepted invalid index")
    return {
        "self_test": True,
        "cases": [
            "plain Unicode hierarchy",
            "pair check",
            "opaque framing",
            "no payload reads",
            "invalid sizes and versions rejected",
        ],
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("path", type=Path, nargs="?")
    p.add_argument("--data", type=Path)
    p.add_argument("--limit", type=int, default=200)
    p.add_argument("--require-names", action="store_true")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    if not a.path and not a.self_test:
        p.error("use --self-test or supply a local archive path")
    try:
        out = self_test() if a.self_test else {}
        if a.path:
            out["index"] = inspect(a.path, a.data, a.require_names, a.limit)
        print(json.dumps(out, ensure_ascii=True, indent=2))
    except (OSError, ValueError, struct.error) as e:
        p.exit(2, f"inspection refused: {e}\n")


if __name__ == "__main__":
    main()
