# 【模块职责】受限的 LZ4-HC 块压缩、已知上界安全解压、Castagnoli CRC32C 校验与坏块隔离回退自愈。
# 【上游入口与下游输出】构建时选用可用的系统库，读时按块编码与可选 CRC32C 核验；损坏块标记隔离并支持原始源回退。
# 【线程模型与不变量】解压与校验无共享可变状态，BadBlockQuarantine 以可重入锁保证线程安全，绝不返回未校验脏字节。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更大小上限、故障码或校验路径后，重跑流式单测、证人单测与 L157 Fuzz/自愈测试；禁止猜测未知编码。
from contextlib import contextmanager
import ctypes as c
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
import sys
import threading

from .chd_hash import crc32c


LIMIT = 128 << 20
CODEC_STORED = 0
CODEC_LZ4 = 1


class BlockErrorCode(str, Enum):
    OK = "OK"
    INVALID_BOUNDS = "INVALID_BOUNDS"
    DECOMPRESS_FAILED = "DECOMPRESS_FAILED"
    CRC_MISMATCH = "CRC_MISMATCH"
    QUARANTINED = "QUARANTINED"
    FALLBACK_FAILED = "FALLBACK_FAILED"


BlockStatus = BlockErrorCode


class BlockIntegrityError(ValueError):
    def __init__(
        self,
        code,
        message,
        *,
        block_id=None,
        expected_crc=None,
        actual_crc=None,
        cause=None,
    ):
        self.code = code
        self.message = message
        self.block_id = block_id
        self.expected_crc = expected_crc
        self.actual_crc = actual_crc
        self.cause = cause
        super().__init__(f"[{code.value}] {message}")


@dataclass(frozen=True)
class QuarantineEntry:
    block_id: str
    code: BlockErrorCode
    reason: str
    failure_count: int


@dataclass(frozen=True)
class BlockReadResult:
    data: bytes
    status: BlockErrorCode
    recovered_via_fallback: bool
    quarantined: bool
    source: str
    crc32c: int
    initial_error: BlockErrorCode | None = None


class BadBlockQuarantine:
    def __init__(self):
        self._lock = threading.RLock()
        self._entries = {}

    def mark_bad(self, block_id, code, reason=""):
        with self._lock:
            existing = self._entries.get(block_id)
            count = 1 if existing is None else existing.failure_count + 1
            entry = QuarantineEntry(block_id, code, reason, count)
            self._entries[block_id] = entry
            return entry

    def is_quarantined(self, block_id):
        with self._lock:
            return block_id in self._entries

    def get(self, block_id):
        with self._lock:
            return self._entries.get(block_id)

    def clear(self, block_id=None):
        with self._lock:
            if block_id is None:
                self._entries.clear()
                return
            self._entries.pop(block_id, None)

    def snapshot(self):
        with self._lock:
            return dict(self._entries)

    def __len__(self):
        with self._lock:
            return len(self._entries)

    def __contains__(self, block_id):
        return self.is_quarantined(block_id)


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
def _pin_buffer(obj, *, writable=False, integrity=False, block_id=None):
    buf = _PyBuffer()
    try:
        _validate_buffer(obj, writable)
        _GET_BUFFER(obj, c.byref(buf), _PYBUF_WRITABLE if writable else _PYBUF_SIMPLE)
    except (ValueError, TypeError) as exc:
        if not integrity or (writable and isinstance(exc, TypeError)):
            raise
        raise BlockIntegrityError(
            BlockErrorCode.INVALID_BOUNDS, f"invalid buffer: {exc}", block_id=block_id, cause=exc
        ) from exc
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


def _coerce_bytes(buf, block_id=None):
    if type(buf) is bytes:
        return buf
    if type(buf) is bytearray:
        return bytes(buf)
    if type(buf) is memoryview:
        try:
            _validate_view(buf, False)
        except ValueError as exc:
            raise BlockIntegrityError(
                BlockErrorCode.INVALID_BOUNDS, f"invalid buffer: {exc}", block_id=block_id, cause=exc
            ) from exc
        return bytes(buf)
    raise BlockIntegrityError(BlockErrorCode.INVALID_BOUNDS, "block must be bytes-like", block_id=block_id)


