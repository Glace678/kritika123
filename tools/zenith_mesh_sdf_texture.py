"""【模块职责】复测原创示意脸全部24方向的精确 SDF 打包、L16 字节、边界与量化误差。
【上游入口与下游输出】使用本项目独立原创掩码，输出小型 DDS 与不含商业纹理的可核验摘要。
【线程模型与不变量】不裁掉极端距离；拒绝缺方向、非有限、错误头或缺行的 DDS。
【安全修改指南（供人类与轻量 AI 阅读）】必须保留量化误差和全部像素检验，不能解读为运行时 L16 支持。
"""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from zenith.mesh.dds import decode_unorm, layout, read_l16, write_l16
from zenith.mesh.face import bake
from zenith_mesh_oracle import rejects, require


def real_decode(blob, pixels, metadata, original):
    atlas = read_l16(blob)
    require(np.array_equal(atlas, pixels), "Container bytes did not round-trip")
    errors = []
    gutter = metadata["gutter"]
    scale = metadata["scalePx"]
    for frame, box in zip(original, metadata["rectangles"]):
        left, top, width, height = box
        right, bottom = left + width, top + height
        tile = atlas[top:bottom, left:right]
        actual = decode_unorm(tile, scale)
        require(np.array_equal(actual > 0, frame > 0), "Signed output contour shifted")
        errors.append(float(np.max(np.abs(actual - frame))))
        x_indices = np.clip(np.arange(-gutter, width + gutter), 0, width - 1)
        y_indices = np.clip(np.arange(-gutter, height + gutter), 0, height - 1)
        hood = atlas[top - gutter:bottom + gutter, left - gutter:right + gutter]
        require(np.array_equal(hood, tile[y_indices[:, None], x_indices]), "Gutter or corner cross-talk")
    require(max(errors) <= scale / 65535.0 + 1e-12, "UNORM error above half quantizer step")
    return max(errors)


def pillow_read(blob, expected):
    try:
        with Image.open(io.BytesIO(blob)) as image:
            array = np.asarray(image)
            if not np.array_equal(array, expected):
                return {"status": "MISMATCH", "pixels": None, "mode": image.mode}
            return {"status": "INDEPENDENT_PIL_EXACT", "pixels": int(array.size), "mode": image.mode}
    except (OSError, ValueError, NotImplementedError) as reject:
        return {"status": "READER_UNSUPPORTED", "reason": str(reject)[:200]}


def ffmpeg_read(path, pixels):
    decoder = shutil.which("ffmpeg")
    if decoder is None:
        return {"status": "READER_UNAVAILABLE"}
    command = [decoder, "-v", "error", "-i", str(path), "-frames:v", "1",
               "-f", "rawvideo", "-pix_fmt", "gray16le", "pipe:1"]
    result = subprocess.run(command, capture_output=True, timeout=20, check=False)
    require(result.returncode == 0, "Installed FFmpeg did not decode L16")
    require(result.stdout == pixels.tobytes(order="C"), "Independent FFmpeg decoder changed L16 texels")
    return {"status": "INDEPENDENT_FFMPEG_EXACT", "pixels": int(pixels.size),
            "decodedSha256": hashlib.sha256(result.stdout).hexdigest()}


def run(options):
    _, _, frames = bake(options.size)
    begin = time.perf_counter_ns()
    pixels, metadata = layout(frames)
    blob = write_l16(pixels)
    built = time.perf_counter_ns() - begin
    max_error = real_decode(blob, pixels, metadata, frames)
    wrong = bytearray(blob)
    wrong[20] ^= 1
    rejects(read_l16, blob[:-1])
    rejects(read_l16, bytes(wrong))
    rejects(layout, frames[:-10])
    rejects(layout, frames, 3.5)
    reserved = bytearray(blob)
    reserved[112] ^= 1
    rejects(read_l16, bytes(reserved))
    options.output.mkdir()
    path = options.output / "original-demo-l16.dds"
    path.write_bytes(blob)
    external = {"pillow": pillow_read(blob, pixels), "ffmpeg": ffmpeg_read(path, pixels)}
    result = {"pid": os.getpid(), "scope": "original analytic demonstration; no native installation or D3D9 test",
              "method": metadata, "atlasPixels": pixels.size, "tilePixels": frames.size,
              "maxQuantizationPx": max_error, "encodedBytes": len(blob), "encodeNs": built,
              "external": external, "sourceDistancesSha256": hashlib.sha256(frames.tobytes()).hexdigest(),
              "ddsSha256": hashlib.sha256(blob).hexdigest(), "negativeChecks": 5}
    with (options.output / "receipt.json").open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(result["atlasPixels"], "atlas px;", max_error, "max quantization px;", result["external"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, choices=(64, 128, 256), default=128)
    parser.add_argument("--output", required=True, type=Path)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
