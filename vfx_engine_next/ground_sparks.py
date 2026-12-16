# 【模块职责】给离线四元素演示器接入三倍频涡场、地图三角格、二次火星和透视速度拉伸。
# 【上游入口与下游输出】显式传入独立地形库、原始地图与发射点；输出主粒子和短寿命火星的投影四边形。
# 【线程模型与不变量】使用旧演示器的 Z 向上坐标。畸形输入和不可解碰撞直接报错，不发布穿地或夹平帧。
# 【安全修改指南（供人类与轻量 AI 阅读）】默认模式不加载本模块。外部地形只读，不能把演示发射点当成原版命中。
import ctypes as ct
from pathlib import Path
import sys

import numpy as np


Point = ct.POINTER(ct.c_double)
Levels = ct.POINTER(ct.c_float)
Word = ct.c_uint32
PITCH = 1. / 32.


class Field(ct.Structure):
    _fields_ = [
        ("heights", Levels), ("columns", Word), ("rows", Word), ("dx", ct.c_double), ("depth", ct.c_double),
    ]


def api(library):
    native = ct.CDLL(str(Path(library).resolve(strict=True)))
    native.zen_spark_flow.argtypes = (Point, Point, Word, Word, ct.c_double)
    native.zen_spark_flow.restype = ct.c_int
    native.zen_spark_step.argtypes = (ct.POINTER(Field), Point, Word, Point, Point, Word)
    native.zen_spark_step.restype = ct.c_int
    return native


def pointer(array):
    return array.ctypes.data_as(Point)


def grid_data(source):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    try:
        from p9_map_water_unlocker import Map
    finally:
        sys.path.pop(0)
    model = Map(Path(source).read_bytes())
    cols, rows, dx, dz, at = model.terrain()
    if not (2 <= cols <= 4096 and 2 <= rows <= 4096 and cols * rows <= 4194304):
        raise ValueError("unsupported terrain extent")
    levels = np.ndarray((rows, cols), "<f4", model.body, at + 36, (cols * 36, 36))
    return levels.copy(), dx, dz, model.sha


class Terrain:
    def __init__(self, native, levels, dx, depth):
        self.api = native
        self.levels = np.ascontiguousarray(levels, dtype=np.float32)
        self.dx, self.depth = dx, depth
        rows, cols = self.levels.shape
        self.grid = Field(self.levels.ctypes.data_as(Levels), cols, rows, dx, depth)

    def height(self, xyz):
        u = xyz[:, 0] / self.dx
        v = xyz[:, 1] / self.depth
        cols = self.grid.columns
        rows = self.grid.rows
        if not ((u >= 0.) & (u <= cols - 1) & (v >= 0.) & (v <= rows - 1)).all():
            raise ValueError("path leaves known terrain")
        x = np.minimum(u.astype(int), cols - 2)
        y = np.minimum(v.astype(int), rows - 2)
        s = u - x
        t = v - y
        h = self.levels
        a = h[y, x].astype(np.float64)
        b = h[y, x + 1].astype(np.float64)
        c = h[y + 1, x].astype(np.float64)
        d = h[y + 1, x + 1].astype(np.float64)
        low = a + s * (b - a) + t * (c - a)
        high = d + (s - 1) * (d - c) + (t - 1) * (d - b)
        return np.where(s + t <= 1., low, high)

    def step(self, states, capacity=None):
        rows = np.ascontiguousarray(states, dtype=np.float64)
        count = len(rows)
        if rows.shape != (count, 7) or not 1 <= count <= 65536:
            raise ValueError("require one to 65536 paths")
        slots = count * 2 + 32 if capacity is None else capacity
        if not 0 <= slots <= 1048576:
            raise ValueError("event capacity")
        result = np.empty((count, 12))
        events = np.empty((slots, 14))
        code = self.api.zen_spark_step(self.grid, pointer(rows), count, pointer(result), pointer(events), slots)
        if code < 0:
            raise ArithmeticError(f"terrain motion refused: {code}")
        if int(result[:, 9].sum()) != code:
            raise ArithmeticError("incomplete event stream")
        return result, events[:code]


def project(points, velocity, dt):
    # 演示镜头：1920×1080，焦距 840 px，观察点 (4.5, -7, 0)，沿纵深轴观察。
    near = points[:, 1] + 7.
    if np.any(near <= .01):
        raise ValueError("near plane")
    displacement = points[:, (0, 2)] - (4.5, 0.)
    ratio = displacement / near[:, None]
    center = ratio * (840., -840.) + (960., 540.)
    slope = velocity[:, (0, 2)] - ratio * velocity[:, 1, None]
    screen = slope * (840., -840.) / near[:, None]
    speed = np.linalg.norm(screen, axis=1)
    direction = np.zeros_like(screen)
    direction[:, 0] = 1.
    np.divide(screen, speed[:, None], out=direction, where=speed[:, None] > 0.)
    length = np.maximum(.75, .95 * speed * dt)
    side = direction[:, ::-1] * (.375, -.375)
    along = direction * (.5 * length[:, None])
    quad = np.stack((center - along - side, center + along - side, center + along + side, center - along + side))
    return dict(spark_pixels=quad.transpose(1, 0, 2), spark_velocity=screen, spark_length=length)


