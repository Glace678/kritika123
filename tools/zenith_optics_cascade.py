"""【模块职责】用软件 GLES 运行可重复的双级联诊断并生成原始可见度。
【上游入口与下游输出】独立命令行快照，仅写用户选定的新 NPZ。
【线程模型与不变量】单上下文两遍渲染；不访问地图、玩家状态、游戏进程或商用资产。
【安全修改指南】必须保留不吸附的对照；不把参考图当作 Windows 游戏内阴影。
"""
import argparse
import json
import os
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zenith.optics.cascade_pixels import path, render
from zenith.optics.egl32 import Context


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    destination = cli.parse_args().output
    if destination.suffix != ".npz":
        cli.error("choose a new .npz file")
    os.environ["LIBGL_ALWAYS_SOFTWARE"] = "1"
    motion = path()
    with Context() as gl:
        results, depth = render(gl, motion)
        renderer = gl.renderer
    with destination.open("xb") as stream:
        np.savez(stream, motion=motion, frames=results, depth=depth)
    print(json.dumps({"renderer": renderer, "frames": len(results), "scope": "software reference only"}))


if __name__ == "__main__":
    main()
