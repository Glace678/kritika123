"""【模块职责】把自有三维流体推进、六向光图烘焙与真实 Vulkan 烟雾着色连入运维入口。
【上下游】指定已构建的着色器/软件 ICD 和固定预算；产出六向纹理、线性帧、可读图及测量。
【不变量】密度与热量仅用于特效；不改原剧情、受击窗或伤害；高低分辨率均使用输入深度。
【修改指南】计算在 CPU 和离线读回器执行，输出中必须保持与物理 GPU、原游戏性能分列。
"""

import json
from pathlib import Path
import struct
import tempfile
from time import monotonic
from .p18_froxel_render import digest
from .p18_shaders import new_stage
from .p18_vulkan_planes import draw

GRIDS = {"study": (24, 16, 24), "mid": (40, 32, 40), "high": (64, 48, 64)}


def resolve_files(args):
    return {k: getattr(args, k).resolve(strict=True) for k in ("runner", "vertex", "shade", "resolve", "icd")}


def guide_plane(depth):
    import numpy as np

    out = np.zeros((*depth.shape, 4), dtype=float)
    out[..., 0] = depth
    return out


def scale_cards(cards, h, w):
    import numpy as np
    from scipy.ndimage import map_coordinates

    y, x = np.indices((h, w), dtype=float)
    sh, sw = cards[0].shape[:2]
    coords = np.stack(((y + 0.5) * sh / h - 0.5, (x + 0.5) * sw / w - 0.5))
    scaled = []
    for card in cards:
        bands = [
            map_coordinates(card[..., i], coords, order=1, mode="nearest", prefilter=False) for i in range(4)
        ]
        scaled.append(np.stack(bands, axis=-1))
    return scaled


def draw_cards(args, stage, cards, depth):
    import numpy as np

    h, w = depth.shape
    sh, sw = cards[0].shape[:2]
    half = args.shading == "half"
    if not half:
        cards = scale_cards(cards, h, w)
        sh, sw = h, w
    small_z = depth.reshape(sh, h // sh, sw, w // sw).min(axis=(1, 3))
    inputs = resolve_files(args)
    with tempfile.TemporaryDirectory(dir=stage) as name:
        tmp = Path(name)
        k = struct.pack("<4I4f", sw, sw, sh, sh, *args.light, 0.20)
        low, driver = draw(
            inputs, inputs["shade"], "SixWayShade", [*cards, guide_plane(small_z)], (sw, sh), k, tmp, "lit"
        )
        img = low
        if half:
            k = struct.pack("<4I4f", w, sw, sh, h, *args.light, 0.20)
            img, other = draw(
                inputs,
                inputs["resolve"],
                "SixWayResolve",
                [low, guide_plane(small_z), guide_plane(depth)],
                (w, h),
                k,
                tmp,
                "up",
            )
            if other != driver:
                raise ValueError("Vulkan device changed between particle passes")
    np.save(stage / "lit.npy", low.reshape(sh, sw, 4), allow_pickle=False)
    return img.reshape(h, w, 4), {
        "renderer": driver,
        "gpu_passes": 1 + int(half),
        "expensive_shaded_pixels": sw * sh,
        "frame_pixels": w * h,
        "full_to_shaded_ratio": w * h / (sw * sh),
    }


def fluid_frame(args, stage):
    import numpy as np
    from PIL import Image
    from .p18_fluid_transport import authored, step
    from .p18_sixway_bake import bake, scene_depth, workshop_atlas

    shape = GRIDS[args.grid]
    d, t, faces = authored(shape)
    steps = []
    started = monotonic()
    for _ in range(args.steps):
        d, t, faces, report = step(d, t, faces, 0.30)
        steps.append(report)
    physics_seconds = monotonic() - started
    np.savez(stage / "flow.npz", density=d, heat=t, face_z=faces[0], face_y=faces[1], face_x=faces[2])
    cards = bake(d, t)
    np.savez(stage / "six-way.npz", positive=cards[0], negative=cards[1], material=cards[2])
    workshop_atlas(stage / "workshop.sw6", cards)
    depth = scene_depth(shape[1] * 2, shape[2] * 2)
    img, metrics = draw_cards(args, stage, cards, depth)
    np.save(stage / "linear.npy", img, allow_pickle=False)
    bg = np.array([0.025, 0.032, 0.048])
    display = img[..., :3] + (1 - img[..., 3:]) * bg
    Image.fromarray(np.rint(255 * np.clip(display, 0, 1) ** (1 / 2.2)).astype(np.uint8)).save(
        stage / "frame.png"
    )
    return {
        **metrics,
        "grid_xyz": list(reversed(shape)),
        "voxels": d.size,
        "flow": steps,
        "physics_wall_seconds": physics_seconds,
        "workshop_atlas_sha256": digest(stage / "workshop.sw6"),
        "light_xyz": args.light,
        "png_sha256": digest(stage / "frame.png"),
        "baked_sixway_sha256": digest(stage / "six-way.npz"),
    }


def render(args):
    import math

    if (
        not 1 <= args.steps <= 6
        or not all(math.isfinite(x) for x in args.light)
        or sum(x * x for x in args.light) < 1e-10
    ):
        raise ValueError("use one to six steps and a finite nonzero light direction")
    with new_stage(args.output) as stage:
        results = fluid_frame(args, stage)
        results.update(
            shading=args.shading,
            scope="original teaching smoke, three-dimensional CPU MAC, actual standalone software Vulkan card",
            physical_gpu=False,
            in_original_game=False,
            applied_to_character_or_skill=False,
        )
        (stage / "metrics.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf8")
    return results


def register(cmds):
    p = cmds.add_parser("render-sixway", help="推进自有三维烟，烘焙正负六面，再读回真实软件 Vulkan 结果")
    for k in ("runner", "vertex", "shade", "resolve", "icd", "output"):
        p.add_argument("--" + k, type=Path, required=True)
    p.add_argument("--grid", choices=tuple(GRIDS), default="mid")
    p.add_argument("--shading", choices=("half", "native"), default="half")
    p.add_argument("--steps", type=int, default=1)
    p.add_argument("--light", type=float, nargs=3, default=[0.75, 0.35, -0.56], metavar=("X", "Y", "Z"))
    p.set_defaults(run=render)
