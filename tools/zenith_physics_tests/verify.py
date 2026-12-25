# 【模块职责】在空的外置构建目录复编双路径物理库、原始回归、精确算子与跨平台 C 桥。
# 【上游入口与下游输出】接受新输出路径和可选的用户水域原件；保存三进程原样本、来源和失败原因。
# 【线程模型与不变量】依次构建和复核；明确区分内核数学、DLL 导出、操作系统与游戏实机状态。
# 【安全修改指南（供人类与轻量 AI 阅读）】python3 tools/zenith_physics_tests/verify.py --output 新目录；预算超限返回 1。
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys


TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parents[1]
ENGINE = ROOT / "engine_physics_next"
FLAGS = ["-std=c++20", "-O3", "-Wall", "-Wextra", "-Werror"]
STRICT = ["-ffp-contract=off", "-fno-fast-math", "-fno-associative-math"]


def write(path, data):
    with path.open("x", encoding="utf-8", newline="\n") as target:
        json.dump(data, target, allow_nan=False, ensure_ascii=False, indent=2)
        target.write("\n")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def provenance():
    sources = [*ENGINE.iterdir(), *(ROOT / "zenith" / "physics").rglob("*"), *TESTS.iterdir()]
    sources += list((ROOT / "tools").glob("zenith_physics*.py"))
    sources += list((ROOT / "native_runtime_bridge/camera_director").rglob("*"))
    sources += [ROOT / "tools" / name for name in ("p9_map_water_unlocker.py", "p9_sb4.py", "p9_bundle.py")]
    sources.append(ROOT / "vfx_engine_next/curl_trails.py")
    for name in ("p9_native_clip.py", "p9_skeleton_anim_studio.py", "p6_skeleton_anim_engine.py"):
        sources.append(ROOT / "tools" / name)
    return {str(path.relative_to(ROOT)): sha(path) for path in sorted(sources) if path.is_file()}


def memory_budget():
    info = Path("/proc/meminfo")
    if not info.exists():
        return None
    values = info.read_text(encoding="utf-8").splitlines()
    available = next(int(row.split()[1]) for row in values if row.startswith("MemAvailable:"))
    if available < 1024 * 1024:
        raise RuntimeError("less than 1 GiB available; refusing a compiler invocation")
    return available


def invoke(output, command, label):
    args = [str(item) for item in command]
    available = memory_budget()
    with (output / f"{label}.stdout").open("xb") as out, (output / f"{label}.stderr").open("xb") as err:
        result = subprocess.run(args, cwd=output, stdout=out, stderr=err, check=False)
    write(output / f"{label}.command.json", dict(command=args, available_kib=available, exit=result.returncode))
    if result.returncode:
        detail = (output / f"{label}.stderr").read_text(encoding="utf-8", errors="replace")
        raise RuntimeError(f"{label}: exit {result.returncode}: {detail[-2000:]}")
    return (output / f"{label}.stdout").read_text(encoding="utf-8")


def lifetime_controls(native):
    from types import SimpleNamespace
    from zenith_physics_hud import labels

    # A naturally expired label must not abort the remaining ticks or drop live glyphs.
    inputs = [
        dict(serial=1, value=12, anchor=[160, 100], size=[24, 20], lifetime=.1),
        dict(serial=2, value=45, anchor=[320, 200], size=[24, 20], lifetime=.05),
        dict(serial=3, value=78, anchor=[480, 300], size=[24, 20], lifetime=.15),
    ]
    result = labels(SimpleNamespace(library=native),
                    dict(viewport=[640, 480], labels=inputs, steps=5, fps=20))
    frames = result["frames"]
    expected = ((1, 2, 3), (1, 3), (3,), (), ())
    for frame, serials in zip(frames, expected, strict=True):
        actual = tuple(label["serial"] for label in frame["labels"])
        if actual != serials:
            raise AssertionError("incorrect expiry boundary or order")
    digits = [(s["serial"], s["glyph"]) for s in frames[1]["sprites"]]
    if digits != [(1, 1), (1, 2), (3, 7), (3, 8)]:
        raise AssertionError("surviving amount shifted")
    if frames[-2]["sprites"] or frames[-1]["sprites"]:
        raise AssertionError("expired label still emits glyphs")


