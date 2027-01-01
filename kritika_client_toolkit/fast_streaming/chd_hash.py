# 【模块职责】规范化私有资源键；以固定字节序计算 XXH64 和 Castagnoli 完整性校验。
# 【上游入口与下游输出】合法相对路径转为小写 UTF-8；调用方负责核实归属，禁止用路径拼出工作目录。
# 【线程模型与不变量】纯函数，显式截断至无符号 64 位；指纹冲突必须由构建器拒绝。
# 【安全修改指南（供人类与轻量 AI 阅读）】同步测试独立原生读取器和公开短向量，禁止以 Python 进程哈希代替。
import re
import struct
import sys


MASK = (1 << 64) - 1
P1 = 11400714785074694791
P2 = 14029467366897019727
P3 = 1609587929392839161
P4 = 9650029242287828579
P5 = 2870177450012600261


FORBIDDEN = re.compile(r"[\x00-\x1f:]")
BOUNDARY = re.compile(r"^[ ./]|[ ./]$|/[ ./]|[ ./]/")


def canonical(name):
    if not isinstance(name, str) or not 0 < len(name) <= 2048:
        raise ValueError("invalid key length")
    path = name.replace("\\", "/").lower()
    if FORBIDDEN.search(path):
        raise ValueError("invalid key")
    if BOUNDARY.search(path):
        raise ValueError("noncanonical key")
    return path


def rotate(word, bits):
    word &= MASK
    return ((word << bits) | (word >> (64 - bits))) & MASK


def lane(state, word):
    return rotate(state + word * P2, 31) * P1 & MASK


def avalanche(value):
    value &= MASK
    value = (value ^ (value >> 33)) * P2 & MASK
    value = (value ^ (value >> 29)) * P3 & MASK
    return value ^ (value >> 32)


def stripe_state(data, seed, end):
    a = seed + P1 + P2
    b = seed + P2
    c = seed
    d = seed - P1
    for pos in range(0, end, 32):
        words = struct.unpack_from("<4Q", data, pos)
        a = lane(a, words[0])
        b = lane(b, words[1])
        c = lane(c, words[2])
        d = lane(d, words[3])
    value = rotate(a, 1) + rotate(b, 7) + rotate(c, 12) + rotate(d, 18)
    for state in (a, b, c, d):
        value = ((value ^ lane(0, state)) * P1 + P4) & MASK
    return value


def xxh64(data, seed=0):
    end = len(data) & ~31
    value = stripe_state(data, seed, end) if end else seed + P5
    value = (value + len(data)) & MASK
    while end + 8 <= len(data):
        word = struct.unpack_from("<Q", data, end)[0]
        value = (rotate(value ^ lane(0, word), 27) * P1 + P4) & MASK
        end += 8
    if end + 4 <= len(data):
        word = struct.unpack_from("<I", data, end)[0]
        value = (rotate(value ^ (word * P1), 23) * P2 + P3) & MASK
        end += 4
    for byte in data[end:]:
        value = rotate(value ^ (byte * P5), 11) * P1 & MASK
    return avalanche(value)


def crc_remainder(value):
    for _ in range(8):
        carry = 0x82F63B78 if value & 1 else 0
        value = (value >> 1) ^ carry
    return value


REMAINDERS = tuple(crc_remainder(byte) for byte in range(256))


def next_remainders(table):
    return tuple((value >> 8) ^ REMAINDERS[value & 255] for value in table)


CRC2 = next_remainders(REMAINDERS)
CRC3 = next_remainders(CRC2)
CRC4 = next_remainders(CRC3)


def _crc32c_words(view, value):
    end = len(view) & ~3
    with view[:end] as head, view[end:] as tail:
        for (word,) in struct.iter_unpack("<I", head):
            value ^= word
            value = (CRC4[value & 255] ^ CRC3[(value >> 8) & 255]
                     ^ CRC2[(value >> 16) & 255] ^ REMAINDERS[value >> 24])
        for byte in tail:
            value = (value >> 8) ^ REMAINDERS[(value ^ byte) & 255]
    return value ^ 0xffffffff


def crc32c_python(data):
    value = 0xffffffff
    # The little-endian word path is the same Castagnoli recurrence applied four times.
    # Keep the original iterable-byte fallback and the final zero to three bytes.
    if type(data) is memoryview:
        if data.ndim == 1 and data.itemsize == 1 and data.c_contiguous and len(data) >= 4:
            return _crc32c_words(data, value)
    else:
        try:
            view = memoryview(data)
        except TypeError:
            view = None
        if view is not None:
            try:
                if view.ndim == 1 and view.itemsize == 1 and view.c_contiguous and len(view) >= 4:
                    return _crc32c_words(view, value)
            finally:
                view.release()
    for byte in data:
        value = (value >> 8) ^ REMAINDERS[(value ^ byte) & 255]
    return value ^ 0xffffffff


# 只有通过独立包内构建的扩展才可用。没有扩展的机器仍逐字节校验。
try:
    from ._zenith_crc import backend, crc32c as native_crc
    from . import _zenith_crc as extension
    native_key = getattr(extension, "path_hash", None)
    native_ascii = getattr(extension, "validated_ascii_path_hash", None)
except ModuleNotFoundError as error:
    if error.name != __package__ + "._zenith_crc":
        raise
    backend = "python"
    native_crc = None
    native_key = None
    native_ascii = None


def key_hash(path):
    if native_ascii is not None and sys.byteorder == "little" and type(path) is str and path.isascii():
        if not 0 < len(path) <= 2048:
            raise ValueError("invalid key length")
        normalized = path.replace("\\", "/").lower().encode("ascii")
        return native_ascii(normalized)
    data = canonical(path).encode("utf-8")
    if native_key is not None and sys.byteorder == "little" and len(data) <= 8192:
        return native_key(data)
    return xxh64(data)


def crc32c(data):
    if native_crc is not None:
        try:
            return native_crc(data)
        except TypeError:
            pass
    return crc32c_python(data)
