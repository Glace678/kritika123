# 【模块职责】冷编译自有相机和着色器，复验物件、地形、人体观测点、随机死角、焦点安全框及触控练习重演。
# 【上游入口与下游输出】指定原始资料清单、地图清单、已获准解析器和触控冷验目录；输出新目录与每项散列。
# 【线程模型与不变量】每台相机一名写者，同场景无突变。计时只含操作入口，不含独立去穿模判定。
# 【安全修改指南（供人类与轻量 AI 阅读）】保留所有拒绝帧。脚本对规定样本判定，不表示原生场景或设备可发布。
import argparse
from collections import Counter
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import sys

from verify import ENGINE, ROOT, TESTS, distribution, invoke, provenance, sha, windows, write

sys.path.insert(0, str(ROOT / "tools"))
import camera_curves
import camera_time
import camera_fade
import camera_ground
import camera_hud
from camera_oracle import controls, corners, dynamics, require, spin
from measure import timing
from zenith_physics_camera import configure


def measure(library):
    native = ct.CDLL(str(library))
    configure(native)
    trace = hashlib.sha256()
    samples = []
    total = Counter()
    for seed in range(1, 101):
        row, _ = spin(native, seed, 10, trace, samples)
        total.update(row)
    require(total["accepted"] == 1000, "camera measurement missing frames")
    motion = dict(**timing(samples), sha256=trace.hexdigest(), counts=total)
    hud = camera_hud.cold(native)
    curves = camera_curves.cold_curve(native)
    schedule = camera_curves.cold_schedule(native)
    return dict(motion=motion, labels=hud, curve=curves, create=schedule)


def timed(output, library):
    runs = []
    for number in range(1, 4):
        command = [sys.executable, "-B", TESTS / "camera_check.py", "--measure", library]
        row = json.loads(invoke(output, command, f"cold-{number}"))
        runs.append(row)
    write(output / "timings.json", runs)
    groups = ("motion", "labels", "curve", "create")
    stats = {key: distribution([record[key] for record in runs]) for key in groups}
    stats["labels_thread_cpu"] = distribution([record["labels"]["cpu"] for record in runs])
    stats["labels_over_budget"] = [sum(n >= 25000 for n in record["labels"]["samples_ns"]) for record in runs]
    return stats


def evidence(output, args):
    source = provenance()
    command = ["make", "-j1", "-C", ENGINE, f"OUT={output}", "ultra"]
    invoke(output, command, "ultra")
    library = output / "libkritika_physics_next.so"
    result = dict(library_sha256=sha(library), sources=source, bridge=windows(output))
    result["timings_ns"] = timed(output, library)
    native = ct.CDLL(str(library))
    configure(native)
    selection = args.selection.resolve()
    result["selection_sha256"] = sha(selection)
    result["controls"] = controls(native)
    result["kinematics"] = dynamics(native, output)
    result["fade"] = camera_fade.run(native, output)
    result["text"] = camera_hud.shader(native, output)
    result["labels"] = camera_hud.series(native, output)
    result["curves"] = camera_curves.series(native, output)
    result["retiming"] = camera_time.run(output)
    result["practice"] = camera_ground.practice(library, selection, args.touch.resolve(), output)
    result["meshes"] = camera_ground.scenery(native, selection, args.parser.resolve(), output)
    result["markers"] = camera_ground.motion(native, selection, output)
    result["terrain"] = camera_ground.terrain(native, selection, args.inventory.resolve(), output)
    result["corners"] = corners(native, output)
    result["sources_unchanged"] = source == provenance()
    result["selection_unchanged"] = result["selection_sha256"] == sha(selection)
    result["evidence"] = {p.name: sha(p) for p in sorted(output.glob("*.json"))}
    result["original_scene"] = False
    result["human_trials"] = False
    return result


def gates(data):
    counts = data["corners"]["observed"]
    fade = data["fade"]
    framing = data["kinematics"]["framing"]
    props = data["meshes"]
    frames = data["markers"]
    markers = frames["observations"]
    required = frames["selected_frames"] - markers["anchor_below"]
    practice = data["practice"]
    curves = data["curves"]
    return dict(
        source=data["sources_unchanged"] and data["selection_unchanged"], win32=data["bridge"]["ran"],
        collision=counts["breach"] == 0 and counts["accepted"] == data["corners"]["expected"],
        hard_clip=counts["clip"] == 0, fade=fade["mismatches"] == 0 and max(fade["low_band"]) < .03,
        focus=all(row["worst_group"] >= .96 and row["clipped"] == 0 for row in framing.values()),
        props=props["max_ray_error"] < 1.e-7 and props["max_lens_error"] < 1.e-7,
        shortest_duration=data["retiming"]["stats"]["disagreement"] == 0,
        curve=curves["above_bound"] == 0 and curves["max_certificate"] <= 180 and curves["max_error"] < 1.e-10,
        labels=data["labels"]["failures"] == 0 and data["labels"]["worst_second"] < .03,
        label_budget=not any(data["timings_ns"]["labels_over_budget"]), glyphs=data["text"]["above_two"] == 0,
        markers_above_ground=markers["accepted"] == required and markers["safe_frame"] == required,
        all_markers_valid=markers["accepted"] == frames["selected_frames"],
        practice=practice["safe"] == practice["java_match"] and not practice["divergence_after_correction"],
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--measure", type=Path)
    for key in ("output", "selection", "inventory", "parser", "touch"):
        parser.add_argument("--" + key, type=Path)
    args = parser.parse_args()
    if args.measure:
        print(json.dumps(measure(args.measure.resolve())))
        return 0
    if any(value is None for key, value in vars(args).items() if key != "measure"):
        parser.error("provide --output, --selection, --inventory, --parser and --touch")
    output = args.output.resolve()
    if output.is_relative_to(ROOT) or any(ch.isspace() for ch in str(output)):
        raise ValueError("fresh external output without whitespace required")
    (output / "tmp").mkdir(parents=True, exist_ok=False)
    require(len(list(output.iterdir())) == 1, "output not empty")
    os.environ.update(TMPDIR=str(output / "tmp"), PYTHONDONTWRITEBYTECODE="1")
    data = evidence(output, args)
    data["gates"] = gates(data)
    data["exit"] = int(not all(data["gates"].values()))
    json.dumps(data, allow_nan=False)
    write(output / "receipt.json", data)
    print(json.dumps(dict(gates=data["gates"], sha256=sha(output / "receipt.json")), indent=2))
    return data["exit"]


if __name__ == "__main__":
    raise SystemExit(main())
