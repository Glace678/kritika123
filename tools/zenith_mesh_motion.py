"""【模块职责】在两个已提供的真实动画包上检查静止帧、实际变形及同源等权接缝保持。
【上游入口与下游输出】只读用户 ZIP 的显式描述成员，输出帧级几何摘要、公开前需剔除私有资产。
【线程模型与不变量】无商业贴图输出；正例仅凭已验证字段，负例不能把错散列或错帧当合法。
【安全修改指南（供人类与轻量 AI 阅读）】不能把任意动作当作表情，也不能把离线 LBS 说成游戏内 DQS。
"""

import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import zipfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "model_viewer_upgrade"))

from zenith.mesh.refine import refine
from zenith.mesh.rig import checked_member, descriptor, load, mesh_at


def require(passed, detail):
    if not passed:
        raise AssertionError(detail)


def original_pairs(surface):
    groups = defaultdict(list)
    for index, position in enumerate(surface.positions):
        key = tuple(position) + tuple(surface.weights[index])
        groups[key].append(index)
    result = []
    for sequence in groups.values():
        result.extend((sequence[0], current) for current in sequence[1:])
    return np.asarray(result, dtype=np.int64).reshape(-1, 2)


def motion_arrays(motion, surface):
    begin = time.perf_counter_ns()
    frames = []
    samples = []
    pairs = original_pairs(surface)
    gaps = []
    for index in range(len(motion.skin)):
        start = time.perf_counter_ns()
        geometry = mesh_at(motion, index, surface)
        samples.append(time.perf_counter_ns() - start)
        points = geometry.positions
        frames.append(points)
        delta = points[pairs[:, 0]] - points[pairs[:, 1]]
        gaps.append(float(np.max(np.linalg.norm(delta, axis=1), initial=0.0)))
    points = np.asarray(frames)
    motion_size = np.linalg.norm(points - points[0], axis=2)
    want = hashlib.sha256(points.astype("<f8").tobytes()).hexdigest()
    require(float(motion_size.max()) > 1e-6, "Clip geometry remained static")
    require(max(gaps) <= 1e-12, "Verified equal-skin seam separated")
    return {"positionFramesSha256": want, "samplesNs": samples, "seconds": (len(samples) - 1) / motion.fps,
            "maxMotionSourceUnits": float(motion_size.max()),
            "p95MotionSourceUnits": float(np.quantile(motion_size, .95)),
            "verifiedExactWeightSeamPairs": len(pairs), "maxSeamGapSourceUnits": max(gaps),
            "elapsedNs": time.perf_counter_ns() - begin}


def negative_checks(options, motion):
    for invalid in (-1, len(motion.skin)):
        try:
            mesh_at(motion, invalid)
        except ValueError:
            continue
        raise AssertionError("Unknown frame accepted")
    with zipfile.ZipFile(options.archive, "r") as bundle:
        folder, given, _ = descriptor(bundle, options.descriptor)
        model = given["source_files"]["mesh"]
        altered = dict(model, sha256="0" * 64)
        try:
            checked_member(bundle, folder, altered)
        except ValueError as failure:
            require("does not match" in str(failure), "Unexpected rejection")
            return 3
    raise AssertionError("An unrelated digest was accepted")


def run(options):
    motion = load(options.archive, options.descriptor)
    refined, info = refine(motion.source)
    result = {"scope": "Authenticated owner file checks, offline LBS, never assert native animation replacement",
              "pid": os.getpid(), "motion": motion.report, "refinement": info,
              "source": motion_arrays(motion, motion.source), "refined": motion_arrays(motion, refined),
              "negativeChecks": negative_checks(options, motion)}
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print("Frames", motion.report["frames"], "native bones", motion.report["bones"],
          "strict refined seams", result["refined"]["verifiedExactWeightSeamPairs"])


def main():
    parse = argparse.ArgumentParser(description=__doc__)
    parse.add_argument("--archive", type=Path, required=True)
    parse.add_argument("--descriptor", required=True)
    parse.add_argument("--output", type=Path, required=True)
    run(parse.parse_args())


if __name__ == "__main__":
    main()