def compile_native(output):
    command = ["make", "-C", ENGINE, "-j1", f"OUT={output}"]
    invoke(output, [*command, "all", "ultra"], "native")
    library = output / "libkritika_physics_next.so"
    for key in ("contact", "water"):
        target = output / (key + "_check")
        command = [
            "g++", *FLAGS, *STRICT, "-I", ENGINE, TESTS / (key + "_check.cpp"),
            "-L", output, "-lkritika_physics_next", "-Wl,-rpath,$ORIGIN", "-o", target,
        ]
        invoke(output, command, key + "-build")
        data = json.loads(invoke(output, [target], key))
        write(output / (key + ".json"), data)
    command = [sys.executable, "-B", TESTS / "rotation_check.py", library, output / "rotation.json"]
    invoke(output, command, "rotation")
    invoke(output, ["nm", "-D", "--defined-only", library], "native-exports")
    return library


def scalar_comparison(output):
    # 从另一翻译单元完全排除宽向量路径，保留相同 CFL、静水与掩码逻辑。
    library = output / "libwater_scalar.so"
    command = [
        "g++", *FLAGS, *STRICT, "-fPIC", "-shared", "-DZENITH_FORCE_SCALAR",
        "-fno-tree-vectorize", ENGINE / "zenith_bridge.cpp", "-o", library,
    ]
    invoke(output, command, "scalar-build")
    target = output / "scalar_check"
    command = [
        "g++", *FLAGS, *STRICT, "-I", ENGINE, TESTS / "water_check.cpp",
        "-L", output, "-lwater_scalar", "-Wl,-rpath,$ORIGIN", "-o", target,
    ]
    invoke(output, command, "scalar-check-build")
    data = json.loads(invoke(output, [target], "scalar-check"))
    if data != json.loads((output / "water.json").read_text(encoding="utf-8")):
        raise ValueError("reference scalar and dispatched trajectories disagree")
    write(output / "scalar.json", data)
    return library


def ffi_evidence(output, failure=None):
    # Java 在阈值检查之前已经打印 valid:true；它只说明步数与数值合法，绝不能替代进程退出码。
    files = {}
    for stage in ("ffi-compile", "ffi-run"):
        for suffix in ("command.json", "stdout", "stderr"):
            path = output / f"{stage}.{suffix}"
            if path.is_file():
                files[path.name] = sha(path)
    command = output / "ffi-run.command.json"
    compiler = output / "ffi-compile.command.json"
    result = dict(ran=command.is_file(), valid=False, exit=None, artifacts=files)
    if failure:
        result["reason"] = str(failure)
    try:
        if compiler.is_file():
            result["compile_exit"] = json.loads(compiler.read_bytes())["exit"]
        if result["ran"]:
            result["exit"] = json.loads(command.read_bytes())["exit"]
            data = json.loads((output / "ffi-run.stdout").read_bytes())
            result.update(metrics=data, ticks=data["steps"], fragments=data["fragments"])
            result["valid"] = (
                not failure and result.get("compile_exit") == 0 and result["exit"] == 0
                and data["valid"] is True and data["steps"] == 1000
            )
    except (KeyError, OSError, TypeError, ValueError) as error:
        result["reason"] = f"invalid FFM receipt: {error}"
    return result


