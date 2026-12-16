# 【模块职责】冷编独立粒子库，差分原有显示文件，复核真实地图、二次火星、屏幕几何与冷进程计时。
# 【上游入口与下游输出】接收授权地形目录、独立图清单和此前默认演示输出，生成可复算的日志、数组与来源。
# 【线程模型与不变量】不修改原地形。全段复核与计时进程分开，但必须重放完全相同的帧摘要和事件计数。
# 【安全修改指南（供人类与轻量 AI 阅读）】不可把本机 CPU 结果标记成 GPU、已接入游戏或四元素全量特效验收。
import argparse
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

import numpy as np

from verify import FLAGS, ROOT, STRICT, invoke, sha, write

TEST = Path(__file__).resolve()
VFX = ROOT / "vfx_engine_next"
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(VFX))
import curl_trails as legacy
from ground_sparks import Field, GroundParticles, api
from measure import timing
import spark_oracle as oracle
from zenith_physics_capture import require


def sources(args):
    names = ("spark_abi.h", "spark_curl.hpp", "spark_wide.hpp", "terrain_sparks.cpp", "terrain_sparks.def")
    host = ("p9_map_water_unlocker.py", "p9_sb4.py", "p9_bundle.py", "p6_assets.py")
    code = [TEST, TEST.with_name("spark_oracle.py"), TEST.with_name("spark_layout.cpp")]
    code += [VFX / name for name in names + ("ground_sparks.py", "curl_trails.py")]
    code += [ROOT / "tools" / name for name in host]
    code += [ROOT / "zenith/physics/vectors.hpp", TEST.with_name("camera_ground.py")]
    code += [args.map, args.inventory, args.selection]
    return {path.name: sha(path) for path in code}


def build(output):
    lib = output / "libterrain_sparks.so"
    dll = output / "terrain_sparks.dll"
    source = VFX / "terrain_sparks.cpp"
    command = [*FLAGS, *STRICT, "-shared", source]
    invoke(output, ["g++", *command, "-fPIC", "-fvisibility-inlines-hidden", "-o", lib], "compile")
    options = ["-mno-rtd", "-msse2", "-mfpmath=sse", "-static", "-Wl,--no-insert-timestamp"]
    cross = ["i686-w64-mingw32-g++", *command, *options, VFX / "terrain_sparks.def", "-o", dll]
    invoke(output, cross, "cross")
    symbols = invoke(output, ["nm", "-D", "--defined-only", lib], "symbols")
    names = {row.split()[-1] for row in symbols.splitlines() if row.strip()}
    require(names == {"zen_spark_step", "zen_spark_flow"}, "ELF symbols")
    report = invoke(output, ["i686-w64-mingw32-objdump", "-p", dll], "pe32")
    exports = re.findall(r"\s(zen_spark_[a-z]+)\s*$", report, flags=re.MULTILINE)
    require("pei-i386" in report and sorted(exports) == sorted(names), "PE symbols")
    return lib, dict(native=sha(lib), pe32=sha(dll), exports=exports, windows_run=False)


def layout(output, library):
    src = TEST.with_name("spark_layout.cpp")
    exe = output / "layout"
    obj = output / "layout32.o"
    flags = ["-x", "c", "-std=c11", "-Wall", "-Wextra", "-Werror", *STRICT, "-I", VFX]
    invoke(output, ["gcc", *flags, src, "-x", "none", library, "-o", exe], "c11")
    layout = json.loads(invoke(output, [exe], "layout"))
    require(layout["size"] == ct.sizeof(Field) and layout["depth"] == Field.depth.offset, "wrong layout")
    cross = ["i686-w64-mingw32-gcc", *flags, "-mno-rtd", "-c", src, "-o", obj]
    invoke(output, cross, "cross-c11")
    imports = invoke(output, ["i686-w64-mingw32-nm", "-u", obj], "cross-cdecl").split()
    require("_zen_spark_flow" in imports and "_zen_spark_step" in imports, "PE calling convention")
    return dict(abi=layout, pe32_object=sha(obj))


def reference(output, baseline):
    script = VFX / "curl_trails.py"
    target = output / "plain"
    command = [sys.executable, "-B", script, target, "--seconds", "1", "--seed", "613", "--motion", "--raster"]
    invoke(output, command, "original-options")
    result = {}
    for name in ("positions.xyz32", "motion.npy", "vfx.json", "display.npz"):
        result[name] = sha(target / name)
        require(result[name] == sha(baseline / name), "default output changed: " + name)
    return result


def perform(output, args, library):
    target = output / "terrain"
    script = VFX / "curl_trails.py"
    command = [
        sys.executable, "-B", script, target, "--seconds", "1", "--seed", "613",
        "--ground-map", args.map, "--spark-library", library, "--spark-origin", "90", "75",
    ]
    data = json.loads(invoke(output, command, "terrain-cli"))
    require(data["terrain"]["map_sha256"] == sha(args.map), "foreign map")
    require(data["steps"] == 288 and data["particles"] == 10666, "simulation coverage")
    require(data["terrain"]["contacts"]["born"] > 0 and data["divergenceMax"] < 1.e-6, "no sparks")
    with np.load(target / "display.npz", allow_pickle=False) as arrays:
        data["screen"] = oracle.screen(arrays)
    data["frame_sha256"] = sha(target / "display.npz")
    return data


