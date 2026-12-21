"""【模块职责】描述平面光学场：自发光／占据与线性反照率，不混入原版碰撞或攻击数据。
【上下游】原创挡板练习场或显式输入的浮点 NPZ，产生最多 256×256 的线性场。
【不变量】场景尺寸能被最粗探针间隔整除；反照率不大于一、覆盖率在 0 到 1。
【修改指南】平面墙不能代替游戏三维网格，场景信号必须说明是真实来源还是教学构造。
"""

import zipfile


def authored():
    import numpy as np

    h, w = 32, 64
    e = np.zeros((h, w, 4), np.float32)
    rho = np.zeros_like(e)

    def slab(x0, x1, y0, y1, color, albedo):
        e[y0:y1, x0:x1, :3] = color
        e[y0:y1, x0:x1, 3] = 1
        rho[y0:y1, x0:x1, :3] = albedo

    neutral = [0.10, 0.10, 0.10]
    slab(0, w, 0, 1, 0, neutral)
    slab(0, w, h - 1, h, 0, neutral)
    slab(0, 1, 0, h, 0, neutral)
    slab(w - 1, w, 0, h, 0, neutral)
    slab(42, 45, 0, h, 0, neutral)
    slab(7, 13, 9, 18, [1.4, 1.4, 1.4], [0, 0, 0])
    slab(16, 37, 4, 7, 0, [0.02, 0.84, 0.06])
    slab(24, 27, 12, 27, 0, [0.08, 0.08, 0.08])
    return e, rho


def supplied(path):
    import numpy as np

    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4 * 1024**2:
        raise ValueError("unexpected scene file")
    with zipfile.ZipFile(path) as f:
        entries = f.infolist()
        if len(entries) != 2 or {m.filename for m in entries} != {"emission_coverage.npy", "albedo.npy"}:
            raise ValueError("not a planar lighting field")
        if sum(m.file_size for m in entries) > 3 * 1024**2:
            raise ValueError("planar scene exceeds memory budget")
    with np.load(path, allow_pickle=False) as d:
        return d["emission_coverage"], d["albedo"]


def validate(e, rho, levels):
    import numpy as np

    if e.shape != rho.shape or e.ndim != 3 or e.shape[-1] != 4:
        raise ValueError("two matching RGBA fields required")
    h, w = e.shape[:2]
    coarse = 2 << int(levels - 1)
    if not (coarse <= h <= 256 and coarse <= w <= 256 and w % coarse == 0 and h % coarse == 0):
        raise ValueError("incompatible probe grid")
    for a in (e, rho):
        if a.dtype.kind != "f" or a.dtype.itemsize != 4 or not np.isfinite(a).all():
            raise ValueError("finite float32 fields required")
    if np.min(e) < 0 or np.max(e[..., 3]) > 1 or np.min(rho) < 0 or np.max(rho) > 1:
        raise ValueError("nonphysical material range")
