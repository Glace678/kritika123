# 【模块职责】独立复核粒子三角格穿越、碰撞时刻、摩擦反弹、透视速度及旋度场的离散散度。
# 【上游入口与下游输出】接收自有求解器和外部地图索引，输出一万种子、每图逐面检查和整段最小净空。
# 【线程模型与不变量】不调用待验内核求法线或净空。时段分段检查覆盖格线与两面之间的对角线。
# 【安全修改指南（供人类与轻量 AI 阅读）】保留越岭终点均在上方的漏判负对照，不得只比较终点。
import hashlib
import math
import random

import numpy as np

from camera_ground import inventory, read_field
from zenith_physics_capture import require
from ground_sparks import PITCH, Terrain, pointer


def peak(values):
    return float(np.max(np.abs(values), initial=0.))


def altitude(terrain, points):
    # 独立重心权重，三角形分别是左下和右上；不用求解器的平面斜率。
    x = points[:, 0] / terrain.dx
    y = points[:, 1] / terrain.depth
    field = terrain.levels
    cols = field.shape[1]
    rows = field.shape[0]
    require(((x >= 0.) & (x <= cols - 1) & (y >= 0.) & (y <= rows - 1)).all(), "outside grid")
    i = np.minimum(x.astype(np.int32), cols - 2)
    j = np.minimum(y.astype(np.int32), rows - 2)
    s, t = x - i, y - j
    a = field[j, i]
    b = field[j, i + 1]
    c = field[j + 1, i]
    d = field[j + 1, i + 1]
    first = a * (1. - s - t) + b * s + c * t
    second = b * (1. - t) + c * (1. - s) + d * (s + t - 1.)
    return np.where(s + t <= 1., first, second)


def response(velocity, n):
    normal = (n * velocity).sum(axis=1)
    require((normal < 0.).all(), "separating contact")
    plane = velocity - normal[:, None] * n
    cross = np.linalg.norm(plane, axis=1)
    opposition = np.maximum(.25 * 1.48 * normal, -cross)
    unit = np.zeros_like(plane)
    np.divide(plane, cross[:, None], out=unit, where=cross[:, None] > 0.)
    return velocity + unit * opposition[:, None] - n * (1.48 * normal)[:, None]


def energy(events):
    if not len(events):
        return 0.
    n = events[:, 5:8]
    before, after = events[:, 8:11], events[:, 11:14]
    loss = np.sum(before * before - after * after, axis=1)
    require(np.min(loss) >= -1.e-10, "artificial energy")
    require(np.min(n[:, 2]) > 0., "downward normal")
    return max(peak(response(before, n) - after), peak((n * n).sum(axis=1) - 1.))


def positions(first, last, terrain):
    u = first[:, :2] / (terrain.dx, terrain.depth)
    v = last[:, :2] / (terrain.dx, terrain.depth)
    lines = ((u[:, 0], v[:, 0]), (u[:, 1], v[:, 1]), (u.sum(axis=1), v.sum(axis=1)))
    count = 0
    gap = min(float(np.min(p[:, 2] - altitude(terrain, p))) for p in (first, last))
    for start, finish in lines:
        bound = np.maximum(start, finish)
        knot = np.floor(np.minimum(start, finish)) + 1.
        while (knot < bound).any():
            ids = np.flatnonzero(knot < bound)
            ratio = (knot[ids] - start[ids]) / (finish[ids] - start[ids])
            at = first[ids] + (last[ids] - first[ids]) * ratio[:, None]
            gap = min(gap, float(np.min(at[:, 2] - altitude(terrain, at))))
            count += len(ids)
            knot[ids] += 1.
    return gap, count


def pieces(terrain, initial, final, events):
    hits = final[:, 9].astype(int)
    count = len(initial) + len(events)
    ids = events[:, 0].astype(int)
    require(np.array_equal(ids, np.repeat(np.arange(len(initial)), hits)), "out-of-order events")
    begin = np.empty((count, 3))
    end = np.empty_like(begin)
    velocity = np.empty_like(begin)
    t0, t1 = np.zeros(count), np.empty(count)
    last = np.cumsum(hits + 1) - 1
    first = last - hits
    begin[first], velocity[first] = initial[:, :3], initial[:, 3:6]
    end[last], t1[last] = final[:, :3], initial[:, 6]
    meeting = ids + np.arange(len(events))
    end[meeting] = begin[meeting + 1] = events[:, 2:5]
    t1[meeting] = t0[meeting + 1] = events[:, 1]
    velocity[meeting + 1] = events[:, 11:14]
    require(np.array_equal(velocity[meeting], events[:, 8:11]), "pre-contact velocity changed")
    require(np.array_equal(velocity[last], final[:, 3:6]), "post-contact velocity changed")
    require(np.array_equal(begin[last], final[:, 6:9]), "last visible segment changed")
    require(np.all(t1 >= t0), "negative leg duration")
    delta = peak(end - begin - (t1 - t0)[:, None] * velocity)
    gap, count = positions(begin, end, terrain)
    require(gap >= -1.e-10 and delta <= 1.e-8, "invalid path or unbounded correction")
    return gap, count, delta


