# 【模块职责】受限的 LZ4-HC 块压缩与已知上界的安全解压，只有本地缓存选用。
# 【上游入口与下游输出】构建时选用可用的系统库，读时按每块编码选择；未压缩格式不依赖外部库。
# 【线程模型与不变量】一次处理一个非空资源，不把外来路径或任意库名传给系统加载器。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更大小上限或压缩级别后，测试失败与字节不等的分支；不能猜测未知编码。
from contextlib import contextmanager
import ctypes as c
from functools import lru_cache
import sys


LIMIT = 128 << 20
_PYBUF_SIMPLE = 0
_PYBUF_WRITABLE = 1


class _PyBuffer(c.Structure):
    _fields_ = (
        ("buf", c.c_void_p),
        ("obj", c.c_void_p),
        ("len", c.c_ssize_t),
        ("itemsize", c.c_ssize_t),
        ("readonly", c.c_int),
        ("ndim", c.c_int),
        ("format", c.c_char_p),
        ("shape", c.POINTER(c.c_ssize_t)),
        ("strides", c.POINTER(c.c_ssize_t)),
        ("suboffsets", c.POINTER(c.c_ssize_t)),
        ("internal", c.c_void_p),
    )


_GET_BUFFER = c.pythonapi.PyObject_GetBuffer
_GET_BUFFER.argtypes = (c.py_object, c.POINTER(_PyBuffer), c.c_int)
_GET_BUFFER.restype = c.c_int
_RELEASE_BUFFER = c.pythonapi.PyBuffer_Release
_RELEASE_BUFFER.argtypes = (c.POINTER(_PyBuffer),)
_RELEASE_BUFFER.restype = None


def _validate_view(view, writable):
    if view.ndim != 1 or not view.c_contiguous or view.itemsize != 1 or view.strides != (1,):
        raise ValueError("buffer must be 1D C-contiguous with 1-byte stride")
    if writable and view.readonly:
        raise TypeError("output buffer must be writable")


def _validate_buffer(obj, writable):
    obj_type = type(obj)
    if obj_type is bytearray:
        return
    if obj_type is bytes:
        if writable:
            raise TypeError("output buffer must be writable")
        return
    if obj_type is memoryview:
        _validate_view(obj, writable)
        return
    with memoryview(obj) as view:
        _validate_view(view, writable)


@contextmanager
def _pin_buffer(obj, *, writable=False):
    _validate_buffer(obj, writable)
    buf = _PyBuffer()
    _GET_BUFFER(obj, c.byref(buf), _PYBUF_WRITABLE if writable else _PYBUF_SIMPLE)
    try:
        yield buf.buf, buf.len
    finally:
        _RELEASE_BUFFER(c.byref(buf))


@lru_cache(maxsize=1)
def library():
    if sys.platform != "linux":
        raise RuntimeError("LZ4-HC requires system liblz4 on Linux. Use stored for portable packs.")
    lib = c.CDLL("liblz4.so.1")
    lib.LZ4_compressBound.argtypes = (c.c_int,)
    lib.LZ4_compressBound.restype = c.c_int
    arguments = (c.c_void_p, c.c_void_p, c.c_int, c.c_int)
    lib.LZ4_compress_HC.argtypes = arguments + (c.c_int,)
    lib.LZ4_compress_HC.restype = c.c_int
    lib.LZ4_decompress_safe.argtypes = arguments
    lib.LZ4_decompress_safe.restype = c.c_int
    return lib


def compress(data):
    with _pin_buffer(data) as (src_ptr, src_len):
        if not 0 < src_len <= LIMIT:
            raise ValueError("uncompressed block length")
        lib = library()
        capacity = lib.LZ4_compressBound(src_len)
        if not src_len <= capacity <= LIMIT * 2:
            raise ValueError("invalid LZ4 upper bound")
        block = c.create_string_buffer(capacity)
        used = lib.LZ4_compress_HC(src_ptr, block, src_len, capacity, 9)
        if not 0 < used <= capacity:
            raise ValueError("LZ4 compression failed")
        return block[:used]


def decompress(block, size):
    with _pin_buffer(block) as (src_ptr, src_len):
        if not 0 < size <= LIMIT or not 0 < src_len < size:
            raise ValueError("invalid compressed block sizes")
        data = c.create_string_buffer(size)
        if library().LZ4_decompress_safe(src_ptr, data, src_len, size) != size:
            raise ValueError("invalid compressed block or decoded length")
        return data.raw


def decompress_into(block, out):
    with _pin_buffer(block) as (src_ptr, src_len), _pin_buffer(out, writable=True) as (dst_ptr, dst_len):
        if not 0 < dst_len <= LIMIT or not 0 < src_len < dst_len:
            raise ValueError("invalid compressed block sizes")
        written = library().LZ4_decompress_safe(src_ptr, dst_ptr, src_len, dst_len)
        if not 0 < written <= dst_len:
            raise ValueError("invalid compressed block or decoded length")
        return written
