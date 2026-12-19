"""【模块职责】从生产凸块 ABI 采集高速投射物与冲刺碰薄壁的原始时刻。
【上游入口与下游输出】已冷编的 Linux 本地 .so，与可独立复算的逐次二进制。
【线程模型与不变量】两个运动凸体按 SI 单位输入，逐次新建查询状态，无共享房间写入。
【安全修改指南】使用原创规则几何；不改真实游戏的速度、客户端协议或截图。
"""
import argparse
from hashlib import sha256
import itertools
import json
import math
import os
from pathlib import Path
import random
import re
import struct
import time

from zenith_physics import bind
from zenith_physics_sweep import Result, configure, prepare


DT = 1 / 120
HEADER = struct.Struct("<8sIII32s")
RAW = struct.Struct("<Qbb2xII7d")
KINDS = ("projectile", "dash")


def calculate(seed, kind):
    rng = random.Random(seed)
    q = [rng.uniform(-1, 1) for _ in range(4)]
    w, x, y, z = [v / math.hypot(*q) for v in q]
    frame = [w, x, y, z]
    along = [1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y)]
    side = [2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)]
    radius = rng.uniform(.12, .3) if kind == "dash" else rng.uniform(.004, .045)
    half = rng.uniform(.0002, .003)
    distance = rng.uniform(.6, 1.70)
    wall_speed = rng.uniform(-28, 28)
    wall_side = rng.uniform(-15, 15)
    shift = rng.uniform(-.17, .17)
    spin = rng.uniform(-28, 28)
    return frame, along, side, radius, half, distance, wall_speed, wall_side, shift, spin


def vertex(radius, height, angle):
    return [radius * math.cos(angle), height, radius * math.sin(angle)]


def points(r, kind):
    rings = ((-.64, 0), (-.55, r * .7071067811865476), (-.42, r), (.42, r),
             (.55, r * .7071067811865476), (.64, 0))
    if kind == "projectile":
        return [list(vertex) for vertex in itertools.product((-r, r), repeat=3)]
    angles = [index * math.pi / 8 for index in range(16)]
    hull = []
    for height, ring_radius in rings:
        for angle in angles:
            hull.append(vertex(ring_radius, height, angle))
    return hull


def vector(a, x, b, y):
    return [x * u + y * v for u, v in zip(a, b, strict=True)]


def collect(library, seed, kind):
    frame, along, side, radius, half, distance, wall_speed, wall_side, shift, spin = calculate(seed, kind)
    shape = points(radius, kind)
    shot = dict(vertices=shape, center=vector(along, -distance, side, shift),
                velocity=vector(along, 300, side, 0), rotation=frame)
    wall_points = [list(vertex) for vertex in itertools.product((-half, half), (-1.5, 1.5), (-1.5, 1.5))]
    wall = dict(vertices=wall_points,
                center=[0, 0, 0], rotation=frame, velocity=vector(along, wall_speed, side, wall_side),
                angular=vector(along, spin, side, 0))
    far = dict(shot, center=vector(along, -distance, side, 5))
    out = Result()
    gap = (300 - wall_speed) * DT
    expected = (distance - radius - half) / gap
    post = gap - distance - radius - half
    status = library.kpu_hull_sweep(prepare(shot), prepare(wall), DT, 0, out)
    miss = library.kpu_hull_sweep(prepare(far), prepare(wall), DT, 0, Result())
    return RAW.pack(seed, status, miss, out.advances, out.gjk, expected, post,
                    out.fraction, out.lower, out.upper, math.hypot(*out.normal), out.normal[0])


def blast(library, path, count, run, challenge):
    with path.open("xb") as stream:
        stream.write(HEADER.pack(b"KPCCD252", count, run, 2, challenge))
        for s in range(count):
            domain = int.from_bytes(challenge[:7], "little")
            seed = domain + 1 + run * 1_000_003 + s
            for kind in KINDS:
                stream.write(collect(library, seed, kind))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("library", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("run", type=int)
    cli.add_argument("challenge")
    cli.add_argument("--count", type=int, default=10_000)
    args = cli.parse_args()
    if not 0 < args.count <= 10_000 or not 0 <= args.run < 10:
        cli.error("out of fixed domain")
    if not re.fullmatch(r"[0-9a-f]{64}", args.challenge):
        cli.error("require a current 32-byte build challenge")
    challenge = bytes.fromhex(args.challenge)
    loaded = bind(args.library)
    configure(loaded.library)
    start = time.monotonic_ns()
    blast(loaded.library, args.out, args.count, args.run, challenge)
    print(json.dumps(dict(startNs=start, endNs=time.monotonic_ns(), pid=os.getpid(),
                          sha256=sha256(args.out.read_bytes()).hexdigest(), challenge=args.challenge)))


if __name__ == "__main__":
    main()