def audit(terrain):
    original = terrain.step
    values = dict(paths=0, hits=0, knots=0, min_gap=math.inf, displacement=0., law=0.)

    def observed(states, capacity=None):
        result, events = original(states, capacity)
        gap, count, delta = pieces(terrain, states, result, events)
        values["paths"] += len(states)
        values["hits"] += len(events)
        values["knots"] += count
        values["min_gap"] = min(values["min_gap"], gap)
        values["displacement"] = max(values["displacement"], delta)
        values["law"] = max(values["law"], energy(events))
        return result, events

    terrain.step = observed
    return values


def rejected(ground, states, code, capacity=None):
    try:
        ground.step(states, capacity)
    except ArithmeticError as error:
        require(str(error).endswith(": " + str(code)), "wrong rejection")
        return
    raise ValueError("accepted negative control")


def fields(native):
    worst, bad, smallest = 0., 0, math.inf
    mix = hashlib.sha256()
    shift = np.eye(3) * PITCH
    probes = np.concatenate((shift, -shift, shift[:2]))
    velocity = np.empty_like(probes)
    for seed in range(10000):
        gen = random.Random(seed)
        base = np.array([gen.uniform(-8., 12.) for _ in range(3)])
        points = base + probes
        stamp = gen.uniform(0., 31.)
        ok = native.zen_spark_flow(pointer(points), pointer(velocity), 8, seed, stamp)
        require(ok == 1, "field rejected")
        require(velocity[:2].tobytes() == velocity[6:].tobytes(), "cross-lane divergence")
        diagonal = (np.diag(velocity[:3]) - np.diag(velocity[3:6])) / (2. * PITCH)
        worst = max(worst, abs(math.fsum(diagonal)))
        bad += abs(float(diagonal[0] + diagonal[1])) >= 1.e-6
        smallest = min(smallest, float(np.linalg.norm(velocity[:6])))
        mix.update(velocity[:6])
    require(bad > 9900 and worst < 1.e-6 and smallest > 0., "divergence or control")
    return dict(seeds=10000, residual=worst, broken=bad, min_norm=smallest, sha256=mix.hexdigest())


def slopes(native):
    plane = np.arange(12, dtype=float)
    x, y = np.meshgrid(plane, plane)
    worst, normal, law = 0., 0., 0.
    for seed in range(10000):
        gen = random.Random(seed)
        a, b = gen.randint(-20, 20) / 16., gen.randint(-20, 20) / 16.
        floor = Terrain(native, a * x + b * y, 1., 1.)
        n = np.array([-a, -b, 1.])
        n /= np.linalg.norm(n)
        u, v = gen.uniform(4., 6.), gen.uniform(4., 6.)
        touch = np.array((u, v, a * u + b * v))
        speed = np.array([gen.uniform(-9., 9.) for _ in range(3)])
        speed -= n * (speed.dot(n) + gen.uniform(.1, 8.))
        t = gen.uniform(.005, .026)
        state = np.concatenate((touch - t * speed, speed, (.03,)))[None, :]
        final, events = floor.step(state)
        require(len(events) == 1, "expected unique impact")
        after = response(speed[None, :], n[None, :])[0]
        end = touch + (.03 - t) * after
        worst = max(worst, abs(float(events[0, 1] - t)), peak(events[0, 2:5] - touch), peak(final[0, :3] - end))
        normal = max(normal, peak(events[0, 5:8] - n))
        law = max(law, energy(events))
        state[0, :3] = touch - n * .001
        rejected(floor, state, -2)
    require(max(worst, normal, law) < 1.e-10, "wrong analytical solution")
    return dict(seeds=10000, buried=10000, error=worst, normal=normal, velocity=law)


