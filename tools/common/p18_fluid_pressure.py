"""【模块职责】在封闭三维 MAC 网格上做相容的散度/梯度与三层 V-cycle 压力投影。
【上下游】三个有向面速度进出；返回压力势、循环次数和真实离散散度，不操作游戏数据。
【不变量】墙法向通量为零；压力只差常数；粗层单元边长翻倍，因此右侧乘四。
【修改指南】平滑是加权 Jacobi，最粗层 Neumann DCT 精确解；不得把离线 CPU 耗时当作显卡性能。
"""

import numpy as np
from scipy import fft, ndimage


def inside(a, axis):
    sl = [slice(None)] * 3
    sl[axis] = slice(1, -1)
    return tuple(sl)


def divergence(faces):
    return sum(np.diff(a, axis=axis) for axis, a in enumerate(faces))


def lap(p):
    a = np.pad(p, 1, mode="edge")
    return (
        a[:-2, 1:-1, 1:-1]
        + a[2:, 1:-1, 1:-1]
        + a[1:-1, :-2, 1:-1]
        + a[1:-1, 2:, 1:-1]
        + a[1:-1, 1:-1, :-2]
        + a[1:-1, 1:-1, 2:]
        - 6 * p
    )


def degree(shape):
    a = np.full(shape, 6.0)
    for axis in range(3):
        first = [slice(None)] * 3
        first[axis] = 0
        last = [slice(None)] * 3
        last[axis] = -1
        a[tuple(first)] -= 1
        a[tuple(last)] -= 1
    return a


def restrict(a):
    z, y, x = a.shape
    return a.reshape(z // 2, 2, y // 2, 2, x // 2, 2).mean(axis=(1, 3, 5))


def levels(shape):
    out = []
    for _ in range(2):
        coords = (np.indices(shape, dtype=float) + 0.5) * 0.5 - 0.5
        out.append((degree(shape), coords))
        shape = tuple(k // 2 for k in shape)
    eig = sum(
        v.reshape(tuple(n if j == i else 1 for j, n in enumerate(shape)))
        for i, v in enumerate(2 * np.cos(np.pi * np.arange(n) / n) - 2 for n in shape)
    )
    eig[0, 0, 0] = 1.0
    return out, eig


def vcycle(p, rhs, index, stencils, eig):
    if index == 2:
        modes = fft.dctn(rhs, type=2, norm="ortho", workers=1) / eig
        modes[0, 0, 0] = 0
        return fft.idctn(modes, type=2, norm="ortho", workers=1)
    diag, coords = stencils[index]
    for _ in range(3):
        p += 0.72 * (lap(p) - rhs) / diag
    coarse = 4 * restrict(rhs - lap(p))
    delta = vcycle(np.zeros_like(coarse), coarse, index + 1, stencils, eig)
    p += ndimage.map_coordinates(delta, coords, order=1, mode="nearest", prefilter=False)
    for _ in range(3):
        p += 0.72 * (lap(p) - rhs) / diag
    return p


def project(faces):
    rhs = divergence(faces)
    first = float(np.max(np.abs(rhs)))
    net = float(rhs.sum())
    target = rhs - rhs.mean()
    stencils, eig = levels(rhs.shape)
    p = np.zeros_like(rhs)
    cycles = 0
    for _ in range(16):
        p = vcycle(p, target, 0, stencils, eig)
        p -= p.mean()
        cycles += 1
        if np.max(np.abs(lap(p) - target)) <= 5e-6:
            break
    for axis, a in enumerate(faces):
        a[inside(a, axis)] -= np.diff(p, axis=axis)
    residual = divergence(faces)
    return p, {
        "levels": 3,
        "vcycles": cycles,
        "before_linf": first,
        "after_linf": float(np.max(np.abs(residual))),
        "after_rms": float(np.sqrt(np.mean(residual**2))),
        "boundary_net_flux_before": net,
    }
