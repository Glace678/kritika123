# 【模块职责】只对单层 BC1、BC2、BC3 颜色图生成次级 Mip；不修改原始首层及源文件。
# 【上游入口与下游输出】P9 纹理审核器给定明确授权的哈希与用途；输出单独覆盖目录，或仅返回假定 sRGB 的只读评估。
# 【线程模型与不变量】每次调用编译受控 C++ 源码，子进程仅接收解码字节；每层独立解码核验，禁止未知用途自动上架。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改格式支持后运行 test_zenith_mips.py，复查原始头、非方形边缘、透明像素、回滚与输出哈希。

from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops, ImageStat


STREAM = Path(__file__).resolve().parents[1] / "kritika_client_toolkit" / "fast_streaming"
MODE = {b"DXT1": 1, b"DXT3": 2, b"DXT5": 3}
MAX_PIXELS = 16 * 1024 * 1024


def require(test, reason):
    if not test:
        raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


def level_bytes(width, height, codec):
    size = 16
    if codec == b"DXT1":
        size = 8
    return ((width + 3) // 4) * ((height + 3) // 4) * size


def inspect_top(data):
    require(128 <= len(data) <= 64 << 20 and data[:4] == b"DDS ", "DDS length")
    size, flags, height, width, pitch, depth, count = struct.unpack_from("<7I", data, 4)
    desc, encoding, codec = struct.unpack_from("<II4s", data, 76)
    caps, extra = struct.unpack_from("<II", data, 108)
    require(size == 124 and flags & 0x1007 == 0x1007 and caps & 0x1000, "DDS flags")
    require(desc == 32 and encoding in (4, 5) and codec in MODE, "BC1 / BC2 / BC3 required")
    require(not extra and depth <= 1 and not flags & 0x800000, "flat texture required")
    require(count <= 1 and 1 <= min(width, height) and 2 <= max(width, height) <= 16384, "dimensions")
    require(width * height <= MAX_PIXELS, "decode budget")
    size = level_bytes(width, height, codec)
    require(len(data) == 128 + size and pitch in (0, size), "top missing or padded")
    return width, height, codec


def patched(data, width, height, codec):
    header = bytearray(data[:128])
    flags, = struct.unpack_from("<I", header, 8)
    struct.pack_into("<I", header, 8, (flags | 0xa0000) & ~8)
    struct.pack_into("<I", header, 20, level_bytes(width, height, codec))
    struct.pack_into("<I", header, 28, max(width, height).bit_length())
    struct.pack_into("<I", header, 108, 0x401008)
    return bytes(header)


@contextmanager
def native():
    with TemporaryDirectory(prefix="zenith-mip-") as scratch:
        executable = Path(scratch) / "mip_bake"
        if os.name == "nt":
            executable = executable.with_suffix(".exe")
        flags = ["-std=c++17", "-O3", "-ffp-contract=off", "-fno-fast-math", "-Wall", "-Wextra", "-Werror"]
        command = ["g++", *flags, str(STREAM / "mip_bake.cpp"), "-o", str(executable)]
        subprocess.run(command, check=True, timeout=180)
        yield executable


def decode(data, dimensions, codec):
    width, height = dimensions
    require(len(data) == level_bytes(width, height, codec), "incorrect BC payload")
    return Image.frombytes("RGBA", dimensions, data, "bcn", (MODE[codec],))


def invoke(encoder, image, codec):
    require(image.mode == "RGBA" and image.width * image.height <= MAX_PIXELS, "image budget")
    args = [str(encoder), str(image.width), str(image.height), chr(codec[-1]), "--inspect"]
    proc = subprocess.run(args, input=image.tobytes(), capture_output=True, check=True, timeout=180)
    return proc.stdout


def difference(source, result):
    # 透明区不见光，RGB 按 alpha 预乘后比较；保留 alpha 误差以免透明丢失被掩盖。
    diff = ImageChops.difference(source.convert("RGBa"), result.convert("RGBa"))
    return ImageStat.Stat(diff).rms


def levels(stream, width, height, codec):
    cursor = 0
    while width > 1 or height > 1:
        width = max(width // 2, 1)
        height = max(height // 2, 1)
        end = cursor + level_bytes(width, height, codec)
        pixels = end + 4 * width * height
        require(pixels <= len(stream), "missing compressed or uncompressed layer")
        reference = Image.frombytes("RGBA", (width, height), stream[end:pixels])
        blocks = stream[cursor:end]
        reconstructed = decode(blocks, (width, height), codec)
        yield blocks, reference, reconstructed
        cursor = pixels
    require(cursor == len(stream), "trailing data")


def bake(data, encoder, verify_layout):
    width, height, codec = inspect_top(data)
    source = decode(data[128:], (width, height), codec)
    stream = invoke(encoder, source, codec)
    layers = []
    output = bytearray(patched(data, width, height, codec))
    output.extend(data[128:])
    for blocks, pixels, decoded in levels(stream, width, height, codec):
        layers.append(dict(size=pixels.size, bytes=len(blocks), sha256=digest(blocks),
                           decoded=digest(decoded.tobytes()), rms=difference(pixels, decoded)))
        output.extend(blocks)
    output = bytes(output)
    start, sizes = verify_layout(output)
    require(start == 128 and sizes[-1][:2] == (1, 1), "pyramid extent")
    require(len(sizes) == len(layers) + 1 == max(width, height).bit_length(), "mip count")
    require(output[128:len(data)] == data[128:], "top surface changed")
    report = dict(size=(width, height), codec=codec.decode(), sourceSHA256=digest(data), layers=layers,
                  before=len(data), after=len(output), result=digest(output), topSHA256=digest(data[128:]))
    return output, report


def read_row(root, row, safe):
    name = row["path"]
    path = safe(root, name)
    require(path.is_file() and path.stat().st_size <= 64 << 20, "source bound")
    data = path.read_bytes()
    require(digest(data) == row["sha256"], "source drift: " + name)
    return path, data


def process(root, target, row, encoder, helpers, audit_only):
    safe, write, verify_layout = helpers
    source, data = read_row(root, row, safe)
    converted, record = bake(data, encoder, verify_layout)
    record["path"] = row["path"]
    if not audit_only:
        require(row.get("usage") == "srgb-color-straight", "missing explicit color intent")
        write(target / "overlays", row["path"], converted)
        restored = safe(target / "overlays", row["path"]).read_bytes()
        require(restored == converted and data[:128] + restored[128:len(data)] == data, "restore proof")
    require(source.read_bytes() == data, "source changed while processing")
    return record


def compile_mips(root, destination, manifest, helpers, audit_only):
    require(root.is_dir() and not root.is_symlink() and not destination.exists(), "new output required")
    require(not destination.resolve().is_relative_to(root.resolve()), "in-place output")
    require(not manifest.is_symlink() and manifest.stat().st_size <= 8 << 20, "manifest size")
    rows = json.loads(manifest.read_bytes())["textures"]
    require(isinstance(rows, list) and 1 <= len(rows) <= 100000, "empty or too many rows")
    require(len({row["path"].casefold() for row in rows}) == len(rows), "ambiguous path")
    if not audit_only:
        require(all(row.get("usage") == "srgb-color-straight" for row in rows), "explicit intent required")
    destination.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=destination.parent) as temporary, native() as encoder:
        output = Path(temporary) / "package"
        output.mkdir()
        files = [process(root, output, row, encoder, helpers, audit_only) for row in rows]
        summary = dict(files=len(files), overlays=int(not audit_only) * len(files),
                       layers=sum(len(f["layers"]) for f in files), assumption_only=audit_only,
                       source_bytes=sum(f["before"] for f in files), compiled_bytes=sum(f["after"] for f in files))
        report = dict(summary=summary, transfer="sRGB; straight alpha", kernel="Kaiser", beta=6.5, files=files)
        text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
        (output / "mip-report.json").write_text(text + "\n", encoding="utf-8")
        require(not destination.exists() and not destination.is_symlink(), "output conflict")
        output.rename(destination)
    return summary