def ridge(native):
    field = np.zeros((6, 6))
    field[:, 2] = 1.
    terrain = Terrain(native, field, 1., 1.)
    paths = np.zeros((10000, 7))
    for seed, row in enumerate(paths):
        gen = random.Random(seed)
        row[:3] = (gen.uniform(1.05, 1.3), gen.uniform(1., 4.), gen.uniform(.54, .84))
        row[3] = (gen.uniform(2.65, 2.95) - row[0]) / .04
        row[6] = .04
    unconstrained = paths[:, :3] + paths[:, 3:6] * paths[:, 6, None]
    require(np.all(paths[:, 2] > altitude(terrain, paths)), "start invalid")
    require(np.all(unconstrained[:, 2] > altitude(terrain, unconstrained)), "bad endpoint control")
    final, events = terrain.step(paths)
    require(len(events) == len(paths) and np.all(final[:, 9] == 1), "missed interior ridge")
    exact = (1. + paths[:, 2] - paths[:, 0]) / paths[:, 3]
    delta = peak(exact - events[:, 1])
    gap, knots, slip = pieces(terrain, paths, final, events)
    require(delta < 1.e-12 and energy(events) < 1.e-10, "ridge error")
    rejected(terrain, paths, -4, len(events) - 1)
    return dict(seeds=10000, endpoint_misses=10000, error=delta, gap=gap, knots=knots, slip=slip)


def real(native, selection, archive):
    entries, digest = inventory(selection, archive)
    rows = []
    for seed, record in enumerate(entries.values()):
        heights, field = read_field(record, selection.parent)
        terrain = Terrain(native, heights, field.dx, field.dz)
        batch = drops(terrain, seed)
        states, expected, normal = batch
        final, contacts = terrain.step(states)
        require(np.all(final[:, 9] == 1.), "unexpected hit count")
        gap, crossings, delta = pieces(terrain, states, final, contacts)
        law = energy(contacts)
        timing = peak(contacts[:, 1] - expected)
        direction = peak(contacts[:, 5:8] - normal)
        require(max(law, timing, direction) < 1.e-9, "terrain response mismatch")
        rows.append(dict(
            identity=record["sha256"], height=record["height_sha256"], paths=len(states), min_gap=gap,
            interior=crossings, correction=delta, law=law, time_error=timing, axis=direction,
        ))
    require(len(rows) == 1042, "partial inventory")
    return dict(rows=rows, archive=digest)


def drops(terrain, seed):
    # 双面各八束，均取面心；撞后余时不足以离开该三角形，法线由独立两棱叉积给出。
    gen = np.random.default_rng(seed)
    x = gen.integers(0, terrain.grid.columns - 1, size=16)
    y = gen.integers(0, terrain.grid.rows - 1, size=16)
    odd = np.arange(16) % 2 > 0
    corner = np.where(odd, 1., 0.)
    sign = np.where(odd, -1., 1.)
    level = terrain.levels
    left = level[y + odd, x + odd].astype(float)
    across = level[y + odd, x + ~odd].astype(float)
    depth = level[y + ~odd, x + odd].astype(float)
    horizontal = np.column_stack((sign * terrain.dx, np.zeros(16), across - left))
    vertical = np.column_stack((np.zeros(16), sign * terrain.depth, depth - left))
    axis = np.cross(horizontal, vertical)
    axis /= np.linalg.norm(axis, axis=1)[:, None]
    paths = np.zeros((16, 7))
    paths[:, 0] = (x + corner + sign / 3.) * terrain.dx
    paths[:, 1] = (y + corner + sign / 3.) * terrain.depth
    paths[:, 2] = altitude(terrain, paths) + .0625
    paths[:, 5] = -7.5
    touch = 1. / 120.
    paths[:, 6] = touch + min(.001, .1 * min(terrain.dx, terrain.depth) / 7.5)
    return paths, touch, axis


def valley(native):
    hills = np.tile(np.array([0., 10., 0., 10., 0.]), (3, 1))
    terrain = Terrain(native, hills, .125, 1.)
    entering = np.array((.25, 1., .025, 3.5, 0., -.9, .065))[None, :]
    final, events = terrain.step(entering)
    require(len(events) >= 6, "missed repeated contact")
    gap, knots, slip = pieces(terrain, entering, final, events)
    require(energy(events) < 1.e-12, "nonphysical repeated impact")
    # 精确位于陡峭凹谷顶点时不假定唯一法向；达到接触上限必须拒绝整批。
    entering[0, 2] = 0.
    rejected(terrain, entering, -4)
    entering[0, 0] = -.01
    rejected(terrain, entering, -2)
    entering[0, 0] = .25
    entering[0, 3] = math.nan
    rejected(terrain, entering, -1)
    entering[0, 3] = 3.5
    terrain.levels[0, 0] = math.inf
    rejected(terrain, entering, -1)
    return dict(contacts=len(events), minimum=gap, knots=knots, slip=slip, rejected=4)


