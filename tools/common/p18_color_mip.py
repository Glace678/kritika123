"""只接受已明确为 sRGB 颜色的普通二维 BC1/2/3 DDS；源文件与首层压缩块完全不改。"""

import hashlib
from pathlib import Path
import struct
import zenith_mips as mip

FMT = {72: b"DXT1", 75: b"DXT3", 78: b"DXT5"}


def dimensions(raw):
    if (
        len(raw) < 128
        or raw[:4] != b"DDS "
        or struct.unpack_from("<I", raw, 4)[0] != 124
    ):
        raise ValueError("需要标准 DDS，不读取私有格式")
    h, w = struct.unpack_from("<II", raw, 12)
    if not (1 <= h <= 16384 and 1 <= w <= 16384 and h * w <= mip.MAX_PIXELS):
        raise ValueError("DDS 颜色尺寸越界")
    return w, h


def describe(raw, explicit_srgb=False):
    w, h = dimensions(raw)
    codec = raw[84:88]
    start = 128
    if codec == b"DX10":
        if len(raw) < 148:
            raise ValueError("不完整 DX10 头")
        fmt, dim, misc, count, alpha = struct.unpack_from("<5I", raw, 128)
        if fmt not in FMT or dim != 3 or misc != 0 or count != 1 or alpha not in {0, 1}:
            raise ValueError(
                "只处理明确 sRGB、平面单张、普通透明度的 BC1/2/3 DX10 图片"
            )
        codec = FMT[fmt]
        start = 148
    elif codec not in mip.MODE or not explicit_srgb:
        raise ValueError("旧 DDS 需明确 --assume-srgb；不对法线/未知纹理猜颜色传递函数")
    count = struct.unpack_from("<I", raw, 28)[0] or 1
    if not 1 <= count <= max(w, h).bit_length():
        raise ValueError("Mip 层数越界")
    return w, h, codec, start, count


def layout(raw, assume=True):
    w, h, codec, start, count = describe(raw, assume)
    pos = start
    ls = []
    for _ in range(count):
        n = mip.level_bytes(w, h, codec)
        ls.append((w, h, pos, n))
        pos += n
        w, h = max(1, w // 2), max(1, h // 2)
    if pos != len(raw):
        raise ValueError("DDS 长度与完整各层不匹配")
    return start, ls


def legacy_top(raw):
    w, h, codec, start, count = describe(raw, True)
    if count != 1:
        raise ValueError("已有多级纹理，不重写")
    header = bytearray(raw[:128])
    header[84:88] = codec
    return bytes(header) + raw[start:]


def rebuild(data, encoder, assume):
    w, h, codec, start, count = describe(data, assume)
    if count != 1:
        raise ValueError("已有多级纹理，不重写")
    layout(data, assume)
    top = legacy_top(data)
    baked, report = mip.bake(top, encoder, layout)
    if start == 128:
        out = baked
    else:
        header = bytearray(data[:148])
        header[4:32] = baked[4:32]
        header[108:112] = baked[108:112]
        out = bytes(header) + baked[128:]
    pos, ls = layout(out, assume)
    if out[pos : pos + ls[0][3]] != data[start:]:
        raise ValueError("首层数据改变")
    return out, {
        "source_kind": "DX10 sRGB" if start == 148 else "explicit legacy sRGB",
        "width": w,
        "height": h,
        "codec": codec.decode(),
        "levels": len(ls),
        "top_unchanged": True,
        "src_sha256": hashlib.sha256(data).hexdigest(),
        "dst_sha256": hashlib.sha256(out).hexdigest(),
        "layers": report["layers"],
    }


def run(a):
    src = a.source.resolve(strict=True)
    exe = a.encoder.resolve(strict=True)
    if not 128 <= src.stat().st_size <= 64 << 20 or exe.name not in {
        "mip_bake",
        "mip_bake.exe",
        "mip_bake_win32.exe",
        "mip_bake_win64.exe",
    }:
        raise ValueError("请选择普通 DDS 和本工程已编译编码器")
    if (
        exe.stat().st_size > 4 << 20
        or hashlib.sha256(exe.read_bytes()).hexdigest() != a.encoder_sha
    ):
        raise ValueError("编码器与固定的本地构建不符")
    out, proof = rebuild(src.read_bytes(), exe, a.assume_srgb)
    with a.output.open("xb") as f:
        f.write(out)
    return proof
