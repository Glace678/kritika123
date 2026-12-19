"""【模块职责】独立在真实 GLSL ES 与 Vulkan 设备比较近平谱结构张量测试。
【上游入口与下游输出】先编译项目自有像素代码；读取实际浮点贴图与接触缓冲，保存原始值。
【线程模型与不变量】单前台软件设备、相同生产算子、真实双边控制，进程与测量不互借。
【安全修改指南】不含商业图。HLSL 编译是 SPIR-V，不是 Windows/DXIL，MSL 翻译不是 Metal 驱动。
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np


def tool(argv, log):
    p = subprocess.run(argv, capture_output=True, check=False, timeout=60)
    with log.open("xb") as output:
        output.write(p.stdout)
        output.write(p.stderr)
    if p.returncode != 0:
        raise RuntimeError("first-party compiler or validator failed: " + argv[0])


def compile_hlsl(folder, binaries, base):
    glslang, validator = binaries / "glslangValidator", binaries / "spirv-val"
    translate = binaries / "spirv-cross"
    bytecode, metal = folder / "rig.spv", folder / "rig.metal"
    tool([str(glslang), "-D", "-S", "comp", "-e", "OpticsMain", "-V100",
          "-o", str(bytecode), str(base / "rig_pixels.hlsl")], folder / "hlsl.log")
    tool([str(validator), "--target-env", "vulkan1.0", str(bytecode)], folder / "spirv-validation.log")
    tool([str(translate), str(bytecode), "--msl", "--msl-version", "20000", "--output", str(metal)],
         folder / "metal-translation.log")
    return bytecode, metal


def narrow(case, seed):
    rng = np.random.default_rng(seed ^ 0x5a5a1e)
    count = len(case)
    axis = rng.uniform(-np.pi, np.pi, count)
    a = rng.uniform(.31, .94, count)
    gap = np.exp(rng.uniform(np.log(1.2e-7), np.log(.00003), count))
    b = np.cos(2. * axis) * gap * .5
    c = np.sin(2. * axis) * gap * .5
    out = case.copy()
    out[:, 3, 0] = a + b
    out[:, 3, 1] = c
    out[:, 3, 2] = a - b
    return out


def draw_es(context, vertex, fragment, samples):
    names = ("centerInput", "historyInput", "extentInput", "tensorInput")
    textures = samples.reshape(64, 64, 4, 4).transpose(2, 0, 1, 3)
    data = dict(zip(names, textures, strict=True))
    with context() as live:
        observed, times = live.draw(vertex, fragment, data, 64, 64, 2, 8)
        return observed.reshape(-1, 2, 4), times, live.renderer


def output(path, array):
    payload = array.astype("<f4").tobytes()
    with path.open("xb") as stream:
        stream.write(payload)
    return sha256(payload).hexdigest()


def check(response, cases, refs):
    Ray, Tensor, angle = refs
    ref_ray = Ray(cases)
    ref_tensor, iso = Tensor(cases)
    observed = response[:, 1]
    if not np.isfinite(response).all():
        return dict(finite=False)
    chroma = np.linalg.norm(ref_ray[:, 1:3], axis=1) >= 1.e-4
    distortions = angle(ref_ray[chroma, 1:3], response[chroma, 0, 1:3])
    tangent = angle(ref_tensor[~iso, :2], observed[~iso, :2], unsigned=True)
    return dict(finite=True, pixels=len(cases), tangent_max_deg=float(tangent.max()),
                tangent_outside_005_deg=int(np.count_nonzero(tangent >= .05)),
                chroma_max_deg=float(distortions.max()),
                clip_abs_error=float(np.max(np.abs(ref_ray - response[:, 0]))),
                eigenvalue_abs_error=float(np.max(np.abs(ref_tensor[:, 2:] - observed[:, 2:]))),
                resolved_tangents=int(np.count_nonzero(~iso)))


def execute(args):
    sys.path.insert(0, str(args.source.resolve(strict=True)))
    from zenith.optics.contracts import BASE, VERTEX_ES, degrees, fixture, fragment_es
    from zenith.optics.contracts import independent_axis, independent_ray
    from zenith.optics.egl32 import Context
    from zenith.optics.vulkan32 import run

    args.output.mkdir()
    shader, metal = compile_hlsl(args.output, args.tools, BASE)
    fragment = fragment_es()
    fragment_input = args.output / "production.frag"
    fragment_input.write_text(fragment, encoding="utf-8")
    vertex_input = args.output / "production.vert"
    vertex_input.write_text(VERTEX_ES, encoding="utf-8")
    tool([str(args.tools / "glslangValidator"), "-l", str(vertex_input), str(fragment_input)],
         args.output / "linked-es3.log")
    both = (("normal", fixture(args.seed)), ("near", narrow(fixture(args.seed), args.seed)))
    results = {}
    for name, samples in both:
        oracle = (independent_ray, independent_axis, degrees)
        results[name] = measured(args.output, name, shader, samples, Context,
                                 VERTEX_ES, fragment, run, oracle)
    core_file = BASE / "optics_math.hlsl"
    core_sha = sha256(core_file.read_bytes()).hexdigest()
    spirv_hash = sha256(shader.read_bytes()).hexdigest()
    metal_hash = sha256(metal.read_bytes()).hexdigest()
    return dict(pid=os.getpid(), seed=args.seed, results=results, source_hlsl=core_sha,
                spv=spirv_hash, msl_translation=metal_hash,
                msl_runtime=False, directx_runtime=False)


def measured(path, name, shader, samples, context, vertex, fragment, vulkan, refs):
    software, t1, driver1 = draw_es(context, vertex, fragment, samples)
    raw, t2, driver2 = vulkan(shader.read_bytes(), samples.tobytes(), len(samples), 8)
    native = np.frombuffer(raw, dtype="<f4").reshape((-1, 2, 4))
    inputs = output(path / (name + "-input.bin"), samples)
    rgba = output(path / (name + "-gles.bin"), software)
    from_spv = output(path / (name + "-vulkan.bin"), native)
    return dict(gles=check(software, samples, refs), vulkan=check(native, samples, refs),
                es_driver=driver1, vk_driver=driver2, gles_timing_ns=t1, vulkan_timing_ns=t2,
                input_sha256=inputs, gles_sha256=rgba, vulkan_sha256=from_spv,
                max_backend_error=float(np.max(np.abs(software - native))))


def gate(data):
    for family in ("normal", "near"):
        sample = data["results"][family]
        if sample["max_backend_error"] >= 2.e-6:
            raise ValueError("two software backends differ beyond the measured absolute bound")
        for runtime in ("gles", "vulkan"):
            row = sample[runtime]
            finite = row["finite"]
            angle = max(row.get("tangent_max_deg", 1.), row.get("chroma_max_deg", 1.))
            if not finite or angle >= .05 or row.get("clip_abs_error", 1.) >= 2.e-6:
                raise ValueError(f"{family}/{runtime} outside real precision bound")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "tools", "icd", "output"):
        cli.add_argument("--" + name, required=True, type=Path)
    cli.add_argument("--seed", required=True, type=int)
    args = cli.parse_args()
    os.environ["VK_DRIVER_FILES"] = str(args.icd.resolve(strict=True))
    os.environ["LIBGL_ALWAYS_SOFTWARE"] = "1"
    os.environ["MESA_SHADER_CACHE_DISABLE"] = "true"
    os.environ["LP_NUM_THREADS"] = "1"
    os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    report = execute(args)
    print(json.dumps(report, ensure_ascii=False, allow_nan=False), flush=True)
    gate(report)


if __name__ == "__main__":
    main()
