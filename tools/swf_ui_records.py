"""Input records and byte limits for the historical read-only UI summary."""

import argparse
import collections
import hashlib
import json
import struct
import sys
import zlib
import re
from as2_graph import compact, Graph, Symbol, FunctionRef, literal
from pathlib import Path

LIMIT = 128 << 20
MAX_DEPTH = 48
MAX_ACTIONS = 3_000_000
WATCH = (
    "_level0",
    "log",
    "_level0.log",
    "_visible",
    "__set__visible",
    "RunActivate",
    "IgnoreServerTime",
    "ExternalInterface",
    "fscommand",
    "call",
    "addCallback",
    "__codexProbe",
    "main.swf",
    "FloatingHeader.swf",
    "debug.Debug.log",
    "_root.log",
    "_global.log",
    "isUiLogEnabled",
    "WriteUiLog",
    "_log",
)
CANON = {v.casefold(): v for v in WATCH}
UNKNOWN = object()


class BadMovie(ValueError):
    pass


class Cursor:
    def __init__(self, buf, pos, end):
        self.b, self.p, self.end = buf, pos, end
        if not 0 <= pos <= end <= len(buf):
            raise BadMovie("invalid subrange")

    def take(self, n):
        if n < 0 or self.p + n > self.end:
            raise BadMovie(f"truncated field at expanded offset 0x{self.p:X}")
        a = self.p
        self.p += n
        return self.b[a : self.p]

    def u8(self):
        return self.take(1)[0]

    def u16(self):
        return int.from_bytes(self.take(2), "little")

    def cstr(self):
        q = self.b.find(b"\0", self.p, self.end)
        if q < 0:
            raise BadMovie("unterminated ActionScript string")
        val = self.take(q - self.p + 1)[:-1]
        return val.decode("utf-8", errors="replace")


def expand(raw):
    if len(raw) < 14 or raw[:3] not in (b"FWS", b"CWS"):
        raise BadMovie("only FWS and zlib CWS movies are supported")
    size = struct.unpack_from("<I", raw, 4)[0]
    if not 14 <= size <= LIMIT or len(raw) > LIMIT:
        raise BadMovie("movie exceeds bounds")
    if raw[:3] == b"CWS":
        z = zlib.decompressobj()
        body = z.decompress(raw[8:], size - 8 + 1)
        if not z.eof or z.unconsumed_tail or z.unused_data:
            raise BadMovie("invalid or oversized zlib stream")
    else:
        body = raw[8:]
    if len(body) != size - 8:
        raise BadMovie("expanded size mismatch")
    return b"FWS" + raw[3:8] + body
