"""【职责】经已有本地 Vulkan RGBA32F 宿主执行一次显示合并，可从可信普通 PNG 和角色标记输出静态图。
【上下游】源图/标记/浮点历史单独绑定；着色产物和 CPU ICD 均由操作者显式选择。无游戏安装行为。
【不变量】无上一帧而开启限制时用中灰初始化，不直接放过首幅强光；不把帧间隔长当越过保护的许可。
【修改指南】处理的是 SDR 一帧。数值时间序列不做肉眼强闪测试、不生成未保护的闪烁视频。
"""

import hashlib
from pathlib import Path
import struct
import tempfile
import numpy as np
from PIL import Image
from .p18_accessible_colour import VISION, linear, srgb
from .p18_vulkan_planes import draw


def checked(path, sha, limit):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError("ordinary bounded local input required")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != sha:
            raise ValueError("input file SHA-256 differs")
    return path.resolve()


def source_png(pair):
    p = checked(*pair, 16 * 1024**2)
    with Image.open(p) as img:
        if (
            img.format != "PNG"
            or not 1 <= img.width <= 1024
            or not 1 <= img.height <= 1024
            or getattr(img, "n_frames", 1) != 1
        ):
            raise ValueError("one SDR PNG up to 1024x1024 required")
        if img.info.get("icc_profile"):
            raise ValueError("convert the selected image to standard sRGB first")
        rgba = np.array(img.convert("RGBA"), dtype=float) / 255.0
    rgba[..., :3] = linear(rgba[..., :3])
    return rgba


def semantics(pair, shape):
    if pair is None:
        return np.zeros((*shape, 4), dtype="f4")
    p = checked(*pair, 4 * 1024**2)
    with Image.open(p) as img:
        if (
            img.format != "PNG"
            or (img.height, img.width) != shape
            or img.mode != "L"
            or getattr(img, "n_frames", 1) != 1
        ):
            raise ValueError(
                "single 8-bit indexed role mask with matching dimensions required"
            )
        tag = np.array(img)
    if np.max(tag) > 2:
        raise ValueError("role 0=ordinary,1=known danger,2=known safe")
    bed = np.zeros((*shape, 4), dtype="f4")
    bed[..., 0] = tag != 0
    bed[..., 1] = tag
    return bed


def history(pair, shape):
    if pair is None:
        return np.full((*shape, 4), 0.18, dtype="f4")
    want = np.prod(shape) * 16
    p = checked(*pair, int(want))
    if p.stat().st_size != want:
        raise ValueError("incomplete RGBA32F history frame")
    old = np.fromfile(p, dtype="<f4").reshape(*shape, 4)
    if not np.isfinite(old).all() or old.min() < 0 or old.max() > 1:
        raise ValueError("invalid SDR history")
    return old


def pass_frame(files, scene, tag, prev, mode, strength, shield, dt, rate, tmp, key):
    h, w, _ = scene.shape
    if (
        mode not in range(4)
        or not 0 <= strength <= 1
        or not np.isfinite(dt)
        or dt <= 0
        or not 0.12 <= rate <= 0.36
    ):
        raise ValueError("unsupported colour, strength or temporal budget")
    constants = struct.pack("<4I4f", mode, int(shield), w, h, strength, dt, rate, 0)
    out, device = draw(
        files,
        files["fragment"],
        "AccessibilityResolve",
        [scene, tag, prev],
        (w, h),
        constants,
        tmp,
        key,
    )
    return out.reshape(h, w, 4), device


def pixels(frame):
    rgba = np.clip(frame.copy(), 0, 1)
    rgba[..., :3] = srgb(rgba[..., :3])
    return np.rint(rgba * 255).astype("u1")


def run(a):
    files = {
        k: getattr(a, k).resolve(strict=True)
        for k in ("runner", "vertex", "fragment", "icd")
    }
    scene = source_png(a.source)
    shape = scene.shape[:2]
    tag = semantics(a.roles, shape)
    prev = history(a.history, shape)
    outputs = [a.output]
    if a.next_history is not None:
        outputs.append(a.next_history)
    if len({p.resolve() for p in outputs}) != len(outputs) or any(
        p.exists() or p.is_symlink() for p in outputs
    ):
        raise ValueError("select different, unused output filenames")
    with tempfile.TemporaryDirectory(prefix="p18-display-") as name:
        frame, device = pass_frame(
            files,
            scene,
            tag,
            prev,
            VISION.index(a.vision),
            a.strength / 100,
            a.reduce_flashes,
            a.dt,
            0.36,
            Path(name),
            "static",
        )
    with a.output.open("xb") as f:
        Image.fromarray(pixels(frame)).save(f, format="PNG")
    if a.next_history is not None:
        with a.next_history.open("xb") as f:
            f.write(frame.astype("<f4").tobytes())
    return dict(
        vision=a.vision,
        strength_percent=a.strength,
        reduce_flashes=a.reduce_flashes,
        width=shape[1],
        height=shape[0],
        png_sha256=hashlib.sha256(a.output.read_bytes()).hexdigest(),
        software_device=device,
        medical_certification=False,
    )


def register(commands):
    p = commands.add_parser(
        "accessible-frame",
        help="对一幅已批准的 SDR 图应用色觉与温和变化限制；不播放闪烁",
    )
    for key in ("runner", "vertex", "fragment", "icd", "output"):
        p.add_argument("--" + key, type=Path, required=True)
    p.add_argument("--source", required=True, nargs=2, metavar=("PNG", "SHA256"))
    p.add_argument("--roles", nargs=2, metavar=("LABEL_PNG", "SHA256"))
    p.add_argument("--history", nargs=2, metavar=("F32", "SHA256"))
    p.add_argument("--next-history", type=Path)
    p.add_argument("--vision", choices=VISION, default=VISION[0])
    p.add_argument("--strength", type=float, default=100)
    p.add_argument("--dt", type=float, default=1 / 60)
    p.add_argument("--reduce-flashes", action="store_true")
    p.set_defaults(run=run)
