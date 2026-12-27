"""【模块职责】只读本工程 KD2P18 v1，按索引解压一个五秒块，保留匿名通道的未知值。
【上下游】机主指定的新格式文件和独立摘要；返回观测帧，不解析私有旧格式。
【不变量】检查文件、索引、块长及边界；最多缓存三个块，查某一秒不重放此前整场。
【修改指南】源频率和已知字段如实显示；回放不读账户、不改服务器状态。
"""

from collections import OrderedDict
import hashlib
import os
from pathlib import Path
import struct
import zlib
import zstandard as zstd

HEAD = struct.Struct(">8sBBHBBHIIQ")
ENTRY = struct.Struct(">QIIIHH")
MAGIC = b"KD2P18\x01\n"
NAMES = (
    "x_milli",
    "y_milli",
    "z_milli",
    "yaw_centideg",
    "skill_id",
    "hp",
    "mp",
    "toughness",
    "damage_received",
    "flags",
    "damage_dealt",
)
SOURCES = ("controlled_fixture", "observed_dojo", "authorized_match")
UNKNOWN = -(2**31)


def digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Values:
    def __init__(self, raw):
        self.raw = raw
        self.at = 0

    def next(self):
        value = 0
        for shift in (0, 7, 14, 21, 28):
            if self.at >= len(self.raw):
                raise ValueError("incomplete replay integer")
            b = self.raw[self.at]
            self.at += 1
            value |= (b & 127) << shift
            if not b & 128:
                return value
        raise ValueError("oversized replay integer")


def read_track(values, mask, before):
    row = list(before)
    for ch in range(len(NAMES)):
        if mask & (1 << ch):
            u = values.next()
            row[ch] += (u >> 1) ^ -(u & 1)
            if not -(2**31) <= row[ch] < 2**31:
                raise ValueError("replay channel outside int32")
    return tuple(row)


def decode(raw, actors, n):
    v = Values(raw)
    rows = [(0,) * len(NAMES) for _ in range(actors)]
    samples = []
    for i in range(n):
        tracks = v.next()
        if tracks >= 1 << actors or (i == 0 and tracks != (1 << actors) - 1):
            raise ValueError("not a complete key frame/track mask")
        for t in range(actors):
            if not tracks & (1 << t):
                continue
            mask = v.next()
            if not 0 < mask < 1 << len(NAMES) or (i == 0 and mask != (1 << len(NAMES)) - 1):
                raise ValueError("invalid replay channel mask")
            rows[t] = read_track(v, mask, rows[t])
        samples.append(tuple(rows))
    if v.at != len(raw):
        raise ValueError("unexpected trailing replay bytes")
    return tuple(samples)


class Replay:
    def __init__(self, path, expected):
        self.path = Path(path)
        if (
            self.path.is_symlink()
            or not self.path.is_file()
        ):
            raise ValueError("selected bounded KD2P18 file required")
        self.file = self.path.open("rb")
        self.cache = OrderedDict()
        try:
            self.size = os.fstat(self.file.fileno()).st_size
            if not 60 <= self.size <= 129 * 1024**2:
                raise ValueError("selected bounded KD2P18 file required")
            self.sha = hashlib.file_digest(self.file, "sha256").hexdigest()
            if self.sha != expected:
                raise ValueError("replay SHA-256 differs")
            self.file.seek(0)
            self._index(self.size)
        except BaseException:
            self.file.close()
            raise

    def _index(self, size):
        magic, src, actors, hz, ch, res, span, frames, blocks, off = HEAD.unpack(
            self.file.read(HEAD.size)
        )
        if (
            magic != MAGIC
            or src >= len(SOURCES)
            or not 1 <= actors <= 16
            or not 1 <= hz <= 120
            or ch != len(NAMES)
            or res
        ):
            raise ValueError("not the supported owned KD2P18 format")
        if (
            span != 5 * hz
            or not 1 <= frames <= 432000
            or blocks != (frames + span - 1) // span
            or off + 4 + blocks * ENTRY.size != size
        ):
            raise ValueError("invalid replay clock or index bounds")
        self.file.seek(off)
        if self.file.read(4) != b"IDX1":
            raise ValueError("missing replay index")
        index = []
        cursor = HEAD.size
        for i in range(blocks):
            start, packed, raw, crc, n, unused = ENTRY.unpack(self.file.read(ENTRY.size))
            if start != cursor or not 0 < packed <= 1100000 or not 0 < raw <= 1048576 or unused:
                raise ValueError("invalid replay block bounds")
            if n != min(span, frames - i * span):
                raise ValueError("replay block frame count differs")
            index.append((start, packed, raw, crc, n))
            cursor += packed
        if cursor != off:
            raise ValueError("replay payload overlaps its index")
        self.rate, self.actors, self.frames, self.span, self.source, self.entries = (
            hz,
            actors,
            frames,
            span,
            SOURCES[src],
            index,
        )

    def block(self, i):
        if not 0 <= i < len(self.entries):
            raise ValueError("block outside selected replay")
        if i in self.cache:
            self.cache.move_to_end(i)
            return self.cache[i]
        off, packed, nbytes, crc, n = self.entries[i]
        self.file.seek(off)
        data = self.file.read(packed)
        if zstd.frame_content_size(data) != nbytes:
            raise ValueError("Zstd replay length differs")
        raw = zstd.ZstdDecompressor().decompress(data, max_output_size=nbytes, allow_extra_data=False)
        if len(raw) != nbytes or zlib.crc32(raw) != crc:
            raise ValueError("replay payload checksum differs")
        self.cache[i] = decode(raw, self.actors, n)
        if len(self.cache) > 3:
            self.cache.popitem(last=False)
        return self.cache[i]

    def frame(self, tick):
        if not 0 <= tick < self.frames:
            raise ValueError("requested frame outside replay")
        return self.block(tick // self.span)[tick % self.span]

    def metadata(self):
        return {
            "source": self.source,
            "rate_hz": self.rate,
            "tracks": self.actors,
            "frames": self.frames,
            "keyframe_seconds": 5,
            "chunks": len(self.entries),
            "unknown": UNKNOWN,
            "channels": list(NAMES),
            "duration_ms": self.frames * 1000 / self.rate,
            "sha256": self.sha,
            "bytes": self.size,
        }

    def close(self):
        self.cache.clear()
        self.file.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
