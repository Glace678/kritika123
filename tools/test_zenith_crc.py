# 【模块职责】比较 CRC32C 与 XXH64 多种实现和标准向量，含对齐、线程、长度边界和可变输入处理。
# 【上游入口与下游输出】从同一 CHD 热包工具读取校验入口；--native 要求扩展实际加载，不把回退当成本地加速。
# 【线程模型与不变量】所有参考值由经典 Castagnoli 向量和逐字节独立计算给出，重复并行时结果必须完全相同。
# 【安全修改指南（供人类与轻量 AI 阅读）】先以默认解释器运行，再执行 zenith_crc_build.py 并指定独立输出目录。

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from itertools import product
import mmap
from pathlib import Path
import statistics
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from kritika_client_toolkit.fast_streaming import chd_hash
finally:
    sys.path.pop(0)


def require(condition):
    if not condition:
        raise ValueError("checksum or resource key mismatch")


def samples():
    source = bytes(range(256))
    sizes = list(range(66)) + [79, 81, 255, 256, 511, 1024, 16383, 16384, 16385, 65536, 1048579]
    for size in sizes:
        body = (source * (size // 256 + 1))[:size]
        yield body, chd_hash.crc32c_python(body)


def names():
    forms = ("scene/ABC.DDS", "资源\\目录\\流水", "a.b/前缀 内部.点", "İmage/TIF")
    for name in forms:
        yield name
    for i in range(1, 260):
        yield ("a" * i)
    yield "🪐" * 2048


def check_ascii_parser():
    require(chd_hash.native_ascii is not None)
    alphabet = tuple(chr(value) for value in range(128))
    samples = product(alphabet, repeat=2)
    for pair in samples:
        name = "".join(pair)
        try:
            original = chd_hash.canonical(name).encode("utf-8")
        except ValueError as expected:
            try:
                chd_hash.key_hash(name)
            except ValueError as rejected:
                require(str(expected) == str(rejected))
                continue
            raise ValueError("invalid ASCII path was accepted")
        require(chd_hash.key_hash(name) == chd_hash.xxh64(original))
    for raw in (b"Upper/asset", b"scene\\asset", b"scene//key", b"a" * 2049):
        try:
            chd_hash.native_ascii(raw)
        except ValueError:
            continue
        raise ValueError("non-normalized ASCII was accepted by native interface")


def check_names(native):
    cases = list(names())
    if native:
        check_ascii_parser()
        require(chd_hash.native_key is not None)
        for n in range(130):
            raw = bytes(range(n))
            require(chd_hash.native_key(raw) == chd_hash.xxh64(raw))
        for raw in (bytearray(b"short"), None, memoryview(b"key"), b"a" * 8193):
            try:
                chd_hash.native_key(raw)
            except (TypeError, ValueError):
                continue
            raise ValueError("invalid byte path was accepted")
    expected = [chd_hash.xxh64(key.replace("\\", "/").lower().encode("utf-8")) for key in cases]
    with ThreadPoolExecutor(max_workers=2) as pool:
        require(list(pool.map(chd_hash.key_hash, cases)) == expected)
    for name in ("a//b", "x/./y", "/z", "x/", "x./z", " a", "k/ m", "k /m", "k/.", "k:1", "k\n", "v" * 2049):
        try:
            chd_hash.key_hash(name)
        except ValueError:
            continue
        raise ValueError("invalid name was accepted")
    return len(cases)


def check_buffer_protocol(cases, native):
    ops = [chd_hash.crc32c, chd_hash.crc32c_python]
    if native:
        from kritika_client_toolkit.fast_streaming import _zenith_crc as extension
        ops.extend((extension.crc32c, extension.scalar))
    for block, expected in cases:
        ba = bytearray(block)
        padded = b"\xAA" * 7 + block + b"\xBB" * 5
        with memoryview(padded) as base, base[7:7 + len(block)] as mv_slice:
            for op in ops:
                require(op(block) == expected)
                require(op(ba) == expected)
                require(op(mv_slice) == expected)
        ba.append(0)
    raw = cases[-1][0]
    expected_raw = cases[-1][1]
    with tempfile.TemporaryFile() as fd:
        fd.write(b"\xCC" * 13 + raw + b"\xDD" * 11)
        fd.flush()
        with mmap.mmap(fd.fileno(), 0, access=mmap.ACCESS_READ) as mm, memoryview(mm) as base:
            with base[13:13 + len(raw)] as mm_slice:
                for op in ops:
                    require(op(mm_slice) == expected_raw)
    if native:
        for obj in (None, 0):
            try:
                extension.crc32c(obj)
            except TypeError:
                continue
            raise ValueError("non-buffer input accepted")
        sample = bytes(range(64))
        with memoryview(sample) as base, base[::2] as strided, base[::-1] as rev:
            for bad in (strided, rev):
                for op in (extension.crc32c, chd_hash.crc32c):
                    try:
                        op(bad)
                    except BufferError:
                        continue
                    raise ValueError("non-contiguous memoryview accepted")


def _median_us(fn, iterations=20):
    fn()
    samples = []
    for _ in range(iterations):
        start = time.perf_counter_ns()
        fn()
        samples.append((time.perf_counter_ns() - start) / 1000.0)
    return statistics.median(samples)


def check_buffer_performance():
    raw = (bytes(range(256)) * 4096)
    ba = bytearray(raw)
    expected = chd_hash.crc32c(raw)
    with memoryview(raw) as mv:
        require(chd_hash.crc32c(ba) == expected)
        require(chd_hash.crc32c(mv) == expected)
        bytes_us = _median_us(lambda: chd_hash.crc32c(raw))
        mv_us = _median_us(lambda: chd_hash.crc32c(mv))
        ba_us = _median_us(lambda: chd_hash.crc32c(ba))
    require(mv_us < bytes_us * 3.0)
    require(ba_us < bytes_us * 3.0)
    return dict(bytes_us=round(bytes_us, 2), memoryview_us=round(mv_us, 2), bytearray_us=round(ba_us, 2))


def check(native):
    require(chd_hash.crc32c(b"123456789") == 0xE3069283)
    require(chd_hash.crc32c(b"") == 0)
    require(chd_hash.crc32c(bytearray(b"abc")) == 0x364B3FB7)
    cases = list(samples())
    operations = [chd_hash.crc32c]
    if native:
        require(chd_hash.native_crc is not None)
        from kritika_client_toolkit.fast_streaming import _zenith_crc as extension
        operations.append(extension.scalar)
    check_buffer_protocol(cases, native)
    with ThreadPoolExecutor(max_workers=2) as pool:
        for operation in operations:
            found = list(pool.map(operation, [block for block, _ in cases]))
            require(found == [expected for _, expected in cases])
    keys = check_names(native)
    report = dict(backend=chd_hash.backend, vectors=len(cases), implementations=len(operations), keys=keys)
    if native:
        report["perf_1mib"] = check_buffer_performance()
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--native", action="store_true")
    print(json.dumps(check(parser.parse_args().native)))
