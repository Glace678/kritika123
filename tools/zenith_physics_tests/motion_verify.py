# 【模块职责】校验时间曲线、240/480 Hz 原生路径、默认旧显示行为及两份用户骨架的真实控制时刻。
# 【上游入口与下游输出】接收独立输出目录，可选核定的旧版特效脚本与原件 ZIP；只输出数值和自建样例。
# 【线程模型与不变量】不少于三个冷启动进程，保留原始耗时。原版身体标记、合成 S 曲线和显示采样各自列证。
# 【安全修改指南（供人类与轻量 AI 阅读）】法向转弯角与绕切向扭角语义不同，禁止只报告较小值。
import argparse
import ctypes as ct
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time

import numpy as np

from verify import ENGINE, FLAGS, ROOT, STRICT, TESTS, distribution, invoke, provenance, sha, windows, write

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from motion_rig import motion_stats
from zenith_physics import bind, vector
from zenith_physics_motion import Sample


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def bench(library):
    native = bind(library).library
    native.kpu_ribbon.restype = ct.c_int
    points = (ct.c_double * 51)()
    up = vector([0, .1, 1], 3)
    samples = (Sample * 121)()
    digest = hashlib.sha256()
    costs = []
    width = ct.c_double(.025)
    for seed in range(1, 1001):
        for index in range(17):
            points[3 * index] = index * .35
            points[3 * index + 1] = .5 * math.sin(index * math.pi / 8 + seed * .01)
            points[3 * index + 2] = .13 * math.sin(index * math.pi / 16)
        before = time.perf_counter_ns()
        ok = native.kpu_ribbon(points, 17, up, 240, 120, width, samples, 121)
        costs.append(time.perf_counter_ns() - before)
        require(ok, "trace failed")
        digest.update(bytes(samples))
    ordered = sorted(costs)
    quantiles = {str(rank): ordered[(len(costs) * rank - 1) // 100] for rank in (50, 95, 99, 100)}
    print(json.dumps(dict(pid=os.getpid(), samples_ns=costs, percentiles_ns=quantiles, sha256=digest.hexdigest())))


def build(output):
    library = output / "libkritika_physics_next.so"
    invoke(output, ["make", "-j1", "-C", ENGINE, f"OUT={output}", library], "library-build")
    binary = output / "motion_check"
    args = ["g++", *FLAGS, *STRICT, "-I", ENGINE, TESTS / "motion_check.cpp"]
    link = ["-L", output, "-lkritika_physics_next", "-Wl,-rpath,$ORIGIN", "-o", binary]
    invoke(output, [*args, *link], "motion-build")
    tests = json.loads(invoke(output, [binary], "motion"))
    write(output / "motion.json", tests)
    return library


def display_run(output, script, name, options):
    target = output / name
    args = [sys.executable, "-B", script, target, "--seconds", "1", "--seed", "613", *options]
    report = json.loads(invoke(output, args, name))
    with np.load(target / "display.npz", allow_pickle=False) as archive:
        arrays = {key: hashlib.sha256(archive[key].tobytes()).hexdigest() for key in archive.files}
        require(archive["faces"].shape == (report["ribbonQuads"], 4), "unexpected displayed face count")
        require(archive["ribbon"].shape == (report["ribbonQuads"] + 1, 2, 3), "unexpected ribbon layout")
        require(np.isfinite(archive["ribbon"]).all(), "nonfinite displayed ribbon")
    return dict(arrays=arrays, report=report)


def raster_release(output):
    from unittest.mock import patch
    sys.path.insert(0, str(ROOT / "vfx_engine_next"))
    import curl_trails

    captured = []
    original = Path.open

    def observe(path, *args, **kwargs):
        stream = original(path, *args, **kwargs)
        if path.name == "positions.xyz32" and args == ("wb",):
            captured.append(stream)
        return stream

    with patch.object(Path, "open", observe), patch.object(
        curl_trails.Particles, "advance", side_effect=ArithmeticError("owned simulation stopped")
    ):
        try:
            curl_trails.run(output, 1, 613, motion=False, raster=True)
        except ArithmeticError as cause:
            require(str(cause) == "owned simulation stopped", "unexpected simulation error")
            require(len(captured) == 1 and captured[0].closed,
                    "failed raster simulation still owns its output handle")
        else:
            raise AssertionError("the simulated particle failure did not interrupt the real writer")
    print("RASTER_CLOSED original error retained; native output handle released")


def display(output, library, baseline):
    script = ROOT / "vfx_engine_next/curl_trails.py"
    default = display_run(output, script, "default", [])
    require(default["report"]["ribbonQuads"] == 144, "legacy default changed")
    data = {"default": default}
    if baseline:
        current = display_run(output, baseline, "baseline", [])
        require(current == default, "default differs from provided baseline")
        data["baseline_sha256"] = sha(baseline)
    for hz in (240, 480):
        options = ["--physics-library", library, "--trail-hz", hz]
        result = display_run(output, script, f"native-{hz}", options)
        require(result["report"]["ribbonQuads"] == hz, "display did not consume native path")
        require(result["report"]["snapshots"] == default["report"]["snapshots"], "particle drift")
        data[str(hz)] = result
    write(output / "display.json", data)


def verify(output, pack, baseline):
    signatures = provenance()
    write(output / "inputs.json", signatures)
    library = build(output)
    series = []
    for index in range(3):
        args = [sys.executable, "-B", Path(__file__).resolve(), "--bench", library]
        series.append(json.loads(invoke(output, args, f"motion-cold-{index}")))
    write(output / "timings.json", {"trail": series})
    result = dict(
        timings=distribution(series), library_sha256=sha(library), pe32=windows(output),
        user_client_measured=False, default_compared=bool(baseline),
    )
    if pack:
        marker_data = motion_stats(bind(library).library, pack)
        write(output / "markers.json", dict(source_sha256=sha(pack), clips=marker_data))
        rows = []
        for clip in marker_data:
            rows.extend(clip["marker_tracks"])
        result["markers"] = dict(
            count=len(rows), max_world_deg=max(row["maximum_world_angle_deg"] for row in rows),
            max_axial_deg=max(row["maximum_axial_twist_deg"] for row in rows),
            max_key_error=max(row["keyframe_error"] for row in rows), scope="two_wrists_and_head",
        )
    raster_release(output / "interrupted-raster")
    display(output, library, baseline)
    files = ["display", "motion", "timings"] + (["markers"] if pack else [])
    result["evidence"] = {key: sha(output / (key + ".json")) for key in files}
    result["unchanged"] = signatures == provenance()
    result["exit"] = int(not result["unchanged"])
    write(output / "receipt.json", result)
    print(json.dumps(result))
    return result["exit"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    parser.add_argument("--bench", type=Path)
    parser.add_argument("--raster-closure", type=Path)
    parser.add_argument("--rig-pack", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    if args.raster_closure:
        raster_release(args.raster_closure)
        return 0
    if args.bench:
        bench(args.bench)
        return 0
    require(args.output and not args.output.resolve().is_relative_to(ROOT), "provide external output")
    root = args.output.resolve()
    root.mkdir(parents=True)
    (root / "tmp").mkdir()
    os.environ.update(TMPDIR=str(root / "tmp"), PYTHONDONTWRITEBYTECODE="1")
    return verify(root, args.rig_pack, args.baseline)


if __name__ == "__main__":
    raise SystemExit(main())
