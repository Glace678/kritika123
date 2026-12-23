#!/usr/bin/env python3
# 【模块职责】分派七项 Cycles 演示作业并按本次命令选择输出。
# 【上游入口与下游输出】Blender --python 传入作业与帧参数，分发给对应场景组件。
# 【线程模型与不变量】每次调用各持有一份 StudioRun，禁止跨次沿用输出路径。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改路由后在同一解释器连续运行两个不同输出的作业。
"""Dispatch the seven P9 Cycles jobs. Path and frame arguments belong to one invocation."""
from functools import partial
from pathlib import Path
import sys
from typing import NamedTuple


class StudioRun(NamedTuple):
    root: Path
    out: Path
    job: str
    argv: tuple


def main(argv):
    if len(argv) < 3:
        raise ValueError("expected RESOURCE_ROOT OUTPUT JOB [job arguments]")
    run = StudioRun(Path(argv[0]).resolve(), Path(argv[1]).resolve(), argv[2], tuple(argv))
    run.out.mkdir(parents=True, exist_ok=True)

    if run.job in ("physics", "hydro-film"):
        from p9_cycles_water import water
        if run.job == "physics":
            frames = (22, 15, 41, 64, 81, 109)
        else:
            from p9_cycles_motion import film_range
            frames = film_range(run)
        for frame in frames:
            water(run, frame)
    elif run.job == "rig":
        from p9_cycles_rig import native_lod
        native_lod(run)
    elif run.job == "face":
        from p9_cycles_surfaces import sdf
        sdf(run)
    elif run.job == "vfx":
        from p9_cycles_surfaces import effects
        effects(run)
    elif run.job == "pose-film":
        from p9_cycles_motion import real_pose_film
        real_pose_film(run)
    elif run.job == "bone-ribbon":
        from p9_cycles_scene import camera, colour, init, lights, mesh, save
        from zenith_bone_ribbon import render
        render(run.argv[3:], {
            "init": init, "colour": colour, "mesh": mesh,
            "lights": lights, "camera": camera, "save": partial(save, run),
        })


if __name__ == "__main__":
    # Blender --python may not add the entry's own directory to the module path.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main(sys.argv[sys.argv.index("--") + 1:])
