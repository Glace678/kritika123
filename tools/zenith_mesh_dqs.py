"""【模块职责】逐帧对比真实关节动作的离线 LBS 和 DQS，并独立测 160° 扭管保半径反例。
【上游入口与下游输出】已校准的同骨架合法松散原件；输出每帧凭据、样本分布和不通过项。
【线程模型与不变量】无体积主观推断；局部刚体算例和真实开放衣物分别报告。
【安全修改指南（供人类与轻量 AI 阅读）】修改 GPU 或进游戏之前不能把此 CPU 收据说成真实引擎升级。
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

import numpy as np
from scipy.spatial.transform import Rotation

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "model_viewer_upgrade"))

from zenith.mesh.dqs import deform, rigid_palette, weighted_rotation
from zenith.mesh.loose import calibrate, loose_motion, selected_assets
from zenith.mesh.native import Surface
from zenith.mesh.refine import refine
from zenith.mesh.rig import posed
from zenith_mesh_motion import original_pairs, require


def twist_control():
    angle = np.linspace(0, 2 * np.pi, 384, endpoint=False)
    ring = np.column_stack((np.cos(angle), np.sin(angle), np.zeros(len(angle))))
    pose = np.repeat(np.eye(4)[None], 2, axis=0)
    pose[1, :3, :3] = Rotation.from_euler("z", 160, degrees=True).as_matrix()
    weights = np.full((len(ring), 2), .5)
    test = Surface("mathematical ring", "", ring, ring, np.zeros((0, 3), dtype=int),
                   ring[:, :2], weights, np.arange(2), np.empty(0, dtype=int), True)
    dqs, checks = deform(test, pose)
    lbs = posed(test, pose)
    radius = np.linalg.norm(dqs.positions[:, :2], axis=1)
    collapsed = np.linalg.norm(lbs.positions[:, :2], axis=1)
    require(np.max(np.abs(radius - 1)) < 1e-12, "Rigid ring radii")
    require(np.max(np.abs(collapsed - np.cos(np.radians(80)))) < 1e-12, "LBS analytic shrink")
    real, dual, _ = rigid_palette(pose)
    baseline = weighted_rotation(weights, real, dual)
    real[1] *= -1
    dual[1] *= -1
    alternate = weighted_rotation(weights, real, dual)
    sign_error = max(float(np.max(np.abs(left - right))) for left, right in zip(baseline, alternate))
    require(sign_error < 1e-12, "Antipodal input changed the blend")
    pose[1, 1, :3] *= 1.02
    try:
        deform(test, pose)
    except ValueError as error:
        require("nonrigid" in str(error), "Unexpected scaling control")
    else:
        raise AssertionError("Nonrigid transform accepted as a rigid dual quaternion")
    return dict(dqsMaxRadiusDrift=float(np.max(np.abs(radius - 1))),
                lbsRadius=float(collapsed.mean()), signError=sign_error, nonrigidRejected=True, **checks)


def measure(motion, surface):
    seam_pairs = original_pairs(surface)
    lbs_ns, dqs_ns = [], []
    largest = []
    pose_hash = hashlib.sha256()
    for frame in motion.skin:
        before = time.perf_counter_ns()
        base = posed(surface, frame)
        middle = time.perf_counter_ns()
        alternate, quality = deform(surface, frame)
        after = time.perf_counter_ns()
        lbs_ns.append(middle - before)
        dqs_ns.append(after - middle)
        pose_hash.update(alternate.positions.astype("<f8").tobytes())
        gaps = alternate.positions[seam_pairs[:, 0]] - alternate.positions[seam_pairs[:, 1]]
        gap = float(np.max(np.linalg.norm(gaps, axis=1), initial=0))
        require(gap <= 1e-12, "Previously verified equal-skin wedges split")
        distance = np.linalg.norm(alternate.positions - base.positions, axis=1)
        quality.update(maxDifferenceSourceUnits=float(max(distance)), exactSeamGap=gap)
        largest.append(quality)
    affected = max(row["maxDifferenceSourceUnits"] for row in largest)
    require(affected > 1e-6, "Expected a real deformation difference")
    return {"originalSourceUnitsDifferences": largest, "lbsSamplesNs": lbs_ns, "dqsSamplesNs": dqs_ns,
            "deformedFrameDigest": pose_hash.hexdigest(), "equalWeightSeamPairs": len(seam_pairs)}


def run(options):
    calibration = calibrate(options.reference)
    folder, records = selected_assets(options.selection)
    motion = loose_motion(folder, records, options.mesh, options.bone, options.clip)
    alternate, _ = refine(motion.source)
    result = {"scope": "Offline rigid DQS on verified real transforms, plus analytical synthetic ring",
              "pid": os.getpid(), "calibration": calibration, "manifest": motion.report,
              "control": twist_control(), "original": measure(motion, motion.source),
              "refined": measure(motion, alternate)}
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")
    before = max(row["maxDifferenceSourceUnits"] for row in result["original"]["originalSourceUnitsDifferences"])
    print("DQS", result["pid"], "frames", motion.report["frames"], "max LBS vs DQS", before)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for path in ("reference", "selection", "output"):
        parser.add_argument("--" + path, type=Path, required=True)
    for field in ("mesh", "bone", "clip"):
        parser.add_argument("--" + field, required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