def simulation(library, source, traced):
    emitter = GroundParticles(source, library, (90., 75.), 614)
    sim = legacy.Particles(613, ground=emitter)
    trace = oracle.audit(emitter.terrain) if traced else {}
    runtime = []
    snapshots = {}
    digest = hashlib.sha256()
    state = hashlib.sha256()
    views = []
    for tick in range(288):
        first = time.perf_counter_ns()
        sim.advance(tick)
        runtime.append(time.perf_counter_ns() - first)
        digest.update(np.ascontiguousarray(emitter.frame["spark_pixels"]))
        for array in (sim.pos, sim.vel, sim.age, sim.kind, emitter.secondary, emitter.secondary_age):
            state.update(np.ascontiguousarray(array))
        if traced:
            views.append(oracle.screen(emitter.frame, expect_micro=False))
        if tick % 144 == 143:
            snapshots[str(tick + 1)] = hashlib.sha256(sim.pos.astype("<f8").tobytes()).hexdigest()
    screen = oracle.screen(emitter.frame)
    if traced:
        trace["views"] = len(views)
        trace["quads"] = sum(v["total"] for v in views)
        trace["stretched"] = sum(v["stretched"] for v in views)
        trace["peak_projection"] = max(v["length"] for v in views)
        trace["peak_velocity"] = max(v["velocity"] for v in views)
    return dict(
        snapshots=snapshots, terrain=emitter.report(), trace=trace, screen=screen,
        frame=timing(runtime) if not traced else None, display_hash=digest.hexdigest(),
        every_state=state.hexdigest(),
    )


def support(output, library, key, scalar):
    binary = output / (key + "-cpu")
    flags = ["-DZSP_SCALAR", "-fno-tree-vectorize"] if scalar else []
    command = [
        "g++", *FLAGS, *STRICT, *flags, "-I", VFX, TEST.with_name("spark_layout.cpp"),
        library, "-o", binary,
    ]
    invoke(output, command, key + "-policy")
    live = json.loads(invoke(output, [binary], key + "-lanes"))
    require(live["size"] == ct.sizeof(Field) and live["width"] in (1, 8), "ABI or CPU dispatch")
    text = invoke(output, ["objdump", "-d", "-C", "--no-show-raw-insn", library], key + "-isa")
    inside = outside = 0
    function = ""
    for line in text.splitlines():
        if line.endswith(">:"):
            function = line
        elif "%zmm" in line or re.search(r"%k[0-7]\b", line):
            if "zenith::sparks::wide::" in function:
                inside += 1
            else:
                outside += 1
    require(not outside and (live["width"] == 1 or inside > 0), "wide instruction escaped guard")
    require(not scalar or (live["width"] == 1 and not inside), "scalar target emitted AVX512")
    return dict(width=live["width"], emitted=inside, outside=outside, raw=sha(output / (key + "-isa.stdout")))


def backends(output, args, library):
    scalar = output / "scalar.so"
    command = [
        "g++", *FLAGS, *STRICT, "-shared", "-fPIC", "-fvisibility-inlines-hidden",
        "-DZSP_SCALAR", "-fno-tree-vectorize", VFX / "terrain_sparks.cpp", "-o", scalar,
    ]
    invoke(output, command, "scalar-compile")
    table = {"current": library}
    source = None
    if args.reference:
        ref = args.reference / "receipt.json"
        reference = json.loads(ref.read_bytes())
        prior = args.reference / "libterrain_sparks.so"
        require(reference["exit"] == 0 and reference["unchanged"], "unverified reference")
        require(sha(prior) == reference["compiled"]["native"], "prior backend changed")
        require(sha(args.map) == reference["cli"]["terrain"]["map_sha256"], "wrong comparison map")
        require("spark_wide.hpp" not in reference["inputs"], "expected pre-SIMD reference")
        table["prior"] = prior
        source = sha(ref)
    table["scalar"] = scalar
    tested = {key: support(output, lib, key, key != "current") for key, lib in table.items()}
    pe = output / "terrain_sparks.dll"
    text = invoke(output, ["i686-w64-mingw32-objdump", "-d", "--no-show-raw-insn", pe], "pe32-isa")
    require("%zmm" not in text and not re.search(r"%k[0-7]\b", text), "PE32 has AVX512 instruction")
    # 旧版没有宽路径；其能力探针用禁宽模式编译，并另外核实旧库确实不含高阶指令。
    kernels = [api(lib) for lib in table.values()]
    proof = oracle.compare_fields(kernels)
    proof["edges"] = oracle.edge_cases(kernels)
    digests = {key: sha(lib) for key, lib in table.items()}
    return table, dict(isa=tested, control=proof, hashes=digests, reference=source)


