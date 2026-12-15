# 【模块职责】独立构造密水、干岛、狭长条、零散掩码及边界坏值，核对三种库的逐位一致和分区守恒。
# 【上游入口与下游输出】输入当前 C 桥、前版和显式标量编译；输出各连通域水深差、完整字节摘要及拒绝数。
# 【线程模型与不变量】只比较真实接口输出，不以内部分派宽度替代数值；掩码之外填合法非零哨兵。
# 【安全修改指南（供人类与轻量 AI 阅读）】不能只比全图总量，跨干岛的等量误传仍然是错误。
import ctypes as ct
import hashlib
import math

import numpy as np
from scipy.ndimage import label

from zenith_physics import WaterPointer
from zenith_physics_capture import require
from zenith_physics_catalog import region_entry
from zenith_physics_wading import Exchange, Path, Triple, stride_entry


def draw(seed):
    rng = np.random.default_rng(seed)
    width = int(rng.integers(2, 53))
    height = int(rng.integers(2, 41))
    mode = seed % 8
    if seed < 10:
        width, height = 256 - seed, 256
    field = rng.random((height, width, 4))
    field[:, :, 3] = field[:, :, 3] * .8 - .3
    water = np.maximum(0., .24 - field[:, :, 3] + field[:, :, 0] * .16)
    field[:, :, 1:3] = (field[:, :, 1:3] * 1.6 - .8) * water[:, :, None]
    field[:, :, 0] = water
    mask = np.ones((height, width), dtype=np.uint8)
    if mode == 1:
        mask[:, 1::2] = 0
    elif mode == 2:
        mask[::3, :] = 0
    elif mode == 3:
        mask[:, 1::2] = 0
        mask[::2, :] = 0
    elif mode >= 4:
        mask = (rng.random((height, width)) < (.03, .31, .67, .96)[mode - 4]).astype(np.uint8)
    mask[-1, -1] = 1
    return field, mask


def call(entry, field, mask, seconds):
    rows, cols = mask.shape
    temporary = np.empty_like(field)
    return entry(
        field.ctypes.data_as(WaterPointer), cols, rows, .1, seconds,
        temporary.ctypes.data_as(WaterPointer), mask.size, mask.ctypes.data_as(ct.POINTER(ct.c_uint8)),
    )


def invalid(entry, original, region, seed):
    trial = original.copy()
    mask = region.copy()
    mode = seed % 6
    if mode < 4:
        trial[-1, -1, mode] = np.nan
    elif mode == 4:
        mask.flat[seed % mask.size] = 2 + seed % 254
    else:
        mask.fill(0)
    before = trial.tobytes()
    require(call(entry, trial, mask, .01) == 0, "accepted invalid mask or tail cell")
    require(before == trial.tobytes(), "bad state was committed")


def reference(functions, field, mask, seed):
    dt = .03 if seed % 7 == 0 else .01
    candidate = field.copy()
    require(call(functions[0], candidate, mask, dt) == 1, f"moving input failed {seed}")
    expect = candidate.tobytes()
    for entry in functions[1:]:
        control = field.copy()
        require(call(entry, control, mask, dt) == 1, f"reference refused {seed}")
        require(expect == control.tobytes(), f"numerical mismatch at {seed}")
    outside = mask == 0
    require(candidate[outside].tobytes() == field[outside].tobytes(), "inactive sentinel changed")
    require(candidate[:, :, 0].min() >= 0 and np.isfinite(candidate).all(), "invalid water")
    return candidate


def compare(libraries):
    functions = [region_entry(lib) for lib in libraries]
    lanes = [int(lib.library.kpu_water_lanes()) for lib in libraries]
    require(lanes[-1] == 1 and lanes[0] in (1, 8), "scalar or dispatch identity")
    digest = hashlib.sha256()
    peak = 0.
    components = cells = active = 0
    for seed in range(10000):
        initial, domain = draw(seed)
        final = reference(functions, initial, domain, seed)
        invalid(functions[0], initial, domain, seed)
        ids, count = label(domain)
        before = np.bincount(ids.ravel(), initial[:, :, 0].ravel())[1:]
        after = np.bincount(ids.ravel(), final[:, :, 0].ravel())[1:]
        peak = max(peak, float(np.max(np.abs(after - before) / np.maximum(1., before))))
        digest.update(final)
        components += count
        cells += domain.size
        active += int(domain.sum())
    require(peak < 1.e-12, "mass crossed a closed component")
    return dict(
        lanes=lanes, seeds=10000, rejected=10000, components=components, cells=cells, active=active,
        peak=peak, sha256=digest.hexdigest(), differing_bytes=0,
    )


