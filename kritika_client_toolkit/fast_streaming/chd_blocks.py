# 【模块职责】受限的 LZ4-HC 块压缩与已知上界的安全解压，只有本地缓存选用。
# 【上游入口与下游输出】构建时选用可用的系统库，读时按每块编码选择；未压缩格式不依赖外部库。
# 【线程模型与不变量】一次处理一个非空资源，不把外来路径或任意库名传给系统加载器。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更大小上限或压缩级别后，测试失败与字节不等的分支；不能猜测未知编码。
import ctypes as c
from functools import lru_cache
import sys


LIMIT = 128 << 20


@lru_cache(maxsize=1)
def library():
    if sys.platform != "linux":
        raise RuntimeError("LZ4-HC requires system liblz4 on Linux. Use stored for portable packs.")
    lib = c.CDLL("liblz4.so.1")
    lib.LZ4_compressBound.argtypes = (c.c_int,)
    lib.LZ4_compressBound.restype = c.c_int
    arguments = (c.c_char_p, c.c_void_p, c.c_int, c.c_int)
    lib.LZ4_compress_HC.argtypes = arguments + (c.c_int,)
    lib.LZ4_compress_HC.restype = c.c_int
    lib.LZ4_decompress_safe.argtypes = arguments
    lib.LZ4_decompress_safe.restype = c.c_int
    return lib


def compress(data):
    if not 0 < len(data) <= LIMIT:
        raise ValueError("uncompressed block length")
    lib = library()
    capacity = lib.LZ4_compressBound(len(data))
    if not len(data) <= capacity <= LIMIT * 2:
        raise ValueError("invalid LZ4 upper bound")
    block = c.create_string_buffer(capacity)
    used = lib.LZ4_compress_HC(data, block, len(data), capacity, 9)
    if not 0 < used <= capacity:
        raise ValueError("LZ4 compression failed")
    return block[:used]


def decompress(block, size):
    if not 0 < size <= LIMIT or not 0 < len(block) < size:
        raise ValueError("invalid compressed block sizes")
    data = c.create_string_buffer(size)
    if library().LZ4_decompress_safe(block, data, len(block), size) != size:
        raise ValueError("invalid compressed block or decoded length")
    return data.raw
