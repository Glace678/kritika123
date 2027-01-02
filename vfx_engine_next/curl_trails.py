#!/usr/bin/env python3
# 【模块职责】离线特效粒子推进、显示轨迹、可选原生等弧长标架与地形碰撞。
# 【上游入口与下游输出】离线命令生成显示数组；明确提供自有物理库时切到 240/480 Hz 丝带。
# 【线程模型与不变量】单进程粒子状态按种子复算；未选原生后端时保留原始步频和显示格式。
# 【安全修改指南（供人类与轻量 AI 阅读）】调整轨迹后同时检验原版默认输出，以及显式原生模式的双边顶点。
"""Offline CPU simulation, Y-depth / Z-up. Optional native CPU kernels; no client hook."""

from contextlib import nullcontext
from pathlib import Path
import argparse
import hashlib
import json
import numpy as np

NAMES = ("water", "ice", "electric", "fire")
HZ = 144


class CurlField:
    """Incompressible flow: analytic curl of a sum of vector potentials."""

    def __init__(self, seed, modes=11):
        rng = np.random.default_rng(seed)
        k = rng.normal(size=(modes, 3))
        k /= np.linalg.norm(k, axis=1)[:, None]
        self.k = k * np.geomspace(2.7, 13.7, modes)[:, None]
        self.omega = rng.uniform(-3, 3, size=modes)
        self.phase = rng.uniform(-np.pi, np.pi, size=modes)
        self.spin = np.cross(self.k, rng.normal(size=(modes, 3)))
        self.spin *= (0.63 / np.linalg.norm(self.k, axis=1) ** 1.5)[:, None]

    def flow(self, pos, t):
        return np.cos(pos @ self.k.T + (self.phase + t * self.omega)) @ self.spin

    def divergence(self, pos, t, eps=1e-5):
        return sum(
            (self.flow(pos + d, t)[:, i] - self.flow(pos - d, t)[:, i]) / (2 * eps)
            for i, d in enumerate(np.eye(3) * eps)
        )


