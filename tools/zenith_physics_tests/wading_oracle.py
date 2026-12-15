# 【模块职责】用分段正部函数的解析原函数和整层积分守恒，独立复核足迹浸入、双向阻力与竖直挤水。
# 【上游入口与下游输出】按种子构造局部平底水层，调用正式 C 桥；输出最坏误差和拒绝计数。
# 【线程模型与不变量】不读取求解器内部变量；测试一万种不同数据，水面上方的平移负对照逐例执行。
# 【安全修改指南（供人类与轻量 AI 阅读）】不要用正反冲量互相复制作为证明，还须核水层实际动量增量。
import ctypes as ct
import math
import random
import time

from zenith_physics import WaterCell
from zenith_physics_capture import require
from zenith_physics_catalog import measure, region_entry
from zenith_physics_wading import Exchange, Path, Triple, Wading, stride_entry


SIZE = 16
CELLS = SIZE * SIZE
CENTER = (SIZE // 2) * (SIZE + 1)
DT = 1. / 120.
DX = .25
ANCHOR = (SIZE // 2 + .5) * DX
SCALE = 1000. * DX ** 2


def primitive(x):
    return .5 * max(x, 0.) ** 2


def area(y, bottom, height):
    full = primitive(y + height - bottom) - primitive(y - bottom)
    above = primitive(y + height) - primitive(y)
    return full - above


def exposure(start, finish, depth, radius):
    height = 2. * radius
    if finish == start:
        overlap = max(0., min(0., start + height) - max(-depth, start))
        return DT * float(overlap > 0.), DT * overlap / height
    low, high = sorted((start, finish))
    wet = max(0., min(high, 0.) - max(low, -depth - height))
    if wet <= 0.:
        return 0., 0.
    integral = area(high, -depth, height) - area(low, -depth, height)
    return DT * wet / (high - low), DT * integral / ((high - low) * height)


def flat(depth):
    grid = (WaterCell * CELLS)()
    for cell in grid:
        cell.h = depth
        cell.bed = -depth
    return grid


def endpoints(seed):
    rng = random.Random(seed)
    radius = rng.uniform(.025, .12)
    mass = rng.uniform(.5, 15.)
    depth = rng.uniform(.06, .4)
    x = rng.uniform(-.06, .06)
    z = rng.uniform(-.06, .06)
    y = rng.uniform(-depth - radius * 2.2, .04)
    sign = 1. if seed % 2 else -1.
    delta = sign * rng.uniform(.004, .04) if seed % 7 else 0.
    start = Triple(ANCHOR, y, ANCHOR)
    finish = Triple(ANCHOR + x, y + delta, ANCHOR + z)
    return Path(start, finish, radius, mass), depth


def reference(path, depth):
    velocity = tuple((b - a) / DT for a, b in zip(path.start, path.finish))
    speed = math.sqrt(sum(v * v for v in velocity))
    wet, covered = exposure(path.start[1], path.finish[1], depth, path.radius)
    water_mass = SCALE * depth
    reduced = (path.mass * water_mass) / (path.mass + water_mass)
    coefficient = .5 * math.pi * path.radius ** 2 * 1000. * covered * speed
    factor = coefficient * reduced / (coefficient + reduced)
    impulse = factor * velocity[0], factor * velocity[2]
    weber = 2000. * speed ** 2 * path.radius / .072
    froude = speed / math.sqrt(9.81 * depth)
    if not covered:
        weber, froude = 0., 0.
    return dict(wet=wet, covered=covered, impulse=impulse, weber=weber, froude=froude)


def orientation(grid, receipt):
    if not receipt.contacts:
        return 0.
    def height(index):
        return grid[index].bed + grid[index].h
    dx = (height(CENTER + 1) - height(CENTER - 1)) / (2 * DX)
    dz = (height(CENTER + SIZE) - height(CENTER - SIZE)) / (2 * DX)
    expected = -dx, 1., -dz
    norm = math.hypot(*expected)
    error = max(abs(a - b / norm) for a, b in zip(receipt.normal, expected))
    return max(error, abs(receipt.probe[1] - height(CENTER)))


def observe(grid, receipt, path, depth, metrics):
    expected = reference(path, depth)
    signed = []
    actual = []
    for i, component in enumerate(("hu", "hv")):
        measured = math.fsum(getattr(cell, component) for cell in grid) * SCALE
        actual.append(abs(measured - expected["impulse"][i]))
        signed.append(abs(receipt.water_impulse[i] + receipt.body_impulse[i]))
        actual.append(abs(receipt.water_impulse[i] - expected["impulse"][i]))
    metrics["impulse"] = max(metrics["impulse"], *actual)
    metrics["reciprocal"] = max(metrics["reciprocal"], *signed)
    metrics["wet"] = max(metrics["wet"], abs(receipt.wet_seconds - expected["wet"]))
    metrics["covered"] = max(metrics["covered"], abs(receipt.covered_seconds - expected["covered"]))
    for key in ("froude", "weber"):
        delta = abs(getattr(receipt, key) - expected[key]) / max(1., expected[key])
        metrics[key] = max(metrics[key], delta)
    drift = abs(math.fsum(c.h for c in grid) - depth * CELLS) / (depth * CELLS)
    metrics["volume"] = max(metrics["volume"], drift)
    metrics["normal"] = max(metrics["normal"], orientation(grid, receipt))
    metrics["wet_paths"] += int(receipt.contacts > 0)
    metrics["radial"] += int(receipt.radial_work > 0.)
    metrics["spray"] += int(receipt.spray)
    require(receipt.drag_loss >= 0., "drag added kinetic energy")
    require(receipt.radial_work <= receipt.vertical_budget + 1.e-13, "vertical energy mismatch")
    require(bool(receipt.contacts) == bool(expected["wet"]), "wrong wet dispatch")
    require(min(c.h for c in grid) >= 0, "negative water level")


def negative(entry, path, depth, scratch, mask):
    grid = flat(depth)
    saved = bytes(grid)
    high = Path.from_buffer_copy(path)
    high.start[1] = high.finish[1] = 2.
    result = Exchange()
    success = entry(grid, SIZE, SIZE, DX, DT, scratch, CELLS, mask, high, 1, result, ct.sizeof(result))
    require(success and not result.contacts and not result.spray, "air impulse")
    require(saved == bytes(grid), "unforced still water drift")


def trial(api, count, durations):
    entry = stride_entry(api)
    scratch = (WaterCell * CELLS)()
    mask = (ct.c_uint8 * CELLS)(*([1] * CELLS))
    metrics = dict(impulse=0., reciprocal=0., wet=0., covered=0., weber=0., froude=0., volume=0.)
    metrics.update(wet_paths=0, radial=0, spray=0, seeds=count, negative=count, normal=0.)
    for seed in range(1, count + 1):
        path, depth = endpoints(seed)
        grid = flat(depth)
        receipt = Exchange()
        start = time.perf_counter_ns()
        ok = entry(grid, SIZE, SIZE, DX, DT, scratch, CELLS, mask, path, 1, receipt, ct.sizeof(receipt))
        durations.append(time.perf_counter_ns() - start)
        require(ok == 1, f"flat path refused at seed {seed}")
        observe(grid, receipt, path, depth, metrics)
        negative(entry, path, depth, scratch, mask)
    return metrics


def crossing(api):
    # 八个完整路径片段，三段穿过无数据空洞。两个端点所在列不同，不能只算最后一格。
    entry = stride_entry(api)
    dt = 1. / 40.
    dx = 1. / 16.
    grid = flat(.12)
    scratch = (WaterCell * CELLS)()
    mask = (ct.c_uint8 * CELLS)()
    for i in range(CELLS):
        if i % SIZE in (4, 8, 10):
            grid[i] = WaterCell()
        else:
            mask[i] = 1
    start = Triple(3 * dx, -.03, 7.5 * dx)
    finish = Triple(11 * dx, -.03, 7.5 * dx)
    path = Path(start, finish, .03, .1)
    result = Exchange()
    ok = entry(grid, SIZE, SIZE, dx, dt, scratch, CELLS, mask, path, 1, result, ct.sizeof(result))
    require(ok and result.contacts == 5, "disconnected water crossing")
    require(abs(result.wet_seconds - dt * 5 / 8) < 1.e-15, "contact duration on holes")
    require(abs(result.covered_seconds - dt * 5 / 16) < 1.e-15, "covered time on holes")
    for i, cell in enumerate(grid):
        if not mask[i]:
            require(not cell.h and not cell.hu and not cell.hv, "injected into absent cell")
    return result.show((0., 0., 0.))


def rejected(api):
    entry = stride_entry(api)
    path, depth = endpoints(361)
    paths = (Path * 2)(path, path)
    grid = flat(depth)
    scratch = (WaterCell * CELLS)()
    mask = (ct.c_uint8 * CELLS)(*([1] * CELLS))
    ledger = (Exchange * 2)()
    ct.memset(ledger, 0x5c, ct.sizeof(ledger))
    saved = bytes(grid), bytes(ledger)
    cases = []

    def test(label, workspace=scratch, source=paths, count=2, output=ledger, capacity=ct.sizeof(ledger)):
        ok = entry(grid, SIZE, SIZE, DX, DT, workspace, CELLS, mask, source, count, output, capacity)
        require(not ok and saved == (bytes(grid), bytes(ledger)), label)
        cases.append(label)

    test("short output", capacity=ct.sizeof(ledger) - 1)
    test("no contacts", count=0)
    test("too many contacts", count=9)
    test("aliased scratch", workspace=grid)
    test("aliased ledger", output=ct.cast(grid, ct.POINTER(Exchange)))
    test("aliased inputs", source=ct.cast(scratch, ct.POINTER(Path)))
    test("missing inputs", source=None)
    mask[0] = 2
    test("mask not binary")
    mask[0] = 1
    paths[1].radius = 0.
    test("second path radius")
    paths[1] = path
    paths[1].mass = math.nan
    test("second path mass")
    paths[1] = path
    paths[1].finish[0] += 3.
    test("second path velocity")
    return cases


def stream_controls(api):
    key = "local", 0., 1.
    tiles = {(x, z): .1 for x in range(4) for z in range(4)}
    settings = dict(seconds=DT, steps=3, emit_cells=False)
    first = dict(start=[1.15, -.04, 2.15], finish=[1.17, -.05, 2.16], mass=4., radius=.06, stream=1)
    second = dict(start=first["finish"], finish=[1.18, -.06, 2.17], mass=4., radius=.06, stream=1)
    template = dict(map="local", spacing=1., surfaceY=0.)
    initial = dict(**template, tick=0, sole=first)
    next_step = dict(**template, tick=1, sole=second)
    pulse = dict(**template, x=1, z=2, hu=.013, hv=.005)

    def execute(events):
        host = Wading(api, key, tiles, events, settings)
        return measure(key, tiles, region_entry(api), events, settings, host)

    correct = execute((pulse, initial, next_step))
    require(correct["footsteps"]["wet"] == 2, "mixed pulse and foot")
    require(math.hypot(*correct["footsteps"]["traces"][1]["offset"]) > 0., "feedback missing")
    cases = []

    def reject(label, events):
        try:
            execute(events)
        except ValueError:
            cases.append(label)
            return
        raise ArithmeticError(label)

    reject("repeated stream", (initial, initial))
    reject("no prior tick", (initial, dict(next_step, tick=2)))
    reject("incorrect index", (dict(initial, tick=3),))
    reject("unknown stream", (dict(initial, sole=dict(first, stream=9)),))
    reject("conflicting pulse", (dict(initial, hu=.1),))
    reject("timeline on pulse", (dict(pulse, tick=1), initial))
    reject("changed mass", (initial, dict(next_step, sole=dict(second, mass=6.))))
    reject("disconnected endpoints", (initial, dict(next_step, sole=first)))
    reject("ninth external sample", (dict(initial, sole=dict(first, stream=0)),) * 9)
    return cases
