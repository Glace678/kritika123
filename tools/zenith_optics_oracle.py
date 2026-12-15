"""【模块职责】从同一源真实编译多后端，冷验 GLES 与 Vulkan 全像素、记录未运行的后端级别。
【上游入口与下游输出】本地编译器与软件驱动；私有目录仅存自写着色器、原始时延和数值摘要。
【线程模型与不变量】单可用 CPU 前台执行，进程独立，超过预算或缺工具不作成功。
【安全修改指南（供人类与轻量 AI 阅读）】不得将 MSL 语法翻译算成 Metal 编译、或 DXIL 当 D3D9。
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from zenith.optics.contracts import BASE, VERTEX_ES, fixture, fragment_es, public_checks
from zenith.optics.egl32 import Context
from zenith.optics.vulkan32 import run

READBACK_BUDGET = 1288490188


def invoke(*args):
    outcome = subprocess.run(args, check=True, capture_output=True, text=True, timeout=30)
    return {"exit": outcome.returncode, "output": outcome.stdout[:600], "stderr": outcome.stderr[:600]}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def translated(output):
    hlsl, spv, dxil = BASE / "rig_pixels.hlsl", output / "core.spv", output / "core.dxil"
    metal, frag, vert = output / "core.metal", output / "probe.frag", output / "probe.vert"
    flags = ("dxc", "-T", "cs_6_0", "-E", "OpticsMain", "-Ges", "-Gis")
    native = invoke(*flags, str(hlsl), "-Fo", str(dxil))
    validator = shutil.which("dxv")
    if validator is not None:
        native["validator"] = invoke(validator, str(dxil))
    invoke(*flags, "-spirv", "-fspv-target-env=vulkan1.0", str(hlsl), "-Fo", str(spv))
    spirv = invoke("spirv-val", "--target-env", "vulkan1.0", str(spv))
    metal_result = metal_status(spv, metal)
    vert.write_text(VERTEX_ES)
    frag.write_text(fragment_es())
    gles = [invoke("glslangValidator", "-S", shader, str(path))
            for shader, path in (("vert", vert), ("frag", frag))]
    hashes = {p.name: digest(p) for p in (spv, dxil, metal, frag, vert)}
    return {"DXIL_SM6": native, "VULKAN_SPIRV": spirv, "GLES3": gles, "METAL": metal_result,
            "D3D9_SM2_SM3": legacy_status(output), "sha256": hashes}


def metal_status(spv, metal):
    written = invoke("spirv-cross", str(spv), "--msl", "--msl-version", "20000", "--output", str(metal))
    apple = shutil.which("xcrun")
    if apple is None:
        return {"status": "TRANSLATED_NOT_COMPILED", "translation": written}
    target = str(metal.with_suffix(".air"))
    result = invoke(apple, "-sdk", "macosx", "metal", "-std=metal2.0", "-c", str(metal), "-o", target)
    return {"status": "COMPILED_NOT_EXECUTED", "translation": written, "compiler": result}


def legacy_status(output):
    tool = shutil.which("fxc")
    if tool is None:
        return {"status": "FXC_UNAVAILABLE", "verifiedAluSlots": None}
    archive = []
    for model in ("ps_2_0", "ps_3_0"):
        archive.append(invoke(tool, "/T", model, "/E", "OldClip", "/Fo", str(output / (model + ".cso")),
                              "/Fc", str(output / (model + ".asm")), str(BASE / "legacy_ray.hlsl")))
    return {"status": "COMPILED_NOT_EXECUTED_COUNTS_UNVERIFIED", "profiles": archive, "verifiedAluSlots": None}


def gles_frame(samples):
    names = ("centerInput", "historyInput", "extentInput", "tensorInput")
    planes = samples.reshape(64, 64, 4, 4).transpose(2, 0, 1, 3)
    with Context() as context:
        read, timings = context.draw(VERTEX_ES, fragment_es(), dict(zip(names, planes)), 64, 64, 2, 32)
        return read.reshape(-1, 2, 4), timings, context.renderer, context.version


def evidence(options):
    os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    os.environ["LIBGL_ALWAYS_SOFTWARE"] = "1"
    os.environ["LP_NUM_THREADS"] = "1"
    os.environ["MESA_SHADER_CACHE_DISABLE"] = "true"
    os.environ["VK_DRIVER_FILES"] = str(options.icd.resolve(strict=True))
    options.output.mkdir(exist_ok=False)
    compiled = translated(options.output)
    samples = fixture(options.seed)
    es, es_times, es_renderer, es_version = gles_frame(samples)
    code = (options.output / "core.spv").read_bytes()
    spool, vk_times, vk_renderer = run(code, samples.tobytes(), len(samples), 32)
    vulkan = np.frombuffer(spool, dtype="<f4").reshape(-1, 2, 4)
    es_compare, vk_compare = public_checks(samples, es), public_checks(samples, vulkan)
    self_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    child_rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024
    if max(self_rss, child_rss) >= READBACK_BUDGET:
        raise ValueError("Process memory budget exceeded")
    difference = float(np.max(np.abs(es - vulkan)))
    if difference >= 2e-6:
        raise ValueError("Software backends disagree")
    return {"pid": os.getpid(), "seed": options.seed, "compiled": compiled,
            "gles": {"renderer": es_renderer, "version": es_version, "rawWallNs": es_times, "oracle": es_compare},
            "vulkan": {"renderer": vk_renderer, "rawWallNs": vk_times, "oracle": vk_compare},
            "dualBackendMaxFloatDifference": difference, "processPeakRssBytes": self_rss,
            "maxCompilerProcessRssBytes": child_rss, "width": 64, "height": 64,
            "scope": "software RGBA32F fragment / SPIR-V compute; no Direct3D/Metal runtime or hardware timing"}


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--output", required=True, type=Path)
    args.add_argument("--icd", required=True, type=Path)
    args.add_argument("--seed", required=True, type=int)
    options = args.parse_args()
    proof = evidence(options)
    with (options.output / "receipt.json").open("x", encoding="utf-8") as stream:
        json.dump(proof, stream, allow_nan=False, indent=2)
        stream.write("\n")
    devices = (proof["gles"]["renderer"], proof["vulkan"]["renderer"])
    print(proof["pid"], *devices, proof["dualBackendMaxFloatDifference"])


if __name__ == "__main__":
    main()