def micros(events, kinds, dt):
    ids = events[:, 0].astype(int)
    incoming = events[:, 8:11]
    outgoing = events[:, 11:14]
    lost = np.sum(incoming ** 2 - outgoing ** 2, axis=1)
    # 只从明显接触的电火星分出一次，二次粒子无递归。它的等质量动能不超过主接触损失的四分之一。
    chosen = (kinds[ids] == 2) & (lost > .16)
    result = np.empty((int(chosen.sum()), 7))
    result[:, :3] = events[chosen, 2:5]
    direction = events[chosen, 5:8] + .25 * outgoing[chosen]
    lengths = np.linalg.norm(direction, axis=1)
    result[:, 3:6] = direction * (.5 * np.sqrt(lost[chosen]) / lengths)[:, None]
    result[:, 6] = dt - events[chosen, 1]
    return result


class GroundParticles:
    def __init__(self, source, library, origin, seed):
        heights, dx, depth, self.digest = grid_data(source)
        self.native = api(library)
        self.terrain = Terrain(self.native, heights, dx, depth)
        self.anchor = np.array((origin[0], origin[1], 0.), dtype=np.float64)
        self.anchor[2] = self.terrain.height(self.anchor[None, :])[0] + 1.1
        if not 0 <= seed < 2 ** 32:
            raise ValueError("seed outside the unsigned 32-bit range")
        self.seed = seed
        self.frame = None
        self.views = 0
        self.rendered = 0
        self.secondary = np.empty((0, 7))
        self.secondary_age = np.empty(0)
        self.stats = dict(primary=0, sparks=0, born=0, secondary=0, paths=0, triangles=0, adjustment=0.)

    def flow(self, position, t):
        source = np.ascontiguousarray(position, dtype=np.float64)
        if source.shape != (len(source), 3) or not 1 <= len(source) <= 65536:
            raise ValueError("flow array")
        u = np.empty_like(source)
        status = self.native.zen_spark_flow(pointer(source), pointer(u), len(source), self.seed, t)
        if status != 1:
            raise ValueError("flow input")
        return u

    def divergence(self, position, t):
        residual = np.zeros(len(position))
        for axis, delta in enumerate(np.eye(3) * PITCH):
            value = self.flow(position + delta, t) - self.flow(position - delta, t)
            residual += value[:, axis] / (2. * PITCH)
        return residual

    def spawn(self, positions, kinds):
        xyz = positions + self.anchor
        xyz[:, 0] += 3. * kinds
        sigma = np.abs(positions[:, 2] - np.choose(kinds, [-.94, -.91, .97, -.94]))
        clearance = np.where(kinds == 2, 1.25, .08) + sigma
        positions[:, 2] = self.terrain.height(xyz) + clearance - self.anchor[2]

    def integrate(self, rows, category):
        result, events = self.terrain.step(rows)
        self.stats[category] += len(events)
        self.stats["paths"] += len(rows)
        self.stats["triangles"] += int(result[:, 10].sum())
        self.stats["adjustment"] = max(self.stats["adjustment"], float(result[:, 11].max()))
        return result, events

    def descendants(self, births, dt):
        alive = self.secondary_age + dt < .08
        carry = self.secondary[alive].copy()
        carry[:, 6] = dt
        combined = np.concatenate((carry, births))
        elapsed = np.concatenate((self.secondary_age[alive] + dt, births[:, 6]))
        moving = combined[:, 6] > 0.
        if moving.any():
            paths = combined[moving].copy()
            paths[:, 5] -= 9.81 * paths[:, 6]
            advanced, _ = self.integrate(paths, "secondary")
            combined[moving, :6] = advanced[:, :6]
        self.stats["born"] += len(births)
        self.secondary = combined
        self.secondary_age = elapsed

    def advance(self, sim, dt):
        world = sim.pos + self.anchor
        world[:, 0] += sim.sites[sim.kind]
        paths = np.column_stack((world, sim.vel, np.full(sim.n, dt)))
        result, hits = self.integrate(paths, "primary")
        self.stats["sparks"] += int((sim.kind[hits[:, 0].astype(int)] == 2).sum())
        self.descendants(micros(hits, sim.kind, dt), dt)
        sim.pos = result[:, :3] - self.anchor
        sim.pos[:, 0] -= sim.sites[sim.kind]
        sim.vel = result[:, 3:6].copy()

    def display(self, sim, dt):
        chosen = sim.kind == 2
        positions = sim.pos[chosen].copy()
        positions[:, 0] += sim.sites[sim.kind[chosen]]
        all_points = np.concatenate((positions, self.secondary[:, :3] - self.anchor))
        velocities = np.concatenate((sim.vel[chosen], self.secondary[:, 3:6]))
        result = project(all_points, velocities, dt)
        result.update(spark_positions=all_points, spark_motions=velocities, spark_primary=int(chosen.sum()))
        return result

    def present(self, sim, dt):
        self.frame = self.display(sim, dt)
        self.views += 1
        self.rendered += len(self.frame["spark_pixels"])

    def report(self):
        return dict(
            map_sha256=self.digest, anchor=self.anchor.tolist(), curl_pitch=PITCH,
            restitution=.48, friction=.25, contacts=self.stats, views=self.views, quads=self.rendered,
            game_session=False,
        )
