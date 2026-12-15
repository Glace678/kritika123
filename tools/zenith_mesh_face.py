"""【模块职责】对已授权原版面部网格和同代动作验证头部相对形变及 UV 遮光 EDT。
【上游入口与下游输出】明确三件有散列的归档源；输出头部刚体校正、UV 光照和全像素真值，不导出肖像。
【线程模型与不变量】逐帧计算且仅持有测量数组；未知头部骨、重盖和全黑方向如实标注。
【安全修改指南（供人类与轻量 AI 阅读）】禁止把根据法线生成的光照场标记为原游戏提供的脸部贴图。
"""

import argparse
import json
import os
from pathlib import Path
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "model_viewer_upgrade"))

from zenith.mesh.loose import calibrate, loose_motion, selected_assets
from zenith.mesh.rig import mesh_at, require
from zenith.mesh.uv_atlas import AmbiguousAtlas, bake_directional, directional_shadows, scene_atlas
from zenith_mesh_oracle import brute_squared


def relative_points(motion, frame, head_index):
    mesh = mesh_at(motion, frame)
    head = motion.skin[frame, head_index]
    inverse = np.linalg.inv(head)
    recovery = mesh.positions @ inverse[:3, :3].T + inverse[:3, 3]
    return recovery


def face_tracks(motion, base_name):
    try:
        head = motion.bone_names.index(base_name)
    except ValueError as error:
        raise ValueError("No source-proven head bone") from error
    first = relative_points(motion, 0, head)
    drift = []
    samples = []
    for frame in range(len(motion.skin)):
        begin = time.perf_counter_ns()
        later = relative_points(motion, frame, head)
        distances = np.linalg.norm(later - first, axis=1)
        samples.append(time.perf_counter_ns() - begin)
        drift.append({"frame": frame, "maxSourceUnits": float(max(distances)),
                      "p95SourceUnits": float(np.quantile(distances, .95)),
                      "verticesMovedAbove1e6Neg": int(np.count_nonzero(distances > 1e-6))})
    return {"head": base_name, "maxRelativeSourceUnits": max(row["maxSourceUnits"] for row in drift),
            "samplesNs": samples, "drifts": drift}


def compare_pixels(masks, atlas, valid):
    pixels = 0
    max_error = 0.0
    full = 0
    for number, outcome in atlas.items():
        mask = masks[number]
        outside = brute_squared(~mask)
        inside = brute_squared(mask)
        expected = np.where(mask, np.sqrt(outside), -np.sqrt(inside))
        max_error = max(max_error, float(np.max(np.abs(outcome - expected))))
        require(np.array_equal(outcome, expected), "Atlas differs from true nearest opposing pixels")
        pixels += mask.size
        full += int(np.array_equal(mask, valid))
    return {"pixelsCompared": pixels, "maxAbsoluteErrorPx": max_error, "allValidTexelsLitDirections": full}


def lights(surface, size):
    try:
        normals, valid, notes = scene_atlas(surface.uv, surface.faces, surface.normals, size)
    except AmbiguousAtlas as failure:
        return dict(failure.metrics, status="NO_UNAMBIGUOUS_TEXELS", pixelsCompared=0)
    notes["status"] = "IDENTIFIED_TEXELS_ONLY"
    masks = directional_shadows(normals, valid)
    fields, unsupported = bake_directional(masks)
    require(bool(fields), "No selected direction contains a visible light boundary")
    checked = compare_pixels(masks, fields, valid)
    directed = np.count_nonzero(masks != np.roll(masks, 1, axis=0), axis=0)
    notes.update(checked)
    notes["angles"] = len(masks)
    notes["finiteSignedFields"] = len(fields)
    notes["unsupportedEmptyOrFullFields"] = unsupported
    notes["maxLightTransitionsPerUvPixel"] = int(directed.max())
    notes["scope"] = "actual UV1 and per-vertex normals, analytical light, not imported hair/skin materials"
    return notes


def run(options):
    receipt = calibrate(options.reference)
    root, catalog = selected_assets(options.selection)
    ring = loose_motion(root, catalog, options.mesh, options.bone, options.clip)
    proof = {"pid": os.getpid(), "calibration": receipt, "nativeMotion": ring.report,
             "headRelative": face_tracks(ring, options.head), "directedUv": lights(ring.source, options.size),
             "scope": "private offline geometry metrics, no exported commercial face, no native playback claim"}
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(proof, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print("Frames", ring.report["frames"], "UV pixels", proof["directedUv"]["pixelsCompared"],
          "relative face candidate displacement", proof["headRelative"]["maxRelativeSourceUnits"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for path in ("reference", "selection", "output"):
        parser.add_argument("--" + path, type=Path, required=True)
    for member in ("mesh", "bone", "clip"):
        parser.add_argument("--" + member, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--size", type=int, default=48, choices=(32, 48, 64))
    run(parser.parse_args())


if __name__ == "__main__":
    main()