def check_ffi(output, library):
    source = ENGINE / "NativePhysicsBridge.java"
    if not shutil.which("javac") or not shutil.which("java"):
        return {"ran": False, "valid": False, "exit": None, "reason": "JDK 21 not available"}
    compiler = ["javac", "-J-Xmx512m", "--enable-preview", "--release", "21", "-encoding", "UTF-8"]
    java = ["java", "-Xmx512m", "--enable-preview", "--enable-native-access=ALL-UNNAMED"]
    try:
        invoke(output, [*compiler, "-d", output, source], "ffi-compile")
        invoke(output, [*java, "-cp", output, "NativePhysicsBridge", library], "ffi-run")
    except (OSError, RuntimeError, UnicodeError) as error:
        return ffi_evidence(output, error)
    return ffi_evidence(output)


def windows(output):
    compiler = "i686-w64-mingw32-g++"
    if not shutil.which(compiler):
        return {"ran": False, "reason": "no i686 MinGW"}
    # invoke 的工作目录已经是 output。MinGW 用 -o 的完整拼写选择首选加载基址，
    # 此处固定相对文件名以消除暂存目录差异，不关闭系统重定位和动态基址。
    dll = output / "zenith_physics.dll"
    command = [
        compiler, *FLAGS, *STRICT, "-mno-rtd", "-msse2", "-mfpmath=sse", "-static", "-shared",
        "-Wl,--major-os-version,5,--minor-os-version,1,--no-insert-timestamp",
        "-Wl,--major-subsystem-version,5,--minor-subsystem-version,1",
        ENGINE / "zenith_bridge.cpp", ENGINE / "zenith_arena.cpp", ENGINE / "zenith_slice.cpp",
        ENGINE / "zenith_motion.cpp", ENGINE / "zenith_sweep.cpp", ENGINE / "zenith_camera.cpp",
        ENGINE / "zenith_fabric.cpp", ENGINE / "zenith_pose.cpp", ENGINE / "zenith_bridge.def", "-o", dll.name,
    ]
    invoke(output, command, "bridge-build")
    raw = invoke(output, ["i686-w64-mingw32-objdump", "-p", dll], "bridge-inspection")
    imports = re.findall(r"DLL Name:\s+([^\s]+)", raw)
    symbols = re.findall(r"\s<none>\s+[0-9A-Fa-f]+\s+([a-zA-Z_0-9]+)", raw)
    exports = re.findall(r"\s(kpu_[a-z_0-9]+)\s*$", raw, flags=re.MULTILINE)
    expected = set((ENGINE / "zenith_bridge.def").read_text(encoding="utf-8").split("EXPORTS\n")[1].split())
    if "pei-i386" not in raw or not expected == set(exports):
        raise RuntimeError("incorrect PE32 exports")
    for flag in ("DYNAMIC_BASE", "NX_COMPAT"):
        if not re.search(rf"^\s+{flag}\s*$", raw, re.MULTILINE):
            raise RuntimeError(f"missing PE property: {flag}")
    for entry in ("MajorOSystemVersion", "MajorSubsystemVersion", "MinorOSystemVersion", "MinorSubsystemVersion"):
        expected = 5 if entry.startswith("Major") else 1
        if not re.search(rf"^{entry}\s+{expected}$", raw, re.MULTILINE):
            raise RuntimeError("PE version mismatch")
    return dict(ran=True, i386=True, sha256=sha(dll), exports=exports, imports=imports, static_names=symbols)


