# 【模块职责】从只读 FE126 提取逐格原始高度；把地形载入相机，不替代门、碰撞模型或完整地图。
# 【上游入口与下游输出】编译器生成独立 CHD；camera、shot、duel 要求地图与载荷两个 SHA-256 同时匹配。
# 【线程模型与不变量】只读映射结束后相机单独持有浮点副本。二进制为小端，原样保留正负零和每个样点。
# 【安全修改指南（供人类与轻量 AI 阅读）】重跑 test_zenith_preload_ground.py。缓存错配必须报错；不能用平地、其他图或空镜头顶替。

from array import array
import ctypes as ct
from dataclasses import dataclass
from hashlib import sha256
import math
from pathlib import Path
import re
import struct
import sys


HEADER = struct.Struct("<8s32sIIff")
MAGIC = b"P14GRD01"
MAX_SAMPLES = 4194304


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def check_grid(width, rows, dx, dz):
    check(width >= 2 and rows >= 2 and width * rows <= MAX_SAMPLES, "ground dimensions")
    check(dx > 0 and dz > 0 and math.isfinite(dx) and math.isfinite(dz), "ground spacing")


def key_for(digest):
    check(re.fullmatch("[0-9a-f]{64}", digest), "map SHA-256")
    return "terrain/" + digest + ".p14"


def encode(source, grid, body):
    key_for(source)
    check_grid(*grid)
    width, rows, dx, dz = grid
    check(len(body) == width * rows * 4, "ground length")
    return HEADER.pack(MAGIC, bytes.fromhex(source), width, rows, dx, dz) + body


def extract(model):
    width, rows, dx, dz, at = model.terrain()
    check_grid(width, rows, dx, dz)
    start = at + 36
    end = start + width * rows * 36
    words = memoryview(model.body)[start:end - 32].cast("I")
    return encode(model.sha, (width, rows, dx, dz), words[::9].tobytes())


def decode(payload, source, expected):
    key_for(source)
    check(HEADER.size <= len(payload) <= HEADER.size + 4 * MAX_SAMPLES, "ground size")
    check(sha256(payload).hexdigest() == expected, "ground SHA-256 mismatch")
    magic, identity, width, rows, dx, dz = HEADER.unpack_from(payload)
    check(magic == MAGIC and identity.hex() == source, "wrong map or format")
    check_grid(width, rows, dx, dz)
    check(len(payload) == HEADER.size + width * rows * 4, "ground payload shape")
    values = array("f")
    check(values.itemsize == 4, "32-bit float required")
    values.frombytes(memoryview(payload)[HEADER.size:])
    if sys.byteorder != "little":
        values.byteswap()
    check(all(map(math.isfinite, values)), "nonfinite ground")
    samples = (ct.c_float * len(values)).from_buffer(values)
    return samples, width, rows, dx, dz


def toolkit():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from kritika_client_toolkit.fast_streaming import chd_pack
    finally:
        sys.path.pop(0)
    return chd_pack


@dataclass(frozen=True)
class GroundKey:
    directory: Path
    identity: str

    def load(self):
        check(re.fullmatch("[0-9a-f]{64}:[0-9a-f]{64}", self.identity), "need map SHA:ground SHA")
        source, expected = self.identity.split(":")
        key = key_for(source)
        with toolkit().ResourceCache(self.directory) as cache:
            payload = cache.read(key)
        return decode(payload, source, expected), source
