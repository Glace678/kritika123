"""【模块职责】在内存闭环真实脸两个主 UV 图的 24 方向 EDT、DDS L16 量化与独立解码。
【上游入口与下游输出】读取已授权的原脸几何，不复制原件；只输出距离误差、字节摘要及性能原数。
【线程模型与不变量】两个镜像复用图独立，全部图像字节只在内存；原纹理美术和原生运行时均不出证。
【安全修改指南（供人类与轻量 AI 阅读）】不得把几何代理产生的距离写成可分发角色资源；保留独立解码。
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "model_viewer_upgrade"))

from zenith.mesh.dds import layout, write_l16
from zenith.mesh.edt import phase_sample
from zenith.mesh.face_capture import FACE_MESH, capture_list
from zenith.mesh.face_charts import primary_pair
from zenith.mesh.native import read_surface
from zenith.mesh.uv_atlas import bake_directional, directional_shadows, scene_atlas
from zenith_mesh_face import compare_pixels
from zenith_mesh_oracle import require
from zenith_mesh_sdf_texture import real_decode


def independent(blob, expected, decoder):
    require(hasattr(os, "memfd_create"), "The independent Linux decoder needs a seekable RAM descriptor")
    descriptor = os.memfd_create("zenith-face-analysis", os.MFD_CLOEXEC)
    with os.fdopen(descriptor, "w+b") as image:
        image.write(blob)
        image.flush()
        image.seek(0)
        command = [decoder, "-v", "error", "-f", "dds_pipe", "-i", f"/proc/self/fd/{descriptor}",
                   "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray16le", "pipe:1"]
        response = subprocess.run(command, capture_output=True, timeout=15, check=False, pass_fds=(descriptor,))
    require(response.returncode == 0, "Independent DDS decoder did not accept memory descriptor")
    require(response.stdout == expected.tobytes(order="C"), "Independent DDS decoder changed face samples")
    return hashlib.sha256(response.stdout).hexdigest()


def probe(surface, triangles, size, decoder):
    normals, valid, coverage = scene_atlas(surface.uv, triangles, surface.normals, size)
    masks = directional_shadows(normals, valid)
    before = time.perf_counter_ns()
    layers, unsupported = bake_directional(masks)
    elapsed = time.perf_counter_ns() - before
    require(not unsupported and len(layers) == 24, "Original chart did not prove all directions")
    numbers = np.asarray(list(layers.values()))
    compared = compare_pixels(masks, layers, valid)
    before = time.perf_counter_ns()
    pixels, meta = layout(numbers)
    blob = write_l16(pixels)
    packing = time.perf_counter_ns() - before
    max_error = real_decode(blob, pixels, meta, numbers)
    require(np.array_equal(phase_sample(numbers, -180), phase_sample(numbers, 180)), "Light cycle seam")
    end = phase_sample(numbers, -180 + 1e-5)
    start = phase_sample(numbers, 180 - 1e-5)
    smooth_join = float(np.max(np.abs(end - start)))
    require(smooth_join < 1e-4, "Discontinuity at local phase join")
    report = {"coverage": coverage, "independentDistance": compared, "directions": len(layers),
              "distanceNs": elapsed, "packNs": packing, "atlasPixels": pixels.size, "atlasBytes": len(blob),
              "maxQuantizationPx": max_error, "tinyPhaseJoinDeltaPx": smooth_join,
              "ddsSha256": hashlib.sha256(blob).hexdigest(),
              "externalRawSha256": independent(blob, pixels, decoder)}
    return report, (masks, valid)


def main():
    options = argparse.ArgumentParser(description=__doc__)
    for name in ("capture", "output"):
        options.add_argument("--" + name, type=Path, required=True)
    args = options.parse_args()
    decoder = shutil.which("ffmpeg")
    require(decoder is not None, "Independent FFmpeg decoder is required for this receipt")
    asset, hashes = capture_list(args.capture, (FACE_MESH,))
    surface = read_surface(asset[FACE_MESH])
    charts, layout_report = primary_pair(surface)
    reports, tests = [], []
    for chart in charts:
        values, mask = probe(surface, chart, 48, decoder)
        reports.append(values)
        tests.append(mask)
    shared = tests[0][1] & tests[1][1]
    delta = int(np.count_nonzero(tests[0][0][:, shared] != tests[1][0][:, shared]))
    require(np.any(shared) and delta > 0, "Merging opposing original charts did not trigger negative example")
    result = {"pid": os.getpid(), "faceSourceSha256": hashes[FACE_MESH], "chartTopology": layout_report,
              "charts": reports, "interChartUvOverlapPixels": int(shared.sum()),
              "differentSharedDirectionPx": delta,
              "scope": "real UV proxy in RAM; original art and desktop engine not tested"}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, allow_nan=False, indent=2)
        stream.write("\n")
    print(result["pid"], "overlapping but different light samples", delta)


if __name__ == "__main__":
    main()
