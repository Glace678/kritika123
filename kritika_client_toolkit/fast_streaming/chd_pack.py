# 【模块职责】将已确认存在的热依赖按反向 Cuthill–McKee 排列，每块 4 KiB 对齐；不改原文件。
# 【上游入口与下游输出】P9 编译器把地图依赖图和本地文件送入；生成独立可删除缓存，加载端以逻辑名精确查找。
# 【线程模型与不变量】离线单写者，先按源字节逐块往返，再原子改名；只读映射供加载线程共享，关闭须等待所有读者。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改边界后重跑空图、环、损坏、错长和冲突测试。未解析引用保留在原报告，不可当作已加速。
from collections import deque
from dataclasses import dataclass
from hashlib import sha256
import mmap
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from .chd_blocks import LIMIT, compress, decompress, decompress_into
from .chd_terrain import MapSource
from .chd_hash import canonical, crc32c
from .chd_perfect_hash import Index, LZ4, Record, STORED, WITH_CRC, build


ALIGN = 4096
MAX_PACK = 2_000_000_000


def adjacency(names, links):
    graph = {canonical(name): set() for name in names}
    if not 0 < len(graph) == len(names) <= 20000:
        raise ValueError("empty, ambiguous or excessive working set")
    for node in graph:
        for endpoint in links.get(node, ()):
            other = canonical(endpoint)
            if other in graph and other != node:
                graph[node].add(other)
                graph[other].add(node)
    return graph


def rcm(graph):
    def priority(node):
        return len(graph[node]), node

    pending = set(graph)
    for start in sorted(graph, key=priority):
        if start not in pending:
            continue
        pending.remove(start)
        queue = deque([start])
        component = []
        while queue:
            current = queue.popleft()
            component.append(current)
            neighbors = graph[current] & pending
            pending.difference_update(neighbors)
            queue.extend(sorted(neighbors, key=priority))
        yield from reversed(component)


def bandwidth(graph, order):
    indices = {name: n for n, name in enumerate(order)}
    longest = 0
    for key, neighbors in graph.items():
        for other in neighbors:
            longest = max(longest, abs(indices[key] - indices[other]))
    return longest


def read_source(path):
    if isinstance(path, MapSource):
        return path.read()
    if path.is_symlink() or not path.is_file():
        raise ValueError("source is not a regular file")
    length = path.stat().st_size
    if not 1 <= length <= LIMIT:
        raise ValueError("source size outside supported range")
    with path.open("rb") as f:
        data = f.read(length + 1)
    if len(data) != length:
        raise ValueError("source changed while packing")
    return data


def append_file(stream, data, mode, *, block_limit=None):
    offset = (stream.tell() + ALIGN - 1) & -ALIGN
    encoded = compress(data) if mode == "lz4" else data
    codec = LZ4
    if len(encoded) >= len(data):
        encoded = data
        codec = STORED
    if offset + len(encoded) > MAX_PACK:
        raise ValueError("cache would exceed 32-bit budget")
    if block_limit is not None and offset + len(encoded) > block_limit:
        raise OSError("cache would exceed configured block budget")
    stream.write(bytes(offset - stream.tell()))
    stream.write(encoded)
    return Record(offset, len(encoded), len(data), 0, codec, WITH_CRC, crc32c(data))


class ResourceCache:
    def __init__(self, directory):
        self.index = Index(directory / "fast_vfs_chd.idx")
        try:
            with (directory / "warmup.blk").open("rb") as fd:
                if self.index.archives != 1 or not 0 < fd.seek(0, 2) <= MAX_PACK:
                    raise ValueError("wrong private pack size")
                self.data = mmap.mmap(fd.fileno(), 0, access=mmap.ACCESS_READ)
            self._view = memoryview(self.data)
        except Exception:
            if hasattr(self, "data"):
                self.data.close()
            self.index.data.close()
            raise

    def read(self, key):
        return self.index.fetch(key, self._view, decompress)

    def read_into(self, key, out):
        return self.index.fetch_into(key, self._view, out, decompress_into)

    def prefetch(self):
        if hasattr(self.data, "madvise") and hasattr(mmap, "MADV_WILLNEED"):
            self.data.madvise(mmap.MADV_WILLNEED)
            return "madvise"
        return "not_requested"

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self._view.release()
        self.data.close()
        self.index.data.close()