def screen(data, expect_micro=True):
    points = data["spark_positions"]
    velocity = data["spark_motions"]
    edges = data["spark_pixels"]
    require(len(points) == len(velocity) == len(edges), "screen count")
    if expect_micro:
        require(len(points) > int(data["spark_primary"]), "no displayed descendants")

    def pixels(xyz):
        scale = 840. / (7. + xyz[:, 1])
        return np.column_stack((960. + scale * (xyz[:, 0] - 4.5), 540. - scale * xyz[:, 2]))

    # 与宿主解析导数独立，按前后两个投影差比较。
    step = 1.e-5
    measured = (pixels(points + step * velocity) - pixels(points - step * velocity)) / (2. * step)
    speed = np.linalg.norm(measured, axis=1)
    length = np.maximum(.75, .95 * speed / 144.)
    span = edges[:, 1] - edges[:, 0]
    side = edges[:, 2] - edges[:, 1]
    center = edges.mean(axis=1)
    field = peak(measured - data["spark_velocity"])
    projected = max(peak(np.linalg.norm(span, axis=1) - length), peak(center - pixels(points)))
    width = peak(np.linalg.norm(side, axis=1) - .75)
    orientation = peak(np.sum(span * side, axis=1))
    wrong = int(np.count_nonzero(length > .751))
    require(field < 1.e-5 and projected < 1.e-7 and width < 1.e-9, "projection mismatch")
    require(orientation < 1.e-9 and np.min(np.sum(span * measured, axis=1)) >= -1.e-12, "quad rotated")
    require(wrong > 0, "constant shape control not observed")
    return dict(total=len(points), secondary=len(points) - int(data["spark_primary"]), stretched=wrong,
                velocity=field, length=projected, width=width, orthogonality=orientation)

def compare_fields(table):
    digest = hashlib.sha256()
    total = 0
    for seed in range(10000):
        rng = np.random.default_rng(seed)
        horizon = 1.e6 if seed % 11 == 0 else 11.
        points = rng.uniform(-horizon, horizon, (16 + seed % 8, 3))
        points[0] = rng.integers(-5, 6, 3)
        points[1] = (0., -0., 0.)
        points[2] = rng.integers(-5, 6)
        points[3] = (PITCH, 0., 0.)
        points[4] = (-PITCH, 0., PITCH)
        points[5] = (1.e6, -1.e6, 1.e6)
        stamp = 0. if seed % 2 else rng.uniform(0., 1.e5)
        answer = None
        velocities = np.empty_like(points)
        for native in table:
            code = native.zen_spark_flow(pointer(points), pointer(velocities), len(points), seed, stamp)
            require(code == 1 and np.isfinite(velocities).all(), "failed flow")
            sample = velocities.tobytes()
            require(answer is None or answer == sample, f"changed field {seed}")
            answer = sample
        digest.update(answer)
        total += len(points)
        points[-1, seed % 3] = math.nan
        ok = table[0].zen_spark_flow(pointer(points), pointer(velocities), len(points), seed, stamp)
        require(ok == 0, "bad tail position")
    return dict(seeds=10000, positions=total, negative=10000, changed_bytes=0, sha256=digest.hexdigest())

def edge_cases(table):
    values = [
        -1.e6, -10., -1., -1. / 3., -.25, -PITCH, np.nextafter(-PITCH, -1.), np.nextafter(-PITCH, 0.),
        np.nextafter(0., -1.), -0., 0., np.nextafter(0., 1.), np.nextafter(PITCH, 0.), PITCH,
        np.nextafter(PITCH, 1.), .25, 1. / 3., 1., 10., 1.e6,
    ]
    xyz = np.ascontiguousarray(np.stack(np.meshgrid(values, values, values), axis=3).reshape(-1, 3))
    digest = hashlib.sha256()
    count = 0
    for seed in (0, 1, 613, 2 ** 31, 2 ** 32 - 1):
        for t in (0., .25, 1. / 144., 1. / 240., 1.e5):
            first = None
            for native in table:
                out = np.empty_like(xyz)
                status = native.zen_spark_flow(pointer(xyz), pointer(out), len(out), seed, t)
                require(status == 1 and np.isfinite(out).all(), "edge range")
                require(first is None or first == out.tobytes(), "edge bit mismatch")
                first = out.tobytes()
            digest.update(first)
            count += len(xyz)
    return dict(positions=count, changed_bytes=0, sha256=digest.hexdigest())
