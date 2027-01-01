# 【模块职责】按小端格式写出和只读映射 32 字节定长槽；冲突资源只作诊断，绝不选错版本。
# 【上游入口与下游输出】输入逻辑路径、归档号、偏移、长度、编码及可选内容校验；查询不访问目录树。
# 【线程模型与不变量】打开时核验头、范围与 SHA；CRC 未知标志和冲突标志不得被用于加载实际内容。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改布局须同步原生读取端和已知向量，检查同名冲突与未知键，不发布私有索引。
from array import array
from dataclasses import dataclass
import hashlib
import mmap
from pathlib import Path
import struct

from .chd_hash import canonical, crc32c, key_hash, xxh64
from .chd_layout import BLOCK, ESCAPE, address, construct, parts


MAGIC = b"ZCHD14\0\2"
HEADER = struct.Struct("<8s6I32s")
SLOT = struct.Struct("<QQIIHBBI")
WORD = struct.Struct("<I")
STORED = 0
LZ4 = 1
INDEX_ONLY = 254
CONFLICT = 255
WITH_CRC = 1


@dataclass(frozen=True)
class Record:
    offset: int
    stored: int
    decoded: int
    archive: int
    codec: int
    flags: int
    checksum: int

    def validate(self, archives):
        if self.codec == CONFLICT:
            if self != BLOCKED:
                raise ValueError("invalid conflict record")
        else:
            if self.codec not in {STORED, LZ4, INDEX_ONLY} or not 0 <= self.archive < archives:
                raise ValueError("unknown source")
            if self.codec == INDEX_ONLY and (self.flags or self.checksum):
                raise ValueError("cannot attest content from names alone")
            if self.codec != INDEX_ONLY and self.flags != WITH_CRC:
                raise ValueError("cannot serve unchecked assets")
            if self.codec == STORED and self.stored != self.decoded:
                raise ValueError("uncompressed length mismatch")

    def pack(self, hashed, archives):
        self.validate(archives)
        return SLOT.pack(hashed, self.offset, self.stored, self.decoded, self.archive,
                         self.codec, self.flags, self.checksum)


BLOCKED = Record(0, 0, 0, 65535, CONFLICT, 0, 0)


def dimensions(total, exceptions, rare):
    buckets = (total + 3) // 4
    blocks = (buckets + BLOCK - 1) // BLOCK
    position = HEADER.size + buckets + (blocks + 1) * WORD.size + exceptions + 8 * rare
    return buckets, (position + 63) & ~63


def serialize(keys, records, archives):
    if not 0 < archives <= 65535 or len(keys) != len(records):
        raise ValueError("invalid archive count or incomplete domain")
    hashed = [xxh64(k.encode("utf-8")) for k in keys]
    labels, exceptions, rare, salt, assigned = construct(hashed)
    total = len(assigned)
    buckets, start = dimensions(total, exceptions, rare)
    body = bytearray(labels)
    body += bytes(start - HEADER.size - len(body))
    for ordinal in assigned:
        body += records[ordinal].pack(hashed[ordinal], archives)
    header = HEADER.pack(MAGIC, total, buckets, exceptions, salt, start, archives, bytes(32))
    digest = hashlib.sha256(header[:32])
    digest.update(body)
    return header[:32] + digest.digest() + body


