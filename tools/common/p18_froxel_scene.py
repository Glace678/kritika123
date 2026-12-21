"""【模块职责】构造原创拱门测试光场，或读取调用者明确提供的数字介质，不接触原版地图。
【上下游】返回相同布局的介质、光色/遮挡、光向/各向异性，以及画面底色/不透明深度。
【不变量】先校验 NPZ 声明及固定最大规模；颜色或太阳方向与季节地图名没有推导关系。
【修改指南】参与介质的散射不大于消光；光向为单位向量；没有实体 GPU 耗时估计。
"""

from pathlib import Path
import zipfile

PRESETS = {"study": (16, 8, 16), "balanced": (32, 18, 16), "high": (96, 54, 32), "ultra": (160, 90, 64)}
NAMES = {"medium", "light", "direction_g", "background_depth", "clip"}


def grid(width, height):
    import numpy as np

    y, x = np.indices((height, width), dtype=np.float64)
    nx = (2 * (x + 0.5) / width - 1) * 0.6 * width / height
    ny = (2 * (y + 0.5) / height - 1) * 0.6
    rays = np.stack((nx, ny, np.ones_like(nx)), axis=-1)
    return rays / np.linalg.norm(rays, axis=-1, keepdims=True)


def authored(preset, flat=False):
    import numpy as np

    nx, ny, nz = PRESETS[preset]
    w, h = 96, 48
    z, y, x = np.indices((nz, ny, nx), dtype=np.float32)
    medium = np.empty((nz, ny, nx, 4), np.float32)
    medium[..., :3] = [0.050, 0.042, 0.031]
    medium[..., 3] = 0.085
    medium[:, :2, :2, :] = 0
    light = np.empty_like(medium)
    light[..., :3] = [1.4, 1.0, 0.66]
    phase = 2 * np.pi * ((x + 0.5) / nx - 0.26 * (z + 0.5) / nz)
    gate = (np.cos(phase * 2.0) > 0.25) & ((y + 0.5) / ny > 0.13)
    light[..., 3] = np.where(gate, 1.0, 0.065)
    vec = np.empty_like(medium)
    vec[..., :3] = -grid(nx, ny)[None, ...]
    vec[..., 3] = 0.72
    if flat:
        light[..., 3] = 1
    background = np.empty((h, w, 4), np.float32)
    background[..., :3] = [0.055, 0.095, 0.13]
    sy, sx = np.indices((h, w), dtype=np.float32)
    background[..., 3] = np.where((sx > w * 0.48) & (sx < w * 0.55) & (sy > h * 0.43), 2.6, 16.0)
    background[:2, :5, 3] = 0.35
    return {
        "medium": medium,
        "light": light,
        "direction_g": vec,
        "background_depth": background,
        "clip": np.array([0.35, 22], dtype=np.float32),
    }


def supplied(path):
    import numpy as np

    if path.is_symlink() or not path.is_file() or path.stat().st_size > 96 * 1024**2:
        raise ValueError("unexpected scene NPZ")
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        expected = {key + ".npy" for key in NAMES}
        if len(entries) != len(expected) or {x.filename for x in entries} != expected:
            raise ValueError("unexpected float-field members")
        if sum(x.file_size for x in entries) > 96 * 1024**2:
            raise ValueError("scene float budget exceeded")
    with np.load(path, allow_pickle=False) as pack:
        return {n: pack[n] for n in NAMES}


def validate(data, preset):
    import numpy as np

    nx, ny, nz = PRESETS[preset]
    for key in ("medium", "light", "direction_g"):
        if data[key].shape != (nz, ny, nx, 4):
            raise ValueError("froxel shape differs from selected quality")
    bg = data["background_depth"]
    if bg.ndim != 3 or bg.shape[2] != 4 or not (1 <= bg.shape[0] <= 1024 and 1 <= bg.shape[1] <= 1024):
        raise ValueError("visible frame exceeds standalone preview extent")
    for value in data.values():
        if value.dtype.kind != "f" or value.dtype.itemsize != 4 or not np.isfinite(value).all():
            raise ValueError("expected finite float32 arrays")
    clip = data["clip"]
    if clip.shape != (2,) or not 0 < float(clip[0]) < float(clip[1]):
        raise ValueError("bad view range")
    if any(np.min(data[n]) < 0 for n in ("medium", "light", "background_depth")):
        raise ValueError("negative light/medium")
    if np.any(data["medium"][..., :3] > data["medium"][..., 3, None]):
        raise ValueError("scattering exceeds extinction")
    if np.max(data["light"][..., 3]) > 1:
        raise ValueError("visibility outside [0,1]")
    v = data["direction_g"]
    if not np.allclose(np.linalg.norm(v[..., :3], axis=-1), 1, atol=2e-4) or np.max(np.abs(v[..., 3])) > 0.95:
        raise ValueError("non-unit incident direction or unsupported phase")