def _normalize_codec(codec, block_id=None):
    if type(codec) is int and codec in (CODEC_STORED, CODEC_LZ4):
        return codec
    if isinstance(codec, str):
        lowered = codec.lower()
        if lowered == "stored":
            return CODEC_STORED
        if lowered == "lz4":
            return CODEC_LZ4
    raise BlockIntegrityError(BlockErrorCode.INVALID_BOUNDS, "unsupported block codec", block_id=block_id)


def _verify_expected_crc(raw, expected_crc, *, block_id=None, error_code=BlockErrorCode.CRC_MISMATCH):
    if expected_crc is None:
        return crc32c(raw)
    if type(expected_crc) is not int or not 0 <= expected_crc <= 0xFFFFFFFF:
        raise BlockIntegrityError(
            BlockErrorCode.INVALID_BOUNDS,
            "invalid expected crc32c",
            block_id=block_id,
            expected_crc=expected_crc,
        )
    actual = crc32c(raw)
    if actual != expected_crc:
        raise BlockIntegrityError(
            error_code,
            f"crc32c mismatch: expected 0x{expected_crc:08x}, got 0x{actual:08x}",
            block_id=block_id,
            expected_crc=expected_crc,
            actual_crc=actual,
        )
    return actual


def _mark_bad_if_tracked(quarantine, block_id, error):
    if quarantine is not None and block_id is not None:
        quarantine.mark_bad(block_id, error.code, str(error))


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


def decompress(block, size, *, expected_crc=None):
    with _pin_buffer(block, integrity=True) as (src_ptr, src_len):
        if type(size) is not int or not 0 < size <= LIMIT or not 0 < src_len < size:
            raise BlockIntegrityError(BlockErrorCode.INVALID_BOUNDS, "invalid compressed block sizes")
        data = c.create_string_buffer(size)
        if library().LZ4_decompress_safe(src_ptr, data, src_len, size) != size:
            raise BlockIntegrityError(
                BlockErrorCode.DECOMPRESS_FAILED,
                "invalid compressed block or decoded length",
            )
    decoded = data.raw
    if expected_crc is not None:
        _verify_expected_crc(decoded, expected_crc)
    return decoded


def _zero_buffer(dst_ptr, dst_len):
    if dst_ptr and dst_len > 0:
        c.memset(dst_ptr, 0, dst_len)


def _verify_buffer_crc(out, written, dst_len, expected_crc):
    if written == dst_len:
        _verify_expected_crc(bytes(out), expected_crc)
        return
    with memoryview(out) as view:
        _verify_expected_crc(bytes(view[:written]), expected_crc)


def _decompress_pinned_into(block, dst_ptr, dst_len, exact_size):
    with _pin_buffer(block, integrity=True) as (src_ptr, src_len):
        if not 0 < dst_len <= LIMIT or not 0 < src_len < dst_len:
            raise BlockIntegrityError(BlockErrorCode.INVALID_BOUNDS, "invalid compressed block sizes")
        written = library().LZ4_decompress_safe(src_ptr, dst_ptr, src_len, dst_len)
    if written <= 0 or written > dst_len:
        raise BlockIntegrityError(BlockErrorCode.DECOMPRESS_FAILED, "lz4 decode failed")
    if exact_size and written != dst_len:
        raise BlockIntegrityError(
            BlockErrorCode.DECOMPRESS_FAILED, f"truncated block: decoded {written} of {dst_len} bytes"
        )
    return written


def decompress_into(block, out, *, expected_crc=None, exact_size=True):
    with _pin_buffer(out, writable=True, integrity=True) as (dst_ptr, dst_len):
        try:
            written = _decompress_pinned_into(block, dst_ptr, dst_len, exact_size)
            if expected_crc is not None:
                _verify_buffer_crc(out, written, dst_len, expected_crc)
            return written
        except Exception:
            _zero_buffer(dst_ptr, dst_len)
            raise


