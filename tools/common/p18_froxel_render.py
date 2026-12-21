"""【模块职责】经真实软件 Vulkan 光栅化两遍体素注光/积分，导出线性读回和可见 PNG。
【上下游】显式的本机构建、软件 ICD、场景和可选独立校验的原版时段选择收据。
【不变量】图像与原版地图候选明确分离，off 不启动 GPU 或分配体积；绝不修改游戏进程。
【修改指南】输入必须是自己的 shader/runner；物理 GPU、Metal、亮度与游戏内耗时要另验。
"""

import hashlib
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import tempfile
from . import p18_froxel_scene as scenes
from .p18_shaders import new_stage


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def context(args):
    path = args.schedule
    if path is None and not args.schedule_sha256:
        return None
    if (
        path is None
        or path.is_symlink()
        or path.stat().st_size > 1024**2
        or digest(path) != args.schedule_sha256
    ):
        raise ValueError("supply the independent original-map selection witness digest")
    doc = json.loads(path.read_bytes())
    original = doc["original"]
    query = doc["query"]
    if (
        original["table"] != "/Database/MapRenderTimeInfo.xml"
        or original["native_lighting_uniforms"] is not None
    ):
        raise ValueError("not a registered map-variant witness")
    return {
        "table_sha256": original["sha256"],
        "stage": query["stage"],
        "sector": query["sector"],
        "game_local_time": query["game_local_time"],
        "status": query["status"],
        "registered_map_paths": [r["map_path"] for r in query["candidates"]],
        "used_as_light_color": False,
    }


def inputs(args):
    keys = ("runner", "vertex", "inject", "resolve", "icd")
    if any(getattr(args, k) is None for k in keys):
        raise ValueError("renderer, stages and explicit software ICD required")
    return {k: getattr(args, k).resolve(strict=True) for k in keys}


def execute(files, name, material, shape, constants, tmp):
    import numpy as np

    width, height = shape
    pixels = width * height
    raw = tmp / (name + "-input.raw")
    out = tmp / (name + "-output.raw")
    zeros = np.zeros((pixels, 4), dtype="<f4")
    with raw.open("wb") as target:
        for plane in material:
            data = np.asarray(plane, dtype="<f4").reshape(-1, 4)
            if len(data) > pixels:
                raise ValueError("plane exceeds data atlas")
            data.tofile(target)
            zeros[: pixels - len(data)].tofile(target)
        for _ in range(5 - len(material)):
            zeros.tofile(target)
        target.write(constants)
    args = [
        files["runner"],
        str(width),
        str(height),
        files["vertex"],
        files[name],
        raw,
        out,
        {"inject": "FroxelInject", "resolve": "FroxelResolve"}[name],
    ]
    env = dict(os.environ, VK_ICD_FILENAMES=str(files["icd"]), VK_DRIVER_FILES=str(files["icd"]))
    job = subprocess.run(args, capture_output=True, text=True, env=env, timeout=12)
    if job.returncode:
        raise ValueError("software Vulkan pass failed: " + job.stderr[-260:])
    result = np.fromfile(out, dtype="<f4").reshape(pixels, 4)
    if not np.isfinite(result).all():
        raise ValueError("non-finite Vulkan readback")
    return result, job.stderr.strip()


def frame(data, preset, files, folder):
    import numpy as np
    from PIL import Image

    nx, ny, nz = scenes.PRESETS[preset]
    h, w = data["background_depth"].shape[:2]
    pixels = max(w * h, nx * ny * nz)
    aw = math.ceil(math.sqrt(pixels))
    ah = math.ceil(pixels / aw)
    n, f = map(float, data["clip"])
    constants = struct.pack("<6I2f", aw, w, h, nx, ny, nz, n, f)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        tmp = Path(temp)
        coeff, driver = execute(
            files, "inject", [data["medium"], data["light"], data["direction_g"]], (aw, ah), constants, tmp
        )
        resolved, name = execute(
            files, "resolve", [coeff, data["background_depth"]], (aw, ah), constants, tmp
        )
    if name != driver:
        raise ValueError("different devices used for the two raster passes")
    image = resolved[: w * h].reshape(h, w, 4)
    cells = coeff[: nx * ny * nz].reshape(nz, ny, nx, 4)
    np.save(folder / "linear.npy", image, allow_pickle=False)
    np.save(folder / "coefficients.npy", cells, allow_pickle=False)
    linear = np.maximum(image[..., :3], 0)
    display = np.rint(255 * np.power(linear / (1 + linear), 1 / 2.2)).astype(np.uint8)
    Image.fromarray(display).save(folder / "frame.png")
    return {
        "renderer": driver,
        "grid_xyz": [nx, ny, nz],
        "atlas": [aw, ah],
        "visible_wh": [w, h],
        "finite_cells": nx * ny * nz,
        "finite_output_pixels": w * h,
        "transmission_minmax": [float(image[..., 3].min()), float(image[..., 3].max())],
        "png_sha256": digest(folder / "frame.png"),
        "linear_sha256": digest(folder / "linear.npy"),
    }


def render(args):
    record = {
        "quality": args.quality,
        "stock_selection_context": context(args),
        "hardware_gpu_measured": False,
        "in_game": False,
        "source": "caller_float_fields" if args.scene else "explicitly_authored_arch_study",
    }
    with new_stage(args.output) as stage:
        if args.quality == "off":
            record["gpu_passes"] = 0
            record["allocated_froxels"] = 0
        else:
            files = inputs(args)
            scene = scenes.supplied(args.scene) if args.scene else scenes.authored(args.quality)
            scenes.validate(scene, args.quality)
            record.update(frame(scene, args.quality, files, stage))
            record["gpu_passes"] = 2
        (stage / "report.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )
    return record


def register(sub):
    cmd = sub.add_parser(
        "render-froxel", help="用自有 HLSL 和显式软件 Vulkan 渲染体积光，可独立附原版地图时段证据"
    )
    cmd.add_argument("--quality", choices=["off", *scenes.PRESETS], default="off")
    for k in ("runner", "vertex", "inject", "resolve", "icd", "scene", "schedule"):
        cmd.add_argument("--" + k, type=Path)
    cmd.add_argument("--schedule-sha256")
    cmd.add_argument("--output", type=Path, required=True)
    cmd.set_defaults(run=render)
