# 【模块职责】跨越实际双精度相机、授权面部 165 帧、位掩码和真实软件深度缓冲的原始差分验收。
# 【上游入口与下游输出】输入当前及旧版冻结库、地图与面部身份、工具目录；输出三进程原始时延和公开前摘要。
# 【线程模型与不变量】独立串行进程，三次逐帧对照，不保存可视素材、分拆慢样本或把旧版错误计为新版通过。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅证明指定视口和角色面片，不声明完整头壳、游戏原机或 D3D9 时延。
import argparse
from collections import Counter
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import random
import sys
import time

from verify import ROOT, TESTS, invoke, provenance, sha, write

sys.path.insert(0, str(ROOT / "tools"))
from fabric_check import executable
from measure import timing
from zenith_physics import bind
from zenith_physics_camera import configure
from zenith_physics_capture import require
from zenith_physics_hud import Label, Pair, configure as hud
import camera_fade
import face_brake
import face_gl
import face_mask
import face_source


def build(output):
    camera_fade.compile_shader(output)
    source = ROOT / "native_runtime_bridge/camera_director/self_fade.hlsl"
    base = ["dxc", "-T", "ps_6_0", "-E", "SelfFadeMask", source]
    invoke(output, [*base, "-Fo", "mask.dxil"], "mask-dxil")
    invoke(output, [*base, "-spirv", "-Fo", "mask.spv"], "mask-spirv")
    command = ["spirv-cross", "mask.spv", "--es", "--version", "310", "--output", "mask.frag"]
    invoke(output, command, "mask-gles")
    invoke(output, ["glslangValidator", "-S", "frag", "mask.frag"], "mask-valid")


def materials(native, output):
    ranks = (ct.c_uint8 * 64)()
    require(native.kpu_camera_noise(ranks, 64) == 1, "missing rank map")
    legacy = (output / "fade.frag").read_text(encoding="utf-8")
    exact = (output / "mask.frag").read_text(encoding="utf-8")
    return legacy, exact, ranks


def previous(directory):
    receipt = json.loads((directory / "receipt.json").read_bytes())
    library = directory / "libkritika_physics_next.so"
    require(receipt["linux_library_sha256"] == sha(library), "old library moved")
    return bind(library)


def burst(seed):
    count = 2 + seed % 63
    labels = (Label * count)()
    rng = random.Random(seed)
    for i in range(count):
        serial = 0xFFFFFFFF - 64 * i
        anchor = Pair(rng.uniform(-20, 2000), rng.uniform(-10, 1100))
        if seed % 2:
            anchor = Pair(720., 480.)
        size = Pair(rng.uniform(18, 72), rng.uniform(14, 26))
        labels[i] = Label(anchor, anchor, size, rng.random(), 1., 1., serial, i % 5 + 8 * (i % 4))
    return labels


def hud_probe(native, reference):
    hud(native)
    hud(reference)
    check = hashlib.sha256()
    for seed in range(10000):
        trial = burst(seed)
        other = type(trial).from_buffer_copy(trial)
        count = len(trial)
        require(native.kpu_hud_relax(trial, count, 1920, 1080) == 1, "slot collision")
        require(reference.kpu_hud_relax(other, count, 1920, 1080) == 1, "reference collision")
        require(bytes(trial) == bytes(other), "layout changed at " + str(seed))
        check.update(bytes(trial))
        trial[-1].serial = trial[0].serial
        old = bytes(trial)
        require(native.kpu_hud_relax(trial, count, 1920, 1080) == -1, "duplicate accepted")
        require(old == bytes(trial), "failed label update committed")
    return dict(seeds=10000, duplicate_rejections=10000, distinct_bits=0, sha256=check.hexdigest())


def baseline(api, old, args):
    info, head, _, radii, _, ground = face_source.observed(args)
    values = []
    for gap in face_source.GAPS:
        before, plane = face_source.trajectory(old, ground, head, info["fps"], gap, False)
        revised, _ = face_source.trajectory(api, ground, head, info["fps"], gap)
        stock, _ = face_source.trajectory(api, ground, head, info["fps"], gap, False)
        for row in revised:
            del row["image"]["self_fade"]
        require(stock == revised, "opt-in changed pose")
        values.append(face_source.regularity(before, plane, radii, info["fps"]))
    return dict(hard=sum(v["hard"] for v in values), frames=len(values) * len(head), original=values)


def replay(api, display, bundle):
    info, head, points, radii, _, terrain = bundle
    records = []
    samples = []
    results = Counter()
    levels = set()
    trace = hashlib.sha256()
    for gap in face_source.GAPS:
        rows, wall = face_source.trajectory(api, terrain, head, info["fps"], gap)
        kine = face_source.regularity(rows, wall, radii, info["fps"])
        totals = Counter()
        for row, frame in zip(rows, points, strict=True):
            start = time.perf_counter_ns()
            metrics = face_gl.compare(display, row, frame, True)
            samples.append(time.perf_counter_ns() - start)
            totals.update(metrics)
            levels.add(row["image"]["fade_mask"].bit_count())
            trace.update(json.dumps(row, sort_keys=True, allow_nan=False).encode("utf-8"))
        results.update(totals)
        records.append(dict(gap=gap, motion=kine, layers=totals))
    return dict(
        times=timing(samples), counts=results, records=records, trajectory_sha256=trace.hexdigest(),
        levels=sorted(levels), person=info, frames=len(samples), total_pixels=len(samples) * 160 * 93,
    )


