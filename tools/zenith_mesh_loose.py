"""【模块职责】对授权归档真网格和真动作逐帧检查静止帧偏差、精确共边和原始计时。
【上游入口与下游输出】归档选择清单与私有机主描述对照包；输出事实指标而非网格或商业贴图。
【线程模型与不变量】独立进程一次选一个真实动作，不从无描述的不同骨架借用资产。
【安全修改指南（供人类与轻量 AI 阅读）】须保留原始 SHA、校准负例、同骨架与附加链接判定。
"""

import argparse
import json
import os
from pathlib import Path
import sys

THIS = Path(__file__).resolve()
sys.path.insert(0, str(THIS.parents[1]))
sys.path.insert(0, str(THIS.parents[1] / "model_viewer_upgrade"))

from zenith.mesh.loose import calibrate, loose_motion, selected_assets
from zenith.mesh.refine import refine
from zenith_mesh_motion import motion_arrays


def run(options):
    calibration = calibrate(options.reference)
    folder, assets = selected_assets(options.selection)
    actual = loose_motion(folder, assets, options.mesh, options.bone, options.clip)
    negative = False
    if options.mismatched_clip:
        try:
            loose_motion(folder, assets, options.mesh, options.bone, options.mismatched_clip)
        except ValueError as rejected:
            if "does not match the selected bone table" not in str(rejected):
                raise
            negative = True
        if not negative:
            raise ValueError("Mismatched skeleton control was unexpectedly accepted")
    refined, metrics = refine(actual.source)
    report = {"pid": os.getpid(), "calibration": calibration, "motion": actual.report,
              "refinement": metrics, "mismatchedSkeletonRejected": negative,
              "source": motion_arrays(actual, actual.source), "refined": motion_arrays(actual, refined)}
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print("Raw source", actual.report["frames"], "frames", actual.report["bones"], "bones",
          "refined triangles", len(refined.faces), "seam max", report["refined"]["maxSeamGapSourceUnits"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("reference", "selection", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("mesh", "bone", "clip"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--mismatched-clip")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