def build(entries, archives, output):
    items = {}
    for name, record in entries:
        logical = canonical(name)
        if logical in items:
            raise ValueError("duplicate key requires explicit disambiguation")
        items[logical] = record
    keys = sorted(items)
    raw = serialize(keys, [items[k] for k in keys], archives)
    output = Path(output)
    with output.open("xb") as stream:
        stream.write(raw)
    with Index(output) as index:
        proof = index.prove(items)
    proof.update(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
    return proof


class Index:
    def __init__(self, path):
        with Path(path).open("rb") as fd:
            if not HEADER.size <= fd.seek(0, 2) <= 160 << 20:
                raise ValueError("index size")
            self.data = mmap.mmap(fd.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            self.read_header()
        except Exception:
            self.data.close()
            raise

    def read_header(self):
        magic, total, count, over, salt, offset, archives, digest = HEADER.unpack_from(self.data)
        if magic != MAGIC or not 1 <= total <= 4_000_000 or not 1 <= archives <= 65535:
            raise ValueError("invalid index header")
        directory = HEADER.size + count + 4 * ((count + BLOCK - 1) // BLOCK)
        if count != (total + 3) // 4 or directory + 4 > len(self.data):
            raise ValueError("invalid buckets")
        rare = WORD.unpack_from(self.data, directory)[0]
        if (count, offset) != dimensions(total, over, rare) or over > count or salt >= 64 or rare > over:
            raise ValueError("unexpected layout")
        if len(self.data) != offset + SLOT.size * total:
            raise ValueError("index length mismatch")
        check = hashlib.sha256(self.data[:32])
        check.update(self.data[HEADER.size:])
        if check.digest() != digest:
            raise ValueError("index digest mismatch")
        self.total = total
        self.count = count
        self.salt = salt
        self.start = offset
        self.archives = archives
        self.overflow = over
        self.ranks = HEADER.size + count
        self.extra = directory + 4
        self.rare = self.read_rare(self.extra + over, rare)
        self._seeds = self.decode_displacements()

    def read_rare(self, offset, count):
        result = {}
        last = -1
        for n in range(count):
            bucket, seed = struct.unpack_from("<II", self.data, offset + n * 8)
            if not last < bucket < self.count or seed < ESCAPE + (255 << 5):
                raise ValueError("invalid extended seed")
            result[bucket] = seed
            last = bucket
        return result

    def decode_displacements(self):
        # 至多一百万桶；每桶占四字节。原索引与校验和不变。
        seeds = array("I")
        if seeds.itemsize != 4:
            raise ValueError("native uint32 required")
        seeds = array("I", [0]) * self.count
        rank = 0
        seen_rare = 0
        for group in range(0, self.count, BLOCK):
            if WORD.unpack_from(self.data, self.ranks + 4 * (group // BLOCK))[0] != rank:
                raise ValueError("seed rank mismatch")
            for bucket in range(group, min(group + BLOCK, self.count)):
                seed = self.data[HEADER.size + bucket]
                if seed >= ESCAPE:
                    seed, rank, seen_rare = self.decode_extended(bucket, seed, rank, seen_rare)
                seeds[bucket] = seed
        if rank != self.overflow or seen_rare != len(self.rare):
            raise ValueError("overflow count mismatch")
        return memoryview(seeds).toreadonly()

    def decode_extended(self, bucket, seed, rank, seen_rare):
        if rank >= self.overflow:
            raise ValueError("overflow count mismatch")
        high = self.data[self.extra + rank]
        if high != 255:
            return seed + (high << 5), rank + 1, seen_rare
        if bucket not in self.rare:
            raise ValueError("missing extended seed")
        return self.rare[bucket], rank + 1, seen_rare + 1

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.data.close()

    def displacement(self, bucket):
        seed = self.data[HEADER.size + bucket]
        if seed < ESCAPE:
            return seed
        group = bucket // BLOCK
        rank = WORD.unpack_from(self.data, self.ranks + group * 4)[0]
        rank += sum(b >= ESCAPE for b in self.data[HEADER.size + group * BLOCK:HEADER.size + bucket])
        high = self.data[self.extra + rank]
        if high != 255:
            return seed + (high << 5)
        return self.rare[bucket]

    def locate(self, name):
        fingerprint = key_hash(name)
        bucket, base, step = parts(fingerprint, self.count, self.salt)
        slot = address(base, step, self._seeds[bucket], self.total)
        return self.read_slot(name, fingerprint, slot)

    def read_slot(self, name, fingerprint, slot):
        found, *row = SLOT.unpack_from(self.data, self.start + slot * SLOT.size)
        if found != fingerprint:
            raise KeyError(name)
        record = Record(*row)
        record.validate(self.archives)
        return slot, record

    def _validated_record(self, name, backing_len):
        _, record = self.locate(name)
        if record.codec not in {STORED, LZ4} or record.flags != WITH_CRC:
            raise ValueError("resource does not have a trusted payload")
        if record.offset + record.stored > backing_len or record.decoded > 128 << 20:
            raise ValueError("invalid file range or excessive decompression")
        return record

    @staticmethod
    def _decode_into(raw, dst, record, unpack_into):
        if record.codec == LZ4:
            return unpack_into(raw, dst)
        if len(raw) != record.decoded:
            raise ValueError("resource integrity")
        dst[:] = raw
        return record.decoded

    def fetch(self, name, backing, unpack=None):
        record = self._validated_record(name, len(backing))
        if record.codec == LZ4 and unpack is None:
            raise ValueError("LZ4 decoder required")
        base = None if type(backing) is memoryview else memoryview(backing)
        view = backing if base is None else base
        try:
            with view[record.offset:record.offset + record.stored] as raw:
                if record.codec == LZ4:
                    data = unpack(raw, record.decoded)
                else:
                    if len(raw) != record.decoded or crc32c(raw) != record.checksum:
                        raise ValueError("resource integrity")
                    return bytes(raw)
        finally:
            if base is not None:
                base.release()
        if len(data) != record.decoded or crc32c(data) != record.checksum:
            raise ValueError("resource integrity")
        return data

    def _fetch_into_view(self, raw, out, record, unpack_into):
        out_base = None if type(out) is memoryview else memoryview(out)
        out_view = out if out_base is None else out_base
        try:
            if out_view.readonly:
                raise TypeError("output buffer must be writable")
            if out_view.ndim != 1 or out_view.itemsize != 1 or not out_view.c_contiguous:
                raise ValueError("output buffer must be 1D C-contiguous bytes")
            if len(out_view) < record.decoded:
                raise ValueError("output buffer smaller than decoded resource")
            with out_view[:record.decoded] as dst:
                written = self._decode_into(raw, dst, record, unpack_into)
                if written != record.decoded or crc32c(dst) != record.checksum:
                    raise ValueError("resource integrity")
            return record.decoded
        finally:
            if out_base is not None:
                out_base.release()

    def fetch_into(self, name, backing, out, unpack_into=None):
        record = self._validated_record(name, len(backing))
        if record.codec == LZ4 and unpack_into is None:
            raise ValueError("LZ4 decoder required")
        base = None if type(backing) is memoryview else memoryview(backing)
        view = backing if base is None else base
        try:
            with view[record.offset:record.offset + record.stored] as raw:
                if type(out) is bytearray and len(out) == record.decoded:
                    written = self._decode_into(raw, out, record, unpack_into)
                    if written != record.decoded or crc32c(out) != record.checksum:
                        raise ValueError("resource integrity")
                    return record.decoded
                return self._fetch_into_view(raw, out, record, unpack_into)
        finally:
            if base is not None:
                base.release()

    def prove(self, items):
        touched = bytearray(self.total)
        for key, expected in items.items():
            # 校验器必须独立于可选原生路径，即使当前已加载扩展。
            reference = xxh64(canonical(key).encode("utf-8"))
            bucket, base, step = parts(reference, self.count, self.salt)
            slot = address(base, step, self.displacement(bucket), self.total)
            _, record = self.read_slot(key, reference, slot)
            if self.locate(key) != (slot, record) or touched[slot] or record != expected:
                raise ValueError("CHD proof failed")
            touched[slot] = 1
        if not all(touched):
            raise ValueError("slot outside the input image")
        return dict(unique_keys=len(items), table_slots=self.total, image_size=sum(touched),
                    collisions=0, exceptional_seeds=self.overflow, salt=self.salt,
                    bits_per_key=(self.start - HEADER.size) * 8 / self.total)