@dataclass(frozen=True)
class Sizing:
    block_bytes: int
    slack: int
    digests: dict

    def check_remaining(self, available):
        if self.block_bytes + self.slack > available:
            raise OSError("storage changed during map sizing")


def build_verified(paths, order, temp, mode, *, plan=None):
    block_limit = None
    if plan is not None:
        block_limit = plan.block_bytes
    hashes = {}
    records = {}
    with (temp / "warmup.blk").open("xb") as f:
        for key in order:
            data = read_source(paths[key])
            hashes[key] = sha256(data).digest()
            if plan is not None and plan.digests.get(key) != hashes[key]:
                raise ValueError("source changed after cache sizing")
            records[key] = append_file(f, data, mode, block_limit=block_limit)
        f.flush()
        os.fsync(f.fileno())
        length = f.tell()
    result = build(records.items(), 1, temp / "fast_vfs_chd.idx")
    with (temp / "keys.txt").open("x", encoding="utf-8", newline="\n") as keys:
        keys.writelines(key + "\n" for key in order)
    with ResourceCache(temp) as cache:
        for key in order:
            if sha256(cache.read(key)).digest() != hashes[key]:
                raise ValueError("cache differs from source")
    count = sum(record.codec == LZ4 for record in records.values())
    total = sum(record.decoded for record in records.values())
    result.update(mode=mode, verified=len(order), lz4_blocks=count, block_bytes=length, input_bytes=total)
    return result


def decoded_size(path):
    if isinstance(path, MapSource):
        return path.decoded
    return path.stat().st_size


def encoded_budget(paths, order, mode, maximum, slack):
    size = 0
    digests = {}
    for key in order:
        raw = read_source(paths[key])
        size = (size + ALIGN - 1) & -ALIGN
        digests[key] = sha256(raw).digest()
        length = len(raw)
        if mode == "lz4":
            length = min(length, len(compress(raw)))
        size += length
        if size > maximum:
            raise OSError("verified cache will exceed available space or block budget")
    return Sizing(size, slack, digests)


def disk_budget(paths, order, output, mode, *, block_limit=None):
    if block_limit is not None and (type(block_limit) is not int or not 1 <= block_limit <= MAX_PACK):
        raise ValueError("cache block limit must be 1 to 2000000000 bytes")
    upper = sum(decoded_size(path) + ALIGN for path in paths.values())
    have = shutil.disk_usage(output.parent).free
    measured = mode == "lz4" and any(isinstance(path, MapSource) for path in paths.values())
    slack = 64 << 20
    if measured:
        slack = 256 << 20
    if block_limit is None:
        if have >= min(upper, MAX_PACK) + slack:
            return None
        if not measured:
            raise OSError("insufficient free space for verified cache")
        block_limit = MAX_PACK
    # 显式限额是 warmup.blk 的总上限，含 4 KiB 对齐空洞；绝不能用它替代磁盘余量。
    plan = encoded_budget(paths, order, mode, min(block_limit, have - slack), slack)
    plan.check_remaining(shutil.disk_usage(output.parent).free)
    return plan


def stage_pack(paths, graph, output, mode, *, block_limit=None):
    if output.is_symlink() or output.exists() or mode not in {"lz4", "stored"}:
        raise ValueError("expected a new cache and a known mode")
    if any(name != canonical(name) for name in paths):
        raise ValueError("expected canonical keys")
    edges = adjacency(paths, graph)
    order = list(rcm(edges))
    planned = disk_budget(paths, order, output, mode, block_limit=block_limit)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "verified"
        stage.mkdir(mode=0o700)
        report = build_verified(paths, order, stage, mode, plan=planned)
        if planned is not None and report["block_bytes"] != planned.block_bytes:
            raise ValueError("input changed after map sizing")
        if planned is not None:
            report["measured_size_before_write"] = planned.block_bytes
        if block_limit is not None:
            report["block_limit_bytes"] = block_limit
        if output.exists() or output.is_symlink():
            raise ValueError("cache already present")
        stage.rename(output)
    report.update(edges=sum(map(len, edges.values())) // 2, initial_bandwidth=bandwidth(edges, sorted(paths)),
                  final_bandwidth=bandwidth(edges, order))
    return report
