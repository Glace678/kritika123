"""【模块职责】把已量化的完整方向距离图写成无损像素布局的 DDS L16，不添加虚构方向。
【上游入口与下游输出】要求所有精确距离方向均已测；输出自带防滤波串色边的 L16 与明确像素尺度。
【线程模型与不变量】函数不写文件；DDS 是容器，量化误差单独核算，不能把它说成游戏光照认证。
【安全修改指南（供人类与轻量 AI 阅读）】修改符号约定时验证全部方向、边缘和独立 DDS 解码。
"""

import math
import struct

import numpy as np

MAGIC = b"DDS "
DDSD_TEXTURE_WITH_PITCH = 0x100F
DDPF_LUMINANCE = 0x20000
DDSCAPS_TEXTURE = 0x1000
UNORM_MAX = 65535


def _validate_scale(scale):
    if (
        isinstance(scale, (bool, np.bool_))
        or not isinstance(scale, (int, float, np.integer, np.floating))
    ):
        raise ValueError("Finite, positive common distance scale needed")
    try:
        value = float(scale)
    except OverflowError as exc:
        raise ValueError("Finite, positive common distance scale needed") from exc
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError("Finite, positive common distance scale needed")
    return value


def encode_unorm(distance, scale):
    scale = _validate_scale(scale)
    field = np.asarray(distance, dtype=np.float64)
    if not np.isfinite(field).all():
        raise ValueError("Finite, positive common distance scale needed")
    if np.any(np.abs(field) > scale):
        raise ValueError("Distance scale would clip source pixels")
    unit = 0.5 + 0.5 * np.clip(field / scale, -1.0, 1.0)
    return np.rint(unit * UNORM_MAX).astype("<u2")


def decode_unorm(samples, scale):
    scale = _validate_scale(scale)
    values = np.asarray(samples, dtype=np.float64)
    if not np.isfinite(values).all():
        raise ValueError("Finite UNORM samples needed")
    with np.errstate(over="ignore"):
        decoded = (2.0 * (values / UNORM_MAX) - 1.0) * scale
    if not np.isfinite(decoded).all():
        raise ValueError("Decoded UNORM values must be finite")
    return decoded


def layout(frames, cols=6, gutter=2):
    original = np.asarray(frames, dtype=np.float64)
    if original.ndim != 3 or not 16 <= len(original) <= 32:
        raise ValueError("A complete 16–32 direction atlas is required")
    if not np.isfinite(original).all() or type(gutter) is not int or not 1 <= gutter <= 4:
        raise ValueError("Uncertain atlas direction or filter gutters")
    valid_shape = all(16 <= size <= 512 for size in original.shape[1:])
    if not valid_shape or type(cols) is not int or not 1 <= cols <= 8:
        raise ValueError("Texture dimensions exceed the known preview domain")
    for frame in original:
        if not np.any(frame < 0) or not np.any(frame > 0):
            raise ValueError("One light direction has no usable shadow boundary")
    height, width = original.shape[1:]
    scale = float(np.max(np.abs(original)))
    coded = encode_unorm(original, scale)
    block_height = height + 2 * gutter
    block_width = width + 2 * gutter
    packed = np.zeros((math.ceil(len(original) / cols) * block_height, cols * block_width), dtype="<u2")
    locations = []
    for index, frame in enumerate(coded):
        row, column = divmod(index, cols)
        left, top = column * block_width, row * block_height
        packed[top:top + block_height, left:left + block_width] = np.pad(frame, gutter, mode="edge")
        locations.append((left + gutter, top + gutter, width, height))
    return packed, {"scalePx": scale, "gutter": gutter, "rectangles": locations,
                    "degreesPerDirection": 360 / len(original),
                    "format": "DDS legacy L16 normalized single-channel, uncompressed, no sRGB"}


def write_l16(atlas):
    texels = np.asarray(atlas)
    if texels.ndim != 2 or texels.dtype != np.dtype("<u2"):
        raise ValueError("DDS L16 expects a little-endian unsigned 16-bit image")
    height, width = texels.shape
    if not 1 <= height <= 4096 or not 1 <= width <= 4096:
        raise ValueError("DDS texture exceeds reviewed bounds")
    header = [124, DDSD_TEXTURE_WITH_PITCH, height, width, width * 2, 0, 0]
    header += [0] * 11
    header += [32, DDPF_LUMINANCE, 0, 16, 0xFFFF, 0, 0, 0]
    header += [DDSCAPS_TEXTURE, 0, 0, 0, 0]
    return MAGIC + struct.pack("<31I", *header) + texels.tobytes(order="C")


def read_l16(data):
    if len(data) < 128 or data[:4] != MAGIC:
        raise ValueError("DDS legacy signature missing")
    fields = struct.unpack_from("<31I", data, 4)
    size, flags, height, width, pitch, depth, levels = fields[:7]
    if size != 124 or flags != DDSD_TEXTURE_WITH_PITCH or pitch != width * 2 or depth or levels:
        raise ValueError("Unexpected legacy DDS header")
    if fields[18:26] != (32, DDPF_LUMINANCE, 0, 16, 0xFFFF, 0, 0, 0) or fields[26] != DDSCAPS_TEXTURE:
        raise ValueError("Unexpected DDS layout; no alternate interpretation")
    if any(fields[7:18]) or any(fields[27:]):
        raise ValueError("DDS reserved fields must not define another image or surface")
    if not 1 <= width <= 4096 or not 1 <= height <= 4096 or len(data) != 128 + width * height * 2:
        raise ValueError("Unexpected DDS payload extent")
    return np.frombuffer(data, dtype="<u2", offset=128).reshape(height, width)
