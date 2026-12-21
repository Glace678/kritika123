"""【模块职责】自有三维烟团的交错速度、二阶限幅平流、热浮力和涡量约束。
【上下游】输入有限场或演示初态；一步输出新密度、温度、三个面速度与数值证据。
【不变量】坐标及速度数组均按 z,y,x 排列；墙面法向为零；无职业/技能/判定表写入口。
【修改指南】MacCormack 修正夹在实际八个出发点邻居范围；场景和步长单位为网格格长。
"""

from itertools import product
import numpy as np
from scipy import ndimage
from .p18_fluid_pressure import inside, lap, project


def sample(a, positions):
    return ndimage.map_coordinates(a, positions, order=1, mode="nearest", prefilter=False)


def average_edges(a, axis):
    lower = [slice(None)] * 3
    lower[axis] = slice(None, -1)
    upper = lower.copy()
    upper[axis] = slice(1, None)
    return 0.5 * (a[tuple(lower)] + a[tuple(upper)])


def to_faces(centered):
    faces = []
    for axis, a in enumerate(centered):
        shape = list(a.shape)
        shape[axis] += 1
        face = np.zeros(shape, dtype=float)
        face[inside(face, axis)] = average_edges(a, axis)
        faces.append(face)
    return faces


def authored(shape):
    z, y, x = (np.indices(shape, dtype=float) + 0.5) / np.asarray(shape)[:, None, None, None]
    a = np.exp(-((x - 0.40) ** 2 / 0.023 + (y - 0.47) ** 2 / 0.038 + (z - 0.37) ** 2 / 0.022))
    b = np.exp(-((x - 0.62) ** 2 / 0.028 + (y - 0.56) ** 2 / 0.020 + (z - 0.66) ** 2 / 0.034))
    density = 1.1 * a + 0.72 * b
    heat = 0.91 * a + 0.24 * b
    w = (x - 0.40) * 3.1 * a - (x - 0.62) * 2 * b
    v = (0.28 + 0.7 * (z - 0.37)) * a + 0.13 * b
    u = -(z - 0.37) * 3.1 * a + (z - 0.66) * 2 * b + 0.13 * a
    return density, heat, to_faces((w, v, u))


def traced(shape, axis, faces, dt):
    grid = np.indices(shape, dtype=float)
    offsets = np.full(3, 0.5)
    if axis is not None:
        offsets[axis] = 0
    pos = grid + offsets[:, None, None, None]
    speeds = []
    for dim, face in enumerate(faces):
        offset = np.full(3, 0.5)
        offset[dim] = 0
        speeds.append(sample(face, pos - offset[:, None, None, None]))
    distance = dt * np.stack(speeds)
    return grid - distance, grid + distance


def limit_donors(a, coords, value):
    raw = np.floor(coords).astype(np.int32)
    lo = np.full_like(a, np.inf)
    hi = np.full_like(a, -np.inf)
    for delta in product((0, 1), repeat=3):
        ijk = tuple(np.clip(raw[k] + delta[k], 0, a.shape[k] - 1) for k in range(3))
        donor = a[ijk]
        np.minimum(lo, donor, out=lo)
        np.maximum(hi, donor, out=hi)
    return np.clip(value, lo, hi)


def advect(a, pair):
    minus, plus = pair
    predicted = sample(a, minus)
    back = sample(predicted, plus)
    return limit_donors(a, minus, predicted + 0.5 * (a - back))


def confinement(faces, heat, density):
    w, v, u = [average_edges(f, k) for k, f in enumerate(faces)]
    wz, wy, wx = np.gradient(w)
    vz, vy, vx = np.gradient(v)
    uz, uy, ux = np.gradient(u)
    curl = np.stack((wy - vz, uz - wx, vx - uy), axis=-1)
    magnitude = np.linalg.norm(curl, axis=-1)
    dz, dy, dx = np.gradient(magnitude)
    grad = np.stack((dx, dy, dz), axis=-1)
    grad /= np.maximum(np.linalg.norm(grad, axis=-1, keepdims=True), 1e-12)
    force = 0.16 * np.cross(grad, curl)
    force[..., 1] += 0.35 * heat - 0.07 * density
    return (force[..., 2], force[..., 1], force[..., 0]), float(magnitude.max())


def step(density, heat, faces, dt):
    center = traced(density.shape, None, faces, dt)
    d = advect(density, center)
    h = advect(heat, center)
    new = []
    force, omega = confinement(faces, h, d)
    for axis, a in enumerate(faces):
        b = advect(a, traced(a.shape, axis, faces, dt)) + dt * 0.025 * lap(a)
        ends = [slice(None)] * 3
        ends[axis] = [0, -1]
        b[tuple(ends)] = 0
        b[inside(b, axis)] += dt * average_edges(force[axis], axis)
        new.append(b)
    pressure, stats = project(new)
    stats.update(
        vorticity_peak=omega,
        kinematic_viscosity=0.025,
        max_axis_courant=max(float(np.abs(a).max()) * dt for a in faces),
        pressure_span=float(np.ptp(pressure)),
        density_input_range=[float(density.min()), float(density.max())],
        density_output_range=[float(d.min()), float(d.max())],
        density_mass_relative_change=float(d.sum() / density.sum() - 1),
    )
    return d, h, new, stats
