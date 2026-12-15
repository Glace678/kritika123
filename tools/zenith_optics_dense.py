"""【模块职责】用授权原脸连续帧闭合稠密运动、真实遮挡深度与32位时域A/B，并记录原始计时。
【上游入口与下游输出】同一真索引流的相邻姿态；只写数值、分块校验及全幅散列，不写图像。
【线程模型与不变量】各条带保留历史采样和统计所需重叠；当空历史、错误深度时明确拒绝。
【安全修改指南（供人类与轻量 AI 阅读）】只证明离线实际脸几何，不能宣称原游戏刀光或硬件时延。
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "model_viewer_upgrade"))

from zenith.mesh.rig import mesh_at
from zenith.optics.contracts import VERTEX_ES
from zenith.optics.dense_motion import paint, projected
from zenith.optics.egl32 import Context
from zenith.optics.temporal_reference import rgba, sequence, shader
from zenith_motion_view import face_authority

LIMIT = 1288490188


def dense_shader(weak=False, cut=False):
    source = shader(weak, cut)
    phrase = "historicalAllowed(prior,vec2(domain()),depth,back,DEPTH_THRESHOLD,CAMERA_CUT)"
    if phrase not in source:
        raise ValueError("Changed history shader; confirm dense depth bridge")
    candidate = "historicalAllowed(prior,vec2(domain()),direction.z,back,DEPTH_THRESHOLD,CAMERA_CUT)"
    return source.replace(phrase, candidate).replace("accepted && direction.w > 0.0",
                                                     "accepted && direction.w > 0.0 && depth < 1.0")


def sample_band(context, current, old, first, last, margin, weak, cut):
    color, depth, _, movement = current
    old_color, old_depth = old
    start, stop = max(0, first - margin), min(len(color), last + margin)
    interval = slice(start, stop)
    textures = {"currentColor": rgba(color[interval])}
    if not cut:
        textures.update(oldColor=rgba(old_color[interval]), velocity=movement[interval],
                        currentDepth=rgba(depth[interval]), oldDepth=rgba(old_depth[interval]))
    image, timings = context.draw(VERTEX_ES, dense_shader(weak, cut), textures, color.shape[1], stop - start, 1, 1)
    return image[first - start:last - start, :, 0], timings[0]


def compare_band(healthy, weak, cut, current, previous_depth, previous_ids, first, last):
    color, depth, owners, motion = current
    span = slice(first, last)
    actual = motion[span]
    ys, xs = np.indices(actual.shape[:2], dtype=np.float32)
    before_x = xs + .5 - actual[:, :, 0]
    before_y = ys + first + .5 - actual[:, :, 1]
    xx = np.floor(before_x).astype(np.int32)
    yy = np.floor(before_y).astype(np.int32)
    safe = (xx >= 0) & (xx < color.shape[1]) & (yy >= 0) & (yy < color.shape[0])
    visible = depth[span] < 1.0
    source_ids = previous_ids[np.clip(yy, 0, len(color) - 1), np.clip(xx, 0, color.shape[1] - 1)]
    retained = healthy[:, :, 3] > 0
    bounds = ((before_x >= .5) & (before_x <= color.shape[1] - .5) &
              (before_y >= .5) & (before_y <= len(color) - .5))
    previous_z = previous_depth[np.clip(yy, 0, len(color) - 1), np.clip(xx, 0, color.shape[1] - 1)]
    compatible = (previous_z < 1.0) & (np.abs(previous_z - actual[:, :, 2]) <= .03)
    expected = visible & bounds & compatible
    disagreement = np.count_nonzero(expected != retained)
    if np.any(retained & (~safe | ~visible)):
        raise ValueError("Out of bounds or absent source acquired history")
    if not np.array_equal(cut[:, :, :3], color[span]) or np.any(cut[:, :, 3] != 0):
        raise ValueError("Camera-cut route is not exact current-frame fallback")
    background = ~visible
    if not np.array_equal(healthy[background, :3], color[span][background]):
        raise ValueError("History leaked onto uncovered pixels")
    report = [visible.sum(), retained.sum(), (retained & (source_ids == owners[span])).sum()]
    admitted = (weak[:, :, 3] > 0) & ~retained
    report.extend((admitted.sum(), np.count_nonzero(admitted & (source_ids != owners[span]))))
    report.append(disagreement)
    return np.asarray(report, dtype=np.int64)


def pair(context, current, past, frame):
    started = time.perf_counter_ns()
    height = len(current[0])
    margin = int(np.ceil(np.max(np.abs(current[3][:, :, 1])))) + 3
    if margin > 192:
        raise ValueError("Projection exceeds bounded temporal stripe memory; no clipping was applied")
    totals = np.zeros(6, dtype=np.int64)
    hashes = [hashlib.sha256() for _ in range(3)]
    times = []
    for first in range(0, height, 96):
        last = min(height, first + 96)
        readings = [sample_band(context, current, past[:2], first, last, margin, w, c)
                    for w, c in ((False, False), (True, False), (False, True))]
        valid, weak, cut = [value for value, _ in readings]
        if not all(np.isfinite(image).all() for image, _ in readings):
            raise ValueError("Nonfinite resolved pixels")
        totals += compare_band(valid, weak, cut, current, past[1], past[2], first, last)
        for index, (pixels, _) in enumerate(readings):
            hashes[index].update(pixels.tobytes(order="C"))
        times.append([elapsed for _, elapsed in readings])
    if totals[1] <= 0:
        raise ValueError("No genuine overlapping frame history")
    return {"frame": frame, "stripeHaloRows": margin, "covered": int(totals[0]), "keptHistory": int(totals[1]),
            "keptSameTriangle": int(totals[2]), "weakGuardExtra": int(totals[3]),
            "weakExtraWrongTriangle": int(totals[4]), "historyOracleDisagreements": int(totals[5]),
            "bufferSha256": [h.hexdigest() for h in hashes],
            "stripeResolveWallNs": times, "pairWallNs": time.perf_counter_ns() - started}


def run(options):
    motion, _ = face_authority(options.selection, options.reference, options.capture)
    full = (3840, 2160)
    size = (192, 108) if options.instrument_check else full
    offsets = sequence()
    frames = range(0, 3) if options.instrument_check else range(0, 5)
    evidence = []
    past, past_positions = None, None
    with Context() as live:
        for frame in frames:
            pose = mesh_at(motion, frame)
            planar = projected(motion, pose, size, offsets[frame % 16])
            if past is None:
                past = paint(pose.faces, planar, planar, *size)[:3]
            else:
                current = paint(pose.faces, planar, past_positions, *size)
                evidence.append(pair(live, current, past, frame))
                past = current[:3]
                del current
            past_positions = planar
        renderer = live.renderer
    resident = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    if resident >= LIMIT:
        raise ValueError("Resident budget exceeded")
    return {"pid": os.getpid(), "resolution": size, "renderer": renderer, "peakRssBytes": resident,
            "sourceSha256": motion.report["sourceSha256"], "pairs": evidence,
            "scope": "CPU projected authorized face and software temporal GLES; no native game, art, or hardware"}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for param in ("selection", "reference", "capture", "output"):
        ap.add_argument("--" + param, type=Path, required=True)
    ap.add_argument("--instrument-check", action="store_true")
    options = ap.parse_args()
    os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    os.environ["LIBGL_ALWAYS_SOFTWARE"] = "1"
    result = run(options)
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(result["pid"], result["resolution"], [row["keptHistory"] for row in result["pairs"]])


if __name__ == "__main__":
    main()
