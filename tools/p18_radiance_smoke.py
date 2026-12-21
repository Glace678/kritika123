"""【模块职责】用实际软件 Vulkan 的五层场和一次漫反射证明能量传递，另与几何直射参考对照。
【上下游】已编译的自有片元、CPU ICD 与私有地图来源收据，输出原始浮点及证据。
【不变量】暴露近似误差和遮挡，不拿软件读回计时冒充独显帧预算或三维游戏 GI。
【修改指南】测试必须保留无遮/全封闭区及反照率颜色；不得给近似算法虚报零误差。
"""

import argparse
import json
from itertools import product
import math
from pathlib import Path
from types import SimpleNamespace
from time import monotonic
import numpy as np
from common import p18_radiance_render as engine
from common.p18_radiance_scene import authored


def brute(points, scene):
    # 参考只直接向原场发 512 个方向的密集细步，不使用级联、双线性或生产着色器。
    angles = (np.arange(512) + 0.5) * (2 * math.pi / 512)
    dirs = np.stack([np.cos(angles), np.sin(angles)], axis=-1)
    origins = np.asarray(points, dtype="f8")[:, None, :] + 0.5
    active = np.ones((len(points), len(angles)), bool)
    energy = np.zeros((len(points), len(angles), 3), "f8")
    for distance in np.arange(0.04, 74, 0.14):
        px = np.floor(origins + dirs[None, ...] * distance).astype(np.int32)
        x = np.clip(px[..., 0], 0, scene.shape[1] - 1)
        y = np.clip(px[..., 1], 0, scene.shape[0] - 1)
        cell = scene[y, x]
        first = active & (cell[..., 3] >= 0.999)
        energy[first] = cell[..., :3][first]
        active[first] = False
        if not active.any():
            break
    return energy.mean(axis=1)


def direct_comparison(field, e):
    coords = product((3, 10, 18, 25, 28), (3, 16, 21, 30, 37, 47, 55))
    points = [(x, y) for y, x in coords if e[y, x, 3] == 0]
    cpu = brute(points, e)
    sample = np.array([field[y, x, :3] for x, y in points])
    rms = float(np.sqrt(np.mean((cpu - sample) ** 2)))
    dark = float(np.sqrt(np.mean(cpu**2)))
    return {
        "independent_direct_sample_points": len(points),
        "independent_reference_directions": 512,
        "direct_reference_rms": rms,
        "all_black_reference_error": dark,
        "direct_estimate_improves_on_black": rms < dark,
        "max_reference_difference": float(np.max(abs(cpu - sample))),
    }


def check(args, result):
    e, rho = authored()
    direct = np.load(args.output / "direct.npy", allow_pickle=False)
    final = np.load(args.output / "linear.npy", allow_pickle=False)
    assert direct.shape == final.shape == (32, 64, 4) and np.isfinite(final).all()
    assert np.allclose(final[..., 3], 1)
    empty = e[..., 3] == 0
    left = empty.copy()
    left[:, 42:] = False
    sealed = empty.copy()
    sealed[:, :45] = False
    front = direct[left, :3]
    dark = direct[sealed, :3]
    gain = (final - direct)[left, :3]
    leak = float(dark.max())
    increase = float(gain[:, 1].max())
    assert float(front.max()) > 0.06 and increase > 0.002 and float(gain.min()) >= -2e-5
    assert leak < 0.005 and float(final[sealed, :3].max()) < 0.005
    for pass_key in ("primary_intervals", "bounce_intervals"):
        stats = result[pass_key]
        assert [a["level"] for a in stats] == [4, 3, 2, 1, 0]
        assert [a["rays_per_probe"] for a in stats] == [1024, 256, 64, 16, 4]
        assert all(
            a["intervals"] == 2048 and a["T_range"][0] >= 0 and a["T_range"][1] <= 1.00001 for a in stats
        )
    return {
        "sealed_direct_peak": leak,
        "sealed_bounce_peak": float(final[sealed, :3].max()),
        "direct_light_peak_in_air": float(front.max()),
        "max_green_bounce_gain_in_air": increase,
        "mean_bounce_gain_rgb_in_air": [float(v) for v in gain.mean(axis=0)],
        "most_green_excess_over_red": float((gain[:, 1] - gain[:, 0]).max()),
        **direct_comparison(direct, e),
    }


def main():
    ap = argparse.ArgumentParser()
    for k in ("runner", "vertex", "interval", "collapse", "icd", "output", "schedule", "evidence"):
        ap.add_argument("--" + k, type=Path, required=True)
    ap.add_argument("--schedule-sha256", required=True)
    args = ap.parse_args()
    start = monotonic()
    opts = SimpleNamespace(**vars(args), quality="ultra", bounces=1, scene=None)
    report = engine.render(opts)
    findings = check(args, report)
    assert report["gpu_passes"] == 12 and findings["most_green_excess_over_red"] > 0.001
    value = {**report, **findings, "smoke_seconds": round(monotonic() - start, 3)}
    with args.evidence.open("x", encoding="utf8") as out:
        out.write(json.dumps(value, indent=2) + "\n")
    print(json.dumps({**findings, "smoke_seconds": value["smoke_seconds"], "renderer": value["renderer"]}))


if __name__ == "__main__":
    main()
