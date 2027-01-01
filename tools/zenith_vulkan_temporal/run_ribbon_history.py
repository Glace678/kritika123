"""【模块职责】重编首方刀光和 HLSL，启动三组冷渲染，再独立复算。
【上游入口与下游输出】显式接收编译器、Vulkan SDK 和驱动清单，只创建新证物目录。
【线程模型与不变量】每组独占进程及历史，不读取游戏安装或任何玩家存档。
【安全修改指南】调用者选择工具位置，不能把软件片元通过描述为原版实机验证。
"""
import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
import sys

from audit_ribbon_history import review
from ribbon_history import validate_dimensions

TOOL = Path(__file__).resolve().parent
CLIENT = TOOL.parents[1]


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def invoke(args, root, env=None):
    finished = subprocess.run(args, cwd=root, check=True, capture_output=True,
                              text=True, env=env, timeout=90)
    return finished.stdout + finished.stderr


def controls(optics, target):
    formula = (optics / "temporal_math.hlsl").read_text(encoding="utf-8")
    old = "float4 box = centerRay(average, toYCoCg(prior), deviation * gamma);"
    if formula.count(old) != 1:
        raise ValueError("Cannot bind ray-only ablation")
    replacement = "float4 box = float4(toYCoCg(prior), 1.0);"
    (target / "temporal_math.hlsl").write_text(formula.replace(old, replacement), encoding="utf-8")
    shader = target / "unclipped.hlsl"
    shader.write_bytes((optics / "temporal_pixels.hlsl").read_bytes())
    return shader


def shader(opts, stage, entry, source, output, root, includes):
    flags = ["-spirv", "-fspv-target-env=vulkan1.0", "-I", includes]
    invoke([opts.dxc, *flags, "-T", stage, "-E", entry, source, "-Fo", output], root)
    if opts.spirv_validator:
        invoke([opts.spirv_validator, "--target-env", "vulkan1.0", output], root)


def build(opts, root):
    renderer = opts.source / "tools/zenith_vulkan_temporal"
    optics = opts.source / "zenith/optics"
    invoke([opts.cxx, "-std=c++17", "-O2", "-I", opts.sdk, renderer / "draw.cpp",
            "-Wl,-l:libvulkan.so.1", "-o", root / "draw"], root)
    motion = opts.source / "engine_physics_next/zenith_motion.cpp"
    compile_flags = ["-std=c++20", "-O2", "-fPIC", "-shared", "-ffp-contract=off",
                     "-fno-fast-math", "-fno-associative-math"]
    invoke([opts.cxx, *compile_flags, motion, "-o", root / "motion.so"], root)
    shader(opts, "vs_6_0", "Fullscreen", renderer / "fullscreen.hlsl", root / "quad.spv", root, optics)
    shader(opts, "ps_6_0", "TemporalMain", optics / "temporal_pixels.hlsl",
           root / "current.spv", root, optics)
    shader(opts, "ps_6_0", "TemporalMain", controls(optics, root), root / "unclipped.spv", root, optics)


def collect(opts, evidence, compiled):
    environment = dict(os.environ)
    environment.update(VK_DRIVER_FILES=str(opts.icd), LIBGL_ALWAYS_SOFTWARE="1",
                       LP_NUM_THREADS="1", MESA_SHADER_CACHE_DISABLE="true", PYTHONDONTWRITEBYTECODE="1")
    if opts.driver_library_dir:
        environment["LD_LIBRARY_PATH"] = str(opts.driver_library_dir)
    size_args = []
    if opts.width is not None or opts.height is not None:
        validate_dimensions(opts.width, opts.height)
        size_args = ["--width", str(opts.width), "--height", str(opts.height)]
    for case in range(3):
        command = [sys.executable, "-B", TOOL / "ribbon_history.py",
                   opts.source, compiled, evidence, str(case), *size_args]
        log = invoke(command, evidence, environment)
        (evidence / f"case-{case}.log").write_text(log, encoding="utf-8")
    return review(evidence, opts.source, compiled, TOOL)


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=CLIENT)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cxx", type=Path, required=True)
    parser.add_argument("--dxc", type=Path, required=True)
    parser.add_argument("--sdk", type=Path, required=True, help="Vulkan SDK include directory")
    parser.add_argument("--icd", type=Path, required=True, help="installed SwiftShader ICD JSON")
    parser.add_argument("--driver-library-dir", type=Path)
    parser.add_argument("--spirv-validator", type=Path)
    parser.add_argument("--width", type=int, default=None)
    parser.add_argument("--height", type=int, default=None)
    return parser.parse_args(argv)


def identify(opts):
    binaries = dict(cxx=opts.cxx, dxc=opts.dxc, icd=opts.icd, vulkan_core=opts.sdk / "vulkan/vulkan_core.h")
    if opts.spirv_validator:
        binaries["spirv_validator"] = opts.spirv_validator
    return {name: digest(file) for name, file in binaries.items()}


def main():
    opts = parse()
    if opts.width is not None or opts.height is not None:
        validate_dimensions(opts.width, opts.height)
    for key in ("source", "cxx", "dxc", "sdk", "icd", "driver_library_dir", "spirv_validator"):
        value = getattr(opts, key)
        if value is not None:
            setattr(opts, key, value.resolve(strict=True))
    root = opts.output.resolve()
    if root.is_relative_to(opts.source) or root.exists():
        raise SystemExit("Output must be new and outside the source tree")
    root.mkdir()
    compiled = root / "build"
    evidence = root / "receipts"
    compiled.mkdir()
    evidence.mkdir()
    build(opts, compiled)
    values = collect(opts, evidence, compiled)
    summary = {
        "worst_local_current": max(row["values"]["current"] for row in values),
        "worst_local_gles": max(row["values"]["gles"] for row in values),
        "min_exposed_psnr_current": min(row["exposed_psnr"]["current"] for row in values),
        "min_exposed_ssim_current": min(row["exposed_ssim"]["current"] for row in values),
        "max_roi_clamping_violation_current": max(
            row["roi_clamping_violation_rate"]["current"] for row in values
        ),
    }
    report = {"scope": "authored raster and actual Linux temporal shaders", "formal_acceptance": False,
              "tools": identify(opts), "audit_summary": summary, "runs": values}
    output = json.dumps(report, indent=2, sort_keys=True) + "\n"
    (root / "independent.json").write_text(output, encoding="utf-8")
    print(output, end="")


if __name__ == "__main__":
    main()