def read_verified_block(
    block,
    size,
    *,
    codec=CODEC_STORED,
    expected_crc=None,
    block_id=None,
    quarantine=None,
):
    if quarantine is not None and block_id is not None and quarantine.is_quarantined(block_id):
        raise BlockIntegrityError(BlockErrorCode.QUARANTINED, "block is quarantined", block_id=block_id)
    try:
        normalized = _normalize_codec(codec, block_id=block_id)
        if normalized == CODEC_LZ4:
            return decompress(block, size, expected_crc=expected_crc)
        raw = _coerce_bytes(block, block_id=block_id)
        if type(size) is not int or not 0 < size <= LIMIT or len(raw) != size:
            raise BlockIntegrityError(
                BlockErrorCode.INVALID_BOUNDS,
                "invalid stored block size",
                block_id=block_id,
            )
        if expected_crc is not None:
            _verify_expected_crc(raw, expected_crc, block_id=block_id)
        return raw
    except BlockIntegrityError as err:
        tagged = err if err.block_id == block_id else BlockIntegrityError(
            err.code,
            err.message,
            block_id=block_id,
            expected_crc=err.expected_crc,
            actual_crc=err.actual_crc,
            cause=err,
        )
        _mark_bad_if_tracked(quarantine, block_id, tagged)
        raise tagged from err


def _read_and_verify_fallback(
    block_id,
    size,
    expected_crc,
    fallback_reader,
    initial_error,
    *,
    quarantined,
):
    try:
        raw = fallback_reader(block_id)
    except Exception as exc:
        raise BlockIntegrityError(
            BlockErrorCode.FALLBACK_FAILED,
            f"fallback reader failed: {exc}",
            block_id=block_id,
            cause=exc,
        ) from exc
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise BlockIntegrityError(
            BlockErrorCode.FALLBACK_FAILED,
            "fallback payload must be bytes-like",
            block_id=block_id,
        )
    payload = raw if type(raw) is bytes else bytes(raw)
    if type(size) is not int or not 0 < size <= LIMIT or len(payload) != size:
        raise BlockIntegrityError(
            BlockErrorCode.FALLBACK_FAILED,
            "fallback payload size mismatch",
            block_id=block_id,
        )
    actual_crc = _verify_expected_crc(
        payload,
        expected_crc,
        block_id=block_id,
        error_code=BlockErrorCode.FALLBACK_FAILED,
    )
    return BlockReadResult(
        data=payload,
        status=BlockErrorCode.OK,
        recovered_via_fallback=True,
        quarantined=quarantined,
        source="fallback",
        crc32c=actual_crc,
        initial_error=initial_error,
    )


def read_block_with_fallback(
    block_id,
    block,
    size,
    *,
    codec=CODEC_STORED,
    expected_crc=None,
    quarantine=None,
    fallback_reader=None,
):
    if quarantine is not None and quarantine.is_quarantined(block_id):
        if fallback_reader is None:
            raise BlockIntegrityError(
                BlockErrorCode.QUARANTINED,
                "block is quarantined and no fallback reader is configured",
                block_id=block_id,
            )
        return _read_and_verify_fallback(
            block_id, size, expected_crc, fallback_reader, BlockErrorCode.QUARANTINED, quarantined=True
        )
    try:
        data = read_verified_block(
            block,
            size,
            codec=codec,
            expected_crc=expected_crc,
            block_id=block_id,
            quarantine=quarantine,
        )
    except BlockIntegrityError as err:
        if fallback_reader is None:
            raise
        return _read_and_verify_fallback(
            block_id, size, expected_crc, fallback_reader, err.code, quarantined=quarantine is not None
        )
    actual_crc = expected_crc if expected_crc is not None else crc32c(data)
    return BlockReadResult(
        data=data,
        status=BlockErrorCode.OK,
        recovered_via_fallback=False,
        quarantined=False,
        source="cache",
        crc32c=actual_crc,
    )