def forcing(seed):
    # 第一组：单足永远位于同一格，初始静湖满足一整步，阻力却使实际波速超过该上限。
    rng = np.random.default_rng(seed + 10000)
    side = 16
    origin = side // 2
    single = seed % 4 == 0
    count = 1 if single else 2 + seed % 7
    dx = .04 if single else rng.uniform(.045, .30)
    dt = .015 if single else rng.uniform(.005, .025)
    depth = .20 if single else rng.uniform(.08, .32)
    field = np.zeros((side, side, 4))
    field[:, :, 0] = depth
    field[:, :, 3] = -depth
    mask = np.ones((side, side), dtype=np.uint8)
    if not single:
        mask[rng.random((side, side)) < .16] = 0
        mask[origin - 1:origin + 2, origin - 1:origin + 2] = 1
    center = (origin + .5) * dx
    paths = (Path * count)()
    for i, path in enumerate(paths):
        path.radius = .18 if single else rng.uniform(.025, .12)
        path.mass = 20. if single else rng.uniform(.5, 15.)
        path.start = Triple(center, -depth, center)
        if single:
            path.finish = Triple(center + rng.uniform(.016, .019), -depth, center)
        else:
            delta = rng.uniform(-.05, .05, 3)
            path.finish = Triple(*(a + b for a, b in zip(path.start, delta)))
    return field, mask, paths, dx, dt, depth


def stride(entry, data, valid):
    field, mask, paths, dx, dt, _ = data
    rows, columns = mask.shape
    results = (Exchange * len(paths))()
    ct.memset(results, 0x51, ct.sizeof(results))
    before = bytes(results)
    grid = field.copy()
    temp = np.empty_like(grid)
    signal = entry(
        grid.ctypes.data_as(WaterPointer), columns, rows, dx, dt,
        temp.ctypes.data_as(WaterPointer), mask.size, mask.ctypes.data_as(ct.POINTER(ct.c_uint8)),
        paths, len(paths), results, ct.sizeof(results),
    )
    require(signal == valid, "wrong acceptance for foot paths")
    if not valid:
        require(before == bytes(results) and grid.tobytes() == field.tobytes(), "partial stride commit")
    return grid.tobytes(), results


def source_bounds(libraries):
    functions = [stride_entry(lib) for lib in libraries]
    digest = hashlib.sha256()
    crossings = radial = late = 0
    for seed in range(10000):
        data = forcing(seed)
        _, _, paths, dx, dt, depth = data
        field, results = stride(functions[0], data, True)
        for other in functions[1:]:
            control, refs = stride(other, data, True)
            require(control == field and bytes(refs) == bytes(results), f"source mismatch {seed}")
        if seed % 4 == 0:
            require(results[0].contacts == 1 and results[0].radial_work == 0., "not a single-cell source")
            before = math.sqrt(9.81 * depth)
            after = before + abs(results[0].water_impulse[0]) / (1000. * dx * dx * depth)
            require(before < .65 * dx / dt < after, "source did not cross CFL boundary")
            crossings += 1
        radial += int(any(result.radial_work > 0. for result in results))
        late += int(len(paths) > 1 and results[0].contacts > 0)
        digest.update(field)
        digest.update(bytes(results))
        paths[-1].radius = 0.
        stride(functions[0], data, False)
    require(crossings == 2500 and radial > 0 and late == 7500, "missing forcing coverage")
    return dict(
        seeds=10000, rejected=10000, late=late, radial=radial, crossing=crossings,
        sha256=digest.hexdigest(), differing_bytes=0,
    )