def worker(args):
    api = bind(args.cold / "libkritika_physics_next.so")
    configure(api.library)
    material = materials(api.library, args.output)
    bundle = face_source.observed(args)
    with camera_fade.Surface(face_gl.WIDTH, face_gl.HEIGHT, 24) as gl:
        scene = face_gl.Layers(gl, *material, bundle[2].shape[1], bundle[4])
        result = replay(api, scene, bundle)
        result.update(depth_bits=scene.depth_bits, renderer=gl.glGetString(0x1F01).decode("utf-8"))
    return result


def repeated(args):
    inputs = ("cold", "output", "selection", "capture", "identity", "parser", "reference")
    command = [sys.executable, "-B", TESTS / "face_check.py", "--worker"]
    for key in inputs:
        command.extend(("--" + key, getattr(args, key)))
    rows = []
    times = []
    for i in range(3):
        row = json.loads(invoke(args.output, command, f"raster-{i + 1}"))
        times.append(row.pop("times"))
        rows.append(row)
    require(rows[0] == rows[1] == rows[2], "frame drift between processes")
    require(len({t["pid"] for t in times}) == 3, "not cold runs")
    for entry in times:
        samples = entry["samples_ns"]
        require(len(samples) == rows[0]["frames"] and min(samples) > 0, "frame timing")
        require(timing(samples)["percentiles_ns"] == entry["percentiles_ns"], "quantile drift")
    ranks = ("50", "95", "99", "100")
    rows[0]["validation_ns"] = {k: [t["percentiles_ns"][k] for t in times] for k in ranks}
    return rows[0]


def gates(data):
    result = data["posed"]
    items = [record["motion"] for record in result["records"]]
    margins = [r["min_visible_margin"] for r in items if r["min_visible_margin"] is not None]
    pixels = result["counts"]
    return dict(
        stable=data["stable"], frame_count=result["frames"] == 1155, depth=result["depth_bits"] >= 24,
        registration=result["person"]["bind_error"] < 1.e-6,
        geometry=result["person"]["max_vertex_motion"] > .001,
        mask=data["bits"]["errors"] == 0 and pixels["mask"] == 0, order=pixels["order"] == 0,
        foreground=pixels["foreground"] == 0 and pixels["wrong_material"] > 0 and pixels["wrong_origin"] > 0,
        retained=pixels["visible"] > 0 and pixels["omitted"] > 0, levels=result["levels"] == list(range(65)),
        emergency=data["response"]["emergency"] == 10000 and data["response"]["overlaps"] == 10000,
        response=data["response"]["max_error"] < 1.e-10 and all(r["arm_error"] < 1.e-10 for r in items),
        historical=data["before"]["hard"] > 0, no_reset=all(not r["hard"] for r in items),
        clearance=min(margins) > 0 and min(r["min_wall"] for r in items) >= .28,
        layout=data["labels"]["distinct_bits"] == 0,
    )


def stamps(args):
    fields = (args.selection, args.identity, args.capture, args.parser / "kritika_parser.py")
    required = ("face_capture", "face_rig", "rig", "loose", "native", "oct")
    modules = [ROOT / "zenith/mesh" / (name + ".py") for name in required]
    modules.extend(ROOT / "model_viewer_upgrade" / (name + ".py")
                   for name in ("kritika_skin_addon", "kritika_skin_mesh"))
    references = (args.reference / "receipt.json", args.cold / "receipt.json", args.selection.parent /
                  "maps" / face_source.GROUND)
    return dict(
        inputs=[sha(path) for path in (*fields, *references)],
        modules={str(path.relative_to(ROOT)): sha(path) for path in modules},
    )


def run(args):
    source = provenance()
    inputs = stamps(args)
    library, original = executable(args.cold, source)
    output = args.output
    require(not output.is_relative_to(ROOT), "fresh external output required")
    output.mkdir(parents=True)
    api = bind(library)
    old = previous(args.reference)
    configure(api.library)
    data = dict(
        sources=source, inputs=inputs, native_parent_exit=original, library=sha(library),
        stock_game=False, hardware=False, complete_character=False, original_scene=False,
    )
    build(output)
    data["bits"] = face_mask.verify(api.library, *materials(api.library, output))
    data["response"] = face_brake.series(api.library)
    data["labels"] = hud_probe(api.library, old.library)
    data["before"] = baseline(api, old, args)
    data["posed"] = repeated(args)
    data["stable"] = source == provenance() and inputs == stamps(args) and data["library"] == sha(library)
    data["evidence"] = {p.name: sha(p) for p in sorted(output.iterdir()) if p.is_file()}
    data["gates"] = gates(data)
    data["exit"] = int(not all(data["gates"].values()))
    write(output / "receipt.json", data)
    print(json.dumps(dict(gates=data["gates"], sha256=sha(output / "receipt.json"))))
    return data["exit"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true")
    for key in ("cold", "reference", "output", "selection", "capture", "identity", "parser"):
        parser.add_argument("--" + key, type=lambda path: Path(path).resolve(), required=True)
    args = parser.parse_args()
    os.environ.update(LP_NUM_THREADS="1", PYTHONDONTWRITEBYTECODE="1")
    if args.worker:
        print(json.dumps(worker(args), allow_nan=False))
        return 0
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
