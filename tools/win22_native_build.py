# 【职责】在 Windows 以本机 JDK/.NET 之外的 MinGW 构建自有原生模块和见证宿主。
# 【输入输出】客户端仓源码与全新输出目录 → PE、编译日志及 SHA-256。
# 【不变量】不改玩家安装，不替换旧产物，不把编译成功标为运行通过。
# 【运行】python tools/win22_native_build.py 新目录；工具必须已在 PATH。
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
PHYS = ROOT / "engine_physics_next"


def run(argv, cwd, output=None):
    p = subprocess.run(
        [str(x) for x in argv], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=240
    )
    if output:
        output.write_bytes(p.stdout)
    if p.returncode:
        raise RuntimeError(
            f"{Path(argv[0]).name} exited {p.returncode}: " + p.stdout.decode("utf-8", "replace")[-2000:]
        )
    return p.stdout.decode("utf-8", "replace")


def build(out):
    if os.name != "nt":
        raise ValueError("Native Windows is required")
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    gpp = shutil.which("g++")
    if not gpp:
        raise RuntimeError("missing native MinGW-w64 g++")
    flags = ["-std=c++20", "-O2", "-ffp-contract=off", "-fno-fast-math"]
    shared = ["-shared", "-static", "-Wl,--no-insert-timestamp"]
    results = {}

    def step(name, args, cwd=PHYS):
        start = perf_counter()
        try:
            run([gpp, *flags, *args], cwd, out / (name + ".log"))
            results[name] = {"ok": True, "seconds": round(perf_counter() - start, 3)}
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as e:
            results[name] = {"ok": False, "error": str(e)}

    native_targets(step, shared, out)
    return build_receipt(out, results, gpp)


def native_targets(step, shared, out):
    step("world-object", ["-c", "zenith_world_v2.cpp", "-o", out / "world.o"])
    step("production-world", [*shared, out / "world.o", "-o", out / "world.dll"])
    step(
        "measured-world",
        [*shared, out / "world.o", "windows_world_alloc_probe.cpp", "-o", out / "world-counted.dll"],
    )
    step(
        "geometry",
        [
            *shared,
            "-Wl,--export-all-symbols",
            "zenith_slice.cpp",
            "zenith_slice_v2.cpp",
            "-o",
            out / "geometry.dll",
        ],
    )
    step(
        "world-host",
        ["-static", "-municode", "windows_world_heap_witness.cpp", "-o", out / "world-proof.exe"],
    )
    step("ground", [*shared, "zenith_ground_v2.cpp", "zenith_gaze_v2.cpp", "-o", out / "ground.dll"])
    # 两个独立宿主使用同一份相机实现、相同编译标志；不要重复冷编整个相机模块。
    with tempfile.TemporaryDirectory(prefix="camera-build-", dir=out) as temporary:
        camera_object = Path(temporary) / "camera.o"
        step("camera-object", ["-c", "zenith_camera.cpp", "-o", camera_object])
        step("camera", ["-static", camera_object, "camera_gallery.cpp", "-o", out / "p18-camera-gallery.exe"])
        step("captions", ["-static", camera_object, "caption_layout_regression.cpp", "-o", out / "caption-test.exe"])
    step(
        "audio",
        [*shared, "-fno-exceptions", "-fno-rtti", "callback.cpp", "mixer.def", "-o", out / "audio.dll"],
        ROOT / "zenith/audio",
    )


def build_receipt(out, results, gpp):
    files = {
        p.name: sha256(p.read_bytes()).hexdigest()
        for p in out.iterdir()
        if p.suffix in (".exe", ".dll", ".o")
    }
    receipt = {"compiler": run([gpp, "--version"], PHYS).splitlines()[0], "steps": results, "sha256": files}
    if results["world-object"]["ok"]:
        receipt["world_allocation_imports"] = [
            l.strip()
            for l in run(["nm", "-C", "-u", out / "world.o"], PHYS).splitlines()
            if re.search(r"operator new|\b(calloc|malloc|realloc|aligned_alloc|HeapAlloc)\b", l)
        ]
    if results["audio"]["ok"]:
        hdr = run(["objdump", "-p", out / "audio.dll"], PHYS)
        receipt["audio_exports"] = sorted(set(re.findall(r"\bkz_[a-z0-9_]+(?=\s|$)", hdr)))
    (out / "native-build.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps(receipt, ensure_ascii=False))
    return int(not all(v["ok"] for v in results.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    raise SystemExit(build(parser.parse_args().output))