def lightning(seed, depth=6):
    rng = np.random.default_rng(seed)

    def split(a, b, n):
        if n == 0:
            return [a]
        scale = np.linalg.norm(b - a)
        offset = rng.normal(size=3) * np.array([0.20, 0.05, 0.035]) * scale
        midpoint = 0.5 * (a + b) + offset
        return split(a, midpoint, n - 1) + split(midpoint, b, n - 1)

    def bolt(a, b, n):
        return np.array(split(a, b, n) + [b])

    main = bolt(np.array([0.12, -0.15, 1.3]), np.array([-0.05, -0.19, -0.96]), depth)
    paths = [main]
    for i in range(8, 2**depth - 4, 6):
        a = main[i]
        b = a + [(-1) ** (i // 6) * rng.uniform(0.18, 0.50), -0.05, -rng.uniform(0.09, 0.34)]
        paths.append(bolt(a, b, 3))
    return paths


def spline(control, t):
    q = np.concatenate([control[:1], control, control[-1:]])
    x = t * (len(control) - 1)
    j = np.minimum(x.astype(int), len(control) - 2)
    f = (x - j)[:, None]
    a, b, c, d = (q[j + i] for i in range(4))
    return b + 0.5 * f * ((c - a) + f * ((2 * a - 5 * b + 4 * c - d) + f * (3 * b - 3 * c + d - a)))


def native_ribbon(control, seconds, library, rate):
    import sys

    tools = str(Path(__file__).resolve().parents[1] / "tools")
    sys.path.insert(0, tools)
    try:
        from zenith_physics import bind
        from zenith_physics_motion import trajectory
    finally:
        sys.path.pop(0)
    frames = round(seconds * rate)
    native = bind(Path(library)).library
    samples = trajectory(native, control.tolist(), [0.3, 0., 1.], rate, frames, .096)
    left = np.asarray([s.left[:] for s in samples])
    right = np.asarray([s.right[:] for s in samples])
    faces = 2 * np.arange(frames)[:, None] + np.array([0, 1, 3, 2])
    return np.stack([left, right], axis=1), faces


def ribbon(seconds=1.0, physics_library=None, trail_hz=240):
    frames = round(seconds * HZ)
    t = np.arange(frames + 1) / frames
    k = np.linspace(0, 1, 14)
    angle = np.pi * (2.58 * k - 0.94)
    control = np.column_stack(
        [0.88 * np.cos(angle), 0.46 * np.sin(angle), 1.4 * k - 0.70 + 0.18 * np.cos(angle)]
    )
    if physics_library is not None:
        return native_ribbon(control, seconds, physics_library, trail_hz)
    center = spline(control, t)
    tangent = np.gradient(center, axis=0)
    tangent /= np.linalg.norm(tangent, axis=1)[:, None]
    # Parallel transport: do not twist the ribbon when the tangent crosses the camera axis.
    up = np.zeros_like(center)
    normal = np.array([0.3, 0, 1.0])
    for i, axis in enumerate(tangent):
        normal = normal - axis * np.dot(normal, axis)
        up[i] = normal = normal / np.linalg.norm(normal)
    half = (0.003 + 0.093 * np.sin(np.pi * t) ** 0.8)[:, None]
    vertices = np.stack([center - up * half, center + up * half], axis=1)
    faces = 2 * np.arange(frames)[:, None] + np.array([0, 1, 3, 2])
    return vertices, faces


class Particles:
    def __init__(self, seed=613, count=10666, ground=None):
        self.rng = np.random.default_rng(seed)
        self.ground = ground
        self.field = CurlField(seed + 1) if ground is None else ground
        self.n = count
        self.kind = np.arange(count) % 4
        self.pos = np.empty((count, 3))
        self.vel = np.empty_like(self.pos)
        self.maxage = self.rng.uniform(0.58, 1.15, size=count)
        self.age = self.maxage * self.rng.random(count)
        self.spawn(np.ones(count, dtype=bool))
        self.sites = np.array([0.0, 3.0, 6.0, 9.0])
        self._site_offsets = self.sites[self.kind]
        self._flow_gain = np.choose(self.kind, [1.6, 0.7, 2.8, 2.9])[:, None]
        self._gravity = np.choose(self.kind, [-9.81, 0.19, -0.35, 1.25])
        self._tether = np.choose(self.kind, [1.8, 2.1, 12.0, 9.5])[:, None]
        self._drag = np.choose(self.kind, [0.11, 0.41, 0.15, 0.64])[:, None]

    def spawn(self, mask):
        kind = self.kind[mask]
        n = len(kind)
        spread = np.choose(kind, [0.09, 0.46, 0.05, 0.25])
        elev = np.choose(kind, [-0.94, -0.91, 0.97, -0.94])
        p = self.rng.normal(size=(n, 3)) * np.stack([spread, spread * 0.6, np.full(n, 0.06)], axis=1)
        p[:, 2] += elev
        v = self.rng.normal(size=(n, 3)) * [0.43, 0.30, 0.13]
        speed = self.rng.uniform(0.82, 1.20, size=n)
        v[:, 2] = speed * np.choose(kind, [5.36, 1.85, -2.35, 1.92])
        v[:, 0] += np.choose(kind, [0.48, -0.14, 0.0, 0.06])
        if self.ground is not None:
            self.ground.spawn(p, kind)
        self.pos[mask], self.vel[mask] = p, v

    def advance(self, frame):
        dt = 1 / HZ
        p = self.pos.copy()
        p[:, 0] += self._site_offsets
        flow = self.field.flow(p, frame * dt)
        accel = flow * self._flow_gain
        accel[:, 2] += self._gravity
        # Heat plume convergence, air drag and crystal falloff.
        accel[:, :2] -= self.pos[:, :2] * self._tether
        accel -= self.vel * self._drag
        self.vel += dt * accel
        if self.ground is None:
            self.pos += dt * self.vel
        else:
            self.ground.advance(self, dt)
        self.age += dt
        expired = (self.age >= self.maxage) | (abs(self.pos[:, 2]) > 1.24)
        self.age[expired] = 0
        self.spawn(expired)
        if self.ground is not None:
            self.ground.present(self, dt)


def display(out, seed, sim, vertices, faces, ground, bolts=None):
    sparks = {} if ground is None else ground.frame
    if bolts is None:
        bolts = lightning(seed)
    np.savez_compressed(
        out / "display.npz",
        positions=sim.pos,
        kinds=sim.kind,
        age=sim.age / sim.maxage,
        ribbon=vertices,
        faces=faces,
        **{"bolt%d" % i: v for i, v in enumerate(bolts)},
        **sparks,
    )


def simulate_frames(sim, seconds, motion, raster_output):
    checkpoints = {}
    clouds = []
    capture = motion or raster_output is not None
    if raster_output is not None:
        raster_output.write(np.asarray([sim.n, seconds * 60], dtype="<u4").tobytes())
    for tick in range((seconds + 1) * HZ):
        sim.advance(tick)
        if tick % HZ == HZ - 1:
            checkpoints[str(tick + 1)] = hashlib.sha256(sim.pos.astype("<f8").tobytes()).hexdigest()
        # The first simulated second warms the field. Export only the existing 60 Hz sample boundaries.
        if not capture or tick < HZ or (tick + 1) * 60 // HZ <= tick * 60 // HZ:
            continue
        if motion:
            clouds.append(sim.pos[::3].astype("<f4"))
        if raster_output is not None:
            raster_output.write(sim.pos.astype("<f4").tobytes())
    return checkpoints, clouds


def run(out, seconds, seed, motion, raster=False, physics_library=None, trail_hz=240, ground=None):
    out.mkdir(exist_ok=True, parents=True)
    sim = Particles(seed, ground=ground)
    pts = np.random.default_rng(seed).uniform(-2, 2, size=(1024, 3))
    div = float(abs(sim.field.divergence(pts, 0.8)).max())
    if div >= 1e-6:
        raise ArithmeticError("flow divergence")
    vertices, faces = ribbon(physics_library=physics_library, trail_hz=trail_hz)
    w = np.linalg.norm(np.diff(vertices, axis=1), axis=-1)
    if w.min() <= 0 or not np.isfinite(vertices).all():
        raise ArithmeticError("singular ribbon")
    output = (out / "positions.xyz32").open("wb") if raster else nullcontext(None)
    with output as raster_output:
        checkpoints, clouds = simulate_frames(sim, seconds, motion, raster_output)
    if not np.isfinite(sim.pos).all():
        raise ArithmeticError("non-finite particles")
    if clouds:
        np.save(out / "motion.npy", np.stack(clouds))
    bolts = lightning(seed)
    display(out, seed, sim, vertices, faces, ground, bolts=bolts)
    result = dict(
        engine="P9/R2 offline curl field + ballistic, plume and crystal forces",
        seed=seed,
        particles=sim.n,
        counts=dict(zip(NAMES, np.bincount(sim.kind).tolist())),
        simulationHz=HZ,
        steps=(seconds + 1) * HZ,
        divergenceMax=div,
        divergenceSites=len(pts),
        ribbonVertices=2 * len(vertices),
        ribbonQuads=len(faces),
        minWidth=float(w.min()),
        lightningLines=len(bolts),
        samples60Hz=len(clouds),
        snapshots=checkpoints,
    )
    if ground is not None:
        result.update(engine="Offline Simplex vortex + triangular terrain", terrain=ground.report())
    if physics_library is not None:
        result.update(trailHz=trail_hz, trailBackend="native_centripetal_bishop")
    (out / "vfx.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--seconds", type=int, default=4, choices=range(1, 31))
    parser.add_argument("--seed", type=int, default=613)
    parser.add_argument("--motion", action="store_true")
    parser.add_argument(
        "--raster", action="store_true", help="write full positions at 60 Hz for the offline fill meter"
    )
    parser.add_argument("--physics-library", type=Path, help="optional local C++20 physics library")
    parser.add_argument("--trail-hz", type=int, choices=(240, 480), default=240)
    parser.add_argument("--spark-library", type=Path, help="optional terrain and discrete curl backend")
    parser.add_argument("--ground-map", type=Path, help="read-only exportedmap for particle collisions")
    parser.add_argument("--spark-origin", type=float, nargs=2, metavar=("X", "DEPTH"))
    args = parser.parse_args()
    options = (args.ground_map, args.spark_library, args.spark_origin)
    emitter = None
    if any(value is not None for value in options):
        if not all(value is not None for value in options):
            parser.error("--ground-map, --spark-library and --spark-origin must be given together")
        from ground_sparks import GroundParticles

        emitter = GroundParticles(*options, args.seed + 1)
    config = (args.out, args.seconds, args.seed, args.motion, args.raster, args.physics_library, args.trail_hz)
    print(json.dumps(run(*config, ground=emitter)))
