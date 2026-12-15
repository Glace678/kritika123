# 【模块职责】比较 CRC32C 三条实现与标准向量，含对齐、线程、长度边界和可变输入处理。
# 【上游入口与下游输出】从同一 CHD 热包工具读取校验入口；--native 要求扩展实际加载，不把回退当成本地加速。
# 【线程模型与不变量】所有参考值由经典 Castagnoli 向量和逐字节独立计算给出，重复并行时结果必须完全相同。
# 【安全修改指南（供人类与轻量 AI 阅读）】先以默认解释器运行，再执行 zenith_crc_build.py 并指定独立输出目录。

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from kritika_client_toolkit.fast_streaming import chd_hash
finally:
    sys.path.pop(0)


def require(condition):
    if not condition:
        raise ValueError("CRC32C mismatch")


def samples():
    source = bytes(range(256))
    sizes = list(range(66)) + [79, 81, 255, 256, 511, 1024, 16383, 16384, 16385, 65536, 1048579]
    for size in sizes:
        body = (source * (size // 256 + 1))[:size]
        yield body, chd_hash.crc32c_python(body)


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
        for obj in (bytearray(10), memoryview(b"abc"), None, 0):
            try:
                extension.crc32c(obj)
            except TypeError:
                continue
            raise ValueError("mutable or untyped input accepted")
    with ThreadPoolExecutor(max_workers=2) as pool:
        for operation in operations:
            found = list(pool.map(operation, [block for block, _ in cases]))
            require(found == [expected for _, expected in cases])
    return dict(backend=chd_hash.backend, vectors=len(cases), implementations=len(operations))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--native", action="store_true")
    print(json.dumps(check(parser.parse_args().native)))