def comparison(args, base):
    if not args.reference:
        return
    original = json.loads((args.reference / "receipt.json").read_bytes())
    for key in ("default", "maps", "fields", "slopes", "ridge", "valley", "cli"):
        require(original[key] == base[key], "reference mismatch " + key)
    for key in ("display_hash", "trace"):
        require(original["timed"][key] == base["timed"][key], "dynamic reference mismatch " + key)


def timed(rows):
    frames = [sample["frame"] for sample in rows]
    for item in frames:
        samples = item["samples_ns"]
        require(len(samples) == 288 and min(samples) > 0, "incomplete frames")
        require(timing(samples)["percentiles_ns"] == item["percentiles_ns"], "wrong quantile")
    percentiles = {p: sorted(item["percentiles_ns"][p] for item in frames) for p in ("50", "95", "99", "100")}
    return dict(percentiles_ns=percentiles, frames=frames)


def replay(output, args, table, measured):
    watched = simulation(table["current"], args.map, True)
    trace = watched["trace"]
    stats = measured["terrain"]["contacts"]
    require(trace["paths"] == stats["paths"] and trace["hits"] == stats["primary"] + stats["secondary"],
            "missing segment")
    require(trace["min_gap"] >= 0 and trace["law"] < 1.e-10, "ground or restitution error")
    require(trace["views"] == 288 and trace["quads"] == measured["terrain"]["quads"], "missing projection")
    for field in ("snapshots", "terrain", "screen"):
        require(watched[field] == measured[field], "application path mismatch")
    runs = {key: [] for key in table}
    order = tuple(table)
    raw = []
    for i in range(3):
        sequence = order[i % len(order):] + order[:i % len(order)]
        for name in sequence:
            label = f"round-{i + 1}-{name}"
            command = [sys.executable, "-B", TEST, "--worker", "--map", args.map, "--library", table[name]]
            sample = json.loads(invoke(output, command, label))
            for key in ("snapshots", "terrain", "screen", "display_hash", "every_state"):
                require(sample[key] == watched[key], "mismatched repeat: " + key)
            pid = sample["frame"]["pid"]
            raw.append(dict(pid=pid, label=label, sha256=sha(output / (label + ".stdout"))))
            runs[name].append(sample)
    require(len({row["pid"] for row in raw}) == 3 * len(table), "repeated worker")
    measured = {key: timed(rows) for key, rows in runs.items()}
    return dict(trace=trace, matrix=measured, raw=raw, display_hash=watched["display_hash"],
                every_state=watched["every_state"])


def verify(args):
    output = args.output
    require(not output.is_relative_to(ROOT), "fresh external output required")
    output.mkdir(parents=True)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    frozen = sources(args)
    library, build_info = build(output)
    result = dict(inputs=frozen, compiled=build_info, layout=layout(output, library), gpu=False, game=False)
    table, result["backends"] = backends(output, args, library)
    native = api(library)
    for check in (oracle.fields, oracle.slopes, oracle.ridge, oracle.valley):
        result[check.__name__] = check(native)
    maps = oracle.real(native, args.selection, args.inventory)
    write(output / "maps.json", maps)
    rows = maps["rows"]
    peaks = {k: max(r[k] for r in rows) for k in ("law", "time_error", "axis", "correction")}
    result["maps"] = dict(
        count=len(rows), paths=sum(r["paths"] for r in rows), min_gap=min(r["min_gap"] for r in rows),
        terrain=len({r["height"] for r in rows}), unique=len({r["identity"] for r in rows}),
        peaks=peaks, sha256=sha(output / "maps.json"),
    )
    require(result["maps"]["min_gap"] >= 0., "ground penetration")
    result["default"] = reference(output, args.baseline)
    result["cli"] = perform(output, args, library)
    result["timed"] = replay(output, args, table, result["cli"])
    comparison(args, result)
    require(result["backends"]["hashes"] == {k: sha(lib) for k, lib in table.items()}, "library changed")
    if args.reference:
        require(sha(args.reference / "receipt.json") == result["backends"]["reference"], "reference changed")
    result["unchanged"] = sources(args) == frozen and sha(library) == build_info["native"]
    result["exit"] = int(not result["unchanged"])
    write(output / "receipt.json", result)
    summary = {key: row["percentiles_ns"] for key, row in result["timed"]["matrix"].items()}
    print(json.dumps(dict(sha256=sha(output / "receipt.json"), result=summary)))
    return result["exit"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true")
    for name in ("map", "inventory", "selection", "library", "output", "baseline", "reference"):
        parser.add_argument("--" + name, type=lambda p: Path(p).resolve())
    args = parser.parse_args()
    if args.worker and args.map and args.library:
        print(json.dumps(simulation(args.library, args.map, False), allow_nan=False))
        return 0
    if not all((args.map, args.inventory, args.selection, args.output, args.baseline)):
        parser.error("map, inventory, selection, baseline and output are required")
    return verify(args)


if __name__ == "__main__":
    raise SystemExit(main())
