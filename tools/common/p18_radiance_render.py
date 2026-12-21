"""【模块职责】从稀到密合并方向辐射区间，选择性走第二遍漫反射，输出真实 Vulkan 浮点场。
【上下游】明确给出自有 shader/软件 ICD、发光与反照率；另可附仅作标识的地图时段收据。
【不变量】每级读取上一级已完成的结果；不跨写，不把 CPU 软件耗时当作显卡预算。
【修改指南】这是使用中间读回的可复现二维预览；实时引擎应保持相同依赖在设备内调度。
"""

import json
from pathlib import Path
import struct
import tempfile
from . import p18_radiance_scene as scenes
from .p18_froxel_render import context, digest
from .p18_shaders import new_stage
from .p18_vulkan_planes import draw

LEVELS = {"off": 0, "balanced": 3, "high": 4, "ultra": 5}


def passset(files, data, first, levels, bounce, tmp):
    import numpy as np

    e, rho = data
    h, w = e.shape[:2]
    far = np.zeros_like(e)
    metrics = []
    driver = None
    for k in reversed(range(levels)):
        const = struct.pack("<8I", w, h, k, levels, bounce, 0, 0, 0)
        key = f"b{bounce}-c{k}"
        far, current = draw(
            files, files["interval"], "RadianceCascade", [e, rho, far, first], (w, h), const, tmp, key
        )
        if driver is not None and driver != current:
            raise ValueError("device changed between cascades")
        driver = current
        pitch = 2 << k
        rays = 4 << (2 * k)
        metrics.append(
            {
                "level": k,
                "probe_xy": [w // pitch, h // pitch],
                "rays_per_probe": rays,
                "intervals": len(far),
                "mean_L": float(far[:, :3].mean()),
                "T_range": [float(far[:, 3].min()), float(far[:, 3].max())],
            }
        )
    const = struct.pack("<8I", w, h, 0, levels, bounce, 0, 0, 0)
    image, name = draw(
        files,
        files["collapse"],
        "RadianceCollapse",
        [e, rho, far, first],
        (w, h),
        const,
        tmp,
        f"b{bounce}-view",
    )
    if driver != name:
        raise ValueError("device changed before radiance projection")
    return image.reshape(h, w, 4), metrics, driver


def files_for(args):
    out = {}
    for name in ("runner", "vertex", "interval", "collapse", "icd"):
        p = getattr(args, name)
        if p is None:
            raise ValueError("missing local runtime or authored shader: " + name)
        out[name] = p.resolve(strict=True)
    return out


def frame(args, stage, result):
    import numpy as np
    from PIL import Image

    levels = LEVELS[args.quality]
    data = scenes.supplied(args.scene) if args.scene else scenes.authored()
    scenes.validate(*data, levels)
    files = files_for(args)
    h, w = data[0].shape[:2]
    with tempfile.TemporaryDirectory(dir=stage) as name:
        tmp = Path(name)
        direct, stats, device = passset(files, data, np.zeros_like(data[0]), levels, 0, tmp)
        final = direct
        if args.bounces:
            final, extra, other = passset(files, data, direct, levels, 1, tmp)
            if other != device:
                raise ValueError("device changed for diffuse pass")
            result["bounce_intervals"] = extra
    np.save(stage / "direct.npy", direct, allow_pickle=False)
    np.save(stage / "linear.npy", final, allow_pickle=False)
    radiance = np.maximum(final[..., :3], 0)
    display = np.rint(255 * (radiance / (1 + radiance)) ** (1 / 2.2)).astype(np.uint8)
    Image.fromarray(display).save(stage / "frame.png")
    result.update(
        grid_wh=[w, h],
        gpu_passes=(levels + 1) * (1 + args.bounces),
        finite_pixels=w * h,
        primary_intervals=stats,
        renderer=device,
        direct_sha256=digest(stage / "direct.npy"),
        linear_sha256=digest(stage / "linear.npy"),
        png_sha256=digest(stage / "frame.png"),
    )


def render(args):
    result = {
        "quality": args.quality,
        "levels": LEVELS[args.quality],
        "additional_diffuse_bounces": args.bounces,
        "scope": "planar original teaching or caller field, actual standalone software Vulkan",
        "stock_selection_context": context(args),
        "physical_gpu": False,
        "in_game": False,
        "scene": "caller" if args.scene else "explicitly_authored_emitter_baffle",
    }
    with new_stage(args.output) as stage:
        if args.quality == "off":
            result["gpu_passes"] = 0
        else:
            frame(args, stage, result)
        (stage / "report.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )
    return result


def register(sub):
    cmd = sub.add_parser(
        "render-radiance", help="真实软件 Vulkan 合并平面方向级联与可选一次漫反射，非原版或物理显卡"
    )
    cmd.add_argument("--quality", choices=LEVELS, default="off")
    cmd.add_argument("--bounces", type=int, choices=[0, 1], default=1)
    for k in ("runner", "vertex", "interval", "collapse", "icd", "scene", "schedule"):
        cmd.add_argument("--" + k, type=Path)
    cmd.add_argument("--schedule-sha256")
    cmd.add_argument("--output", required=True, type=Path)
    cmd.set_defaults(run=render)
