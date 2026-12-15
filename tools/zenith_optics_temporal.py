"""【模块职责】在真实 GLES RGBA32F 模式对时域缓冲和遮挡反例逐像素作证，并量原脸实际投影运动。
【上游入口与下游输出】构造有真深度和运动的原创序列；另读取明确授权脸的已有姿态，不输出像素。
【线程模型与不变量】单CPU、一次执行一个软件图形队列；报告 GPU 抽样阶段而非硬件或游戏耗时。
【安全修改指南（供人类与轻量 AI 阅读）】严禁把程序条带说成原生刀光或把顶点运动冒充全像素真机。
"""

import argparse
import json
import os
from pathlib import Path
import resource
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "model_viewer_upgrade"))

from zenith.optics.contracts import VERTEX_ES
from zenith.optics.egl32 import Context
from zenith.optics.temporal_reference import cpu, inputs, moving_plate, sequence, shader
from zenith.mesh.rig import mesh_at
from zenith_motion_view import face_authority


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def run_plates():
    scenario = moving_plate()
    textures = inputs(scenario)
    present = textures["currentColor"][:, :, :3]
    emerged = scenario[-1]
    receipts = []
    with Context() as live:
        for weak, cut in ((False, False), (True, False), (False, True)):
            active_textures = {"currentColor": textures["currentColor"]} if cut else textures
            values, samples = live.draw(VERTEX_ES, shader(weak, cut), active_textures, 64, 48, 1, 30)
            actual = values[:, :, 0, :]
            expected = cpu(scenario, weak, cut)
            max_error = float(np.max(np.abs(actual - expected)))
            require(max_error <= 5e-6, "Software GLSL ES and independent CPU temporal color diverged")
            ghost = np.abs(actual[emerged, :3] - present[emerged])
            receipts.append({"disabledDepthGuard": weak, "cameraCut": cut,
                             "referenceMaxError": max_error, "revealedPixels": int(emerged.sum()),
                             "revealedGhostAbsoluteMax": float(ghost.max()), "gpuWallSamplesNs": samples,
                             "historyMin": float(actual[:, :, 3].min()),
                             "historyMax": float(actual[:, :, 3].max()),
                             "keptFastAlphaMin": float(actual[30, 28, 3])})
        device=live.renderer
    healthy, broken, detached = receipts
    require(healthy["revealedGhostAbsoluteMax"] == 0, "Revealed surfaces accepted history")
    require(broken["revealedGhostAbsoluteMax"] > .005, "Depth guard negative control did not fail")
    require(detached["historyMax"] == 0, "Camera cut accepted history")
    require(abs(healthy["keptFastAlphaMin"] - .15) < 1e-6, "High speed did not approach source .15 alpha")
    return {"renderer": device, "cases": receipts, "scope": "procedural foreground/background, not native strike"}


def project_points(points, center, diagonal, jitter):
    width, height = 1000, 640
    inclination = np.deg2rad(9)
    local = (points - center) / diagonal
    projected = local[:, [0, 1, 2]].copy()
    projected[:, 1] = np.cos(inclination) * local[:, 1] - np.sin(inclination) * local[:, 2]
    screen = projected[:, :2] * (2.02 / np.array([width / height, 1])) * np.array([width / 2, height / 2])
    return screen + np.array([width / 2, height / 2]) + jitter


def verified_vertex_motion(motion):
    base=motion.source.positions
    center=(base.min(axis=0) + base.max(axis=0)) * .5
    diagonal=float(np.linalg.norm(np.ptp(base, axis=0)))
    offsets = sequence()
    require(np.max(np.abs(offsets)) <= .5 and len(np.unique(offsets, axis=0)) == 16, "Invalid Halton period")
    tracks=[]
    for index in (1, 3, 15, 16, 159, 160):
        first = mesh_at(motion, index - 1)
        second = mesh_at(motion, index)
        a = project_points(first.positions, center, diagonal, offsets[(index - 1) % 16])
        b = project_points(second.positions, center, diagonal, offsets[index % 16])
        no_jitter = b - a - offsets[index % 16] + offsets[(index - 1) % 16]
        expected = project_points(second.positions, center, diagonal, [0, 0])
        expected -= project_points(first.positions, center, diagonal, [0, 0])
        error=float(np.max(np.abs(no_jitter - expected)))
        require(error < 5e-13, "Subpixel shift contaminated true pose movement")
        size=np.linalg.norm(no_jitter, axis=1)
        tracks.append({"frame":index, "vertices":len(size), "motionPeakPixels":float(np.max(size)),
                       "motionP95Pixels":float(np.quantile(size, .95)), "jitterRemovalMaxErrorPx":error})
    return {"scope":"real face vertex projection only; no dense velocity/occlusion from game",
            "frames":tracks, "halton2_3":offsets.tolist(), "sourceSha256":motion.report["sourceSha256"]}


def main():
    os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    os.environ["LIBGL_ALWAYS_SOFTWARE"] = "1"
    opts = argparse.ArgumentParser(description=__doc__)
    for key in ("selection", "reference", "capture", "output"):
        opts.add_argument("--" + key, type=Path, required=True)
    args=opts.parse_args()
    samples=run_plates()
    face, _=face_authority(args.selection, args.reference, args.capture)
    motion = verified_vertex_motion(face)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    require(peak < 1288490188, "Persistent process memory budget exceeded")
    result={"pid":os.getpid(), "software":samples, "authoredFaceMotion":motion, "rssPeak":peak}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(result["pid"], [case["revealedGhostAbsoluteMax"] for case in samples["cases"]])


if __name__ == "__main__":
    main()