def distribution(runs):
    if len({record["pid"] for record in runs}) != 3:
        raise ValueError("repeated process identity")
    if any(record["sha256"] != runs[0]["sha256"] for record in runs):
        raise ValueError("state divergence between cold launches")
    tables = []
    for row in runs:
        samples = sorted(row["samples_ns"])
        if len(samples) != 1000 or samples[0] <= 0:
            raise ValueError("incomplete timings")
        expected = {str(p): samples[(p * len(samples) - 1) // 100] for p in (50, 95, 99, 100)}
        if expected != row["percentiles_ns"]:
            raise ValueError("incorrect quantile")
        tables.append(expected)
    result = {}
    for key in tables[0]:
        values = [table[key] for table in tables]
        result[key] = [min(values), statistics.median(values), max(values)]
    return result


def benchmark(output, library):
    readings = {"water": [], "physics": []}
    for attempt in range(1, 4):
        command = [sys.executable, "-B", TESTS / "measure.py", library]
        record = json.loads(invoke(output, command, f"cold-{attempt}"))
        for name in readings:
            readings[name].append(record[name])
    reference = scalar_comparison(output)
    readings["scalar_water"] = []
    for attempt in range(1, 4):
        command = [sys.executable, "-B", TESTS / "measure.py", reference, "water-only"]
        row = json.loads(invoke(output, command, f"scalar-cold-{attempt}"))["water"]
        if row["lanes"] != 1 or row["sha256"] != readings["water"][0]["sha256"]:
            raise ArithmeticError("unexpected scalar backend or byte comparison failure")
        readings["scalar_water"].append(row)
    write(output / "timings.json", readings)
    summary = {key: distribution(runs) for key, runs in readings.items()}
    summary["dense_lanes"] = [row["lanes"] for row in readings["water"]]
    # 最坏时间跨三轮样本取最大值，不把均值当 P99。
    summary["all_water_samples_under_160us"] = summary["water"]["100"][2] < 160000
    summary["legacy_room_budget"] = all(
        row["percentiles_ns"]["99"] < 2500000 and statistics.mean(row["samples_ns"]) < 1200000
        for row in readings["physics"]
    )
    return summary


def readiness(output, catalog):
    snapshots = provenance()
    write(output / "inputs.json", snapshots)
    library = compile_native(output)
    result = {
        "linux_library_sha256": sha(library), "ffi": check_ffi(output, library),
        "bridge": windows(output), "stock_game_run": False,
    }
    if catalog:
        command = [
            sys.executable, "-B", TESTS / "catalog_check.py", library, catalog / "water_zones_nav.json",
            catalog / "water_zones_nav_23maps_18606.zip", output / "catalog",
        ]
        invoke(output, command, "catalog")
        result["zone_evidence"] = sha(output / "catalog" / "catalog-receipt.json")
    result["measurements"] = benchmark(output, library)
    result["sources_unchanged"] = snapshots == provenance()
    result["numerics"] = {name: sha(output / f"{name}.json") for name in ("contact", "water", "rotation")}
    from operator_receipts import read_numeric
    report = read_numeric(output, result["numerics"])
    write(output / "operator_contracts.json", report)
    result["operator_sha256"] = sha(output / "operator_contracts.json")
    result["numeric_bridge_limits"] = report["numeric_bridge_limits"]
    result["including_room_float"] = report["including_room_float"]
    result["translation_limits"] = report["translation_limits"]
    result["solid_room_limits"] = report["solid_room_limits"]
    result["cold_runs"] = sha(output / "timings.json")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--water-originals", type=Path)
    args = parser.parse_args()
    destination = args.output.resolve()
    if destination.is_relative_to(ROOT) or any(ch.isspace() for ch in str(destination)):
        raise ValueError("provide a fresh external build path without whitespace")
    destination.mkdir(parents=True)
    work = destination / "tmp"
    work.mkdir()
    os.environ.update(TMPDIR=str(work), PYTHONDONTWRITEBYTECODE="1")
    sources = args.water_originals.resolve() if args.water_originals else None
    result = readiness(destination, sources)
    measured = result["measurements"]
    ok = measured["all_water_samples_under_160us"] and measured["legacy_room_budget"]
    ok = ok and result["sources_unchanged"] and result["bridge"]["ran"]
    ok = ok and result["ffi"]["ran"] and result["ffi"]["valid"] and result["ffi"]["exit"] == 0
    ok = ok and result["numeric_bridge_limits"] and result["including_room_float"]
    ok = ok and result["solid_room_limits"] and result["translation_limits"]
    result["exit"] = int(not ok)
    write(destination / "receipt.json", result)
    print(json.dumps(result, indent=2))
    return result["exit"]


if __name__ == "__main__":
    raise SystemExit(main())
