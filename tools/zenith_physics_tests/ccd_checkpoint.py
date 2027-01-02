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
import sys
import time

TOOLS = Path(__file__).resolve().parents[1]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from zenith_physics import bind
from zenith_physics_sweep import Result, configure, prepare


DT = 1 / 120
MAX_COUNT = 10_000
HEADER = struct.Struct("<8sIII32s")
RAW = struct.Struct("<Qbb2xII14d")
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
    miss_out = Result()
    gap = (300 - wall_speed) * DT
    expected = (distance - radius - half) / gap
    post = gap - distance - radius - half
    status = library.kpu_hull_sweep(prepare(shot), prepare(wall), DT, 0, out)
    miss = library.kpu_hull_sweep(prepare(far), prepare(wall), DT, 0, miss_out)
    return RAW.pack(
        seed, status, miss, out.advances, out.gjk, expected, post,
        out.fraction, out.lower, out.upper, math.hypot(*out.normal), out.normal[0],
        out.normal[1], out.normal[2], out.point[0], out.point[1], out.point[2],
        miss_out.lower, miss_out.fraction,
    )


def blast(library, path, count, run, challenge):
    with path.open("xb") as stream:
        stream.write(HEADER.pack(b"KPCCD252", count, run, 2, challenge))
        for s in range(count):
            domain = int.from_bytes(challenge[:7], "little")
            seed = domain + 1 + run * 1_000_003 + s
            for kind in KINDS:
                stream.write(collect(library, seed, kind))


def _dot3(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _perp_dist(point, center, axis):
    rel = (point[0] - center[0], point[1] - center[1], point[2] - center[2])
    axial = _dot3(rel, axis)
    return math.hypot(rel[0] - axial * axis[0], rel[1] - axial * axis[1], rel[2] - axial * axis[2])


def _check_contact_point(kind, frac, point, geom):
    _frame, along, side, radius, half, distance, wall_speed, wall_side, shift, _spin = geom
    plane_pos = _dot3(point, along)
    expected_plane = wall_speed * DT * frac - half
    if abs(plane_pos - expected_plane) > 1e-6:
        return f"plane_pos={plane_pos} expected={expected_plane} diff={abs(plane_pos - expected_plane)}"
    shot_center = vector(along, -distance + 300.0 * DT * frac, side, shift)
    shot_perp = _perp_dist(point, shot_center, along)
    shot_limit = (radius * math.sqrt(2.0) if kind == "projectile" else math.hypot(0.64, radius)) + 1e-5
    if shot_perp > shot_limit:
        return f"shot_perp={shot_perp} limit={shot_limit}"
    wall_center = vector(along, wall_speed * DT * frac, side, wall_side * DT * frac)
    wall_perp = _perp_dist(point, wall_center, along)
    wall_limit = 1.5 * math.sqrt(2.0) + 1e-5
    if wall_perp > wall_limit:
        return f"wall_perp={wall_perp} limit={wall_limit}"
    return None


def check_record(raw_bytes, index):
    (seed, status, miss, _adv, _gjk, expected, post, frac, lower, upper, nlen,
     nx, ny, nz, px, py, pz, miss_lower, miss_frac) = RAW.unpack(raw_bytes)
    kind = KINDS[index % len(KINDS)]
    vals = (expected, post, frac, lower, upper, nlen, nx, ny, nz, px, py, pz, miss_lower, miss_frac)
    if not all(math.isfinite(v) for v in vals):
        return seed, kind, "nonfinite", f"values={vals}"
    if status != 1:
        return seed, kind, "bad_status", f"status={status} expected=1"
    if miss != 0:
        return seed, kind, "bad_miss", f"miss={miss} expected=0"
    if not (miss_lower > 0.0 and miss_frac == 1.0):
        return seed, kind, "bad_miss_bounds", f"miss_lower={miss_lower} miss_fraction={miss_frac}"
    if not (0.0 <= frac <= 1.0 and 0.0 <= lower <= upper <= 1e-9):
        return seed, kind, "bad_bounds", f"fraction={frac} lower={lower} upper={upper}"
    if abs(frac - expected) > 1e-9:
        return seed, kind, "bad_fraction", f"fraction={frac} expected={expected} diff={abs(frac - expected)}"
    vec_nlen = math.hypot(nx, ny, nz)
    norm_err = max(abs(nlen - 1.0), abs(vec_nlen - 1.0))
    if norm_err > 1e-12:
        return seed, kind, "bad_normal", f"normal_len={nlen} vec_len={vec_nlen} diff={norm_err}"
    geom = calculate(seed, kind)
    along = geom[1]
    ndot = -_dot3((nx, ny, nz), along)
    if ndot < 1.0 - 1e-9:
        return seed, kind, "bad_normal_dir", f"dot={ndot} normal=({nx}, {ny}, {nz})"
    point_err = _check_contact_point(kind, frac, (px, py, pz), geom)
    if point_err is not None:
        return seed, kind, "bad_point", point_err
    return seed, kind, None, (abs(frac - expected), norm_err)


def verify_checkpoint_file(path):
    data = path.read_bytes()
    if len(data) < HEADER.size:
        raise ValueError("checkpoint file shorter than header")
    magic, count, _run, kinds_count, _challenge = HEADER.unpack_from(data, 0)
    if magic != b"KPCCD252" or kinds_count != len(KINDS):
        raise ValueError(f"invalid checkpoint header: magic={magic!r} kinds={kinds_count}")
    if count <= 0 or count > MAX_COUNT:
        raise ValueError(f"invalid checkpoint count: {count}")
    expected_records = count * kinds_count
    expected_bytes = HEADER.size + expected_records * RAW.size
    if len(data) != expected_bytes:
        raise ValueError(f"checkpoint length mismatch: {len(data)} != {expected_bytes}")
    counts = dict(
        bad_status=0, bad_miss=0, bad_miss_bounds=0, bad_bounds=0,
        bad_fraction=0, bad_normal=0, bad_normal_dir=0, bad_point=0, nonfinite=0,
    )
    max_frac_err = 0.0
    max_norm_err = 0.0
    first_failure = None
    for idx in range(expected_records):
        offset = HEADER.size + idx * RAW.size
        seed, kind, reason, detail = check_record(data[offset:offset + RAW.size], idx)
        if reason is not None:
            counts[reason] += 1
            if first_failure is None:
                first_failure = f"seed={seed} kind={kind} reason={reason} {detail}"
        else:
            max_frac_err = max(max_frac_err, detail[0])
            max_norm_err = max(max_norm_err, detail[1])
    summary = dict(
        records=expected_records,
        bad_status=counts["bad_status"],
        bad_miss=counts["bad_miss"],
        bad_bounds=counts["bad_bounds"],
        bad_fraction=counts["bad_fraction"],
        bad_normal=counts["bad_normal"],
        nonfinite=counts["nonfinite"],
        max_fraction_error=max_frac_err,
        max_normal_error=max_norm_err,
        bad_normal_dir=counts["bad_normal_dir"],
        bad_point=counts["bad_point"],
        bad_miss_bounds=counts["bad_miss_bounds"],
    )
    if first_failure is not None:
        print(f"CCD checkpoint assertion failed: {first_failure}", file=sys.stderr)
        return False, summary
    return True, summary


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("library", type=Path, nargs="?")
    cli.add_argument("out", type=Path, nargs="?")
    cli.add_argument("run", type=int, nargs="?")
    cli.add_argument("challenge", nargs="?")
    cli.add_argument("--count", type=int, default=MAX_COUNT)
    cli.add_argument("--verify", action="store_true", help="verify invariants on all generated records")
    cli.add_argument("--verify-file", type=Path, help="verify an existing checkpoint binary file")
    args = cli.parse_args()
    if args.verify_file is not None:
        ok, summary = verify_checkpoint_file(args.verify_file)
        print(json.dumps(dict(verified=ok, **summary)))
        raise SystemExit(0 if ok else 1)
    if any(v is None for v in (args.library, args.out, args.run, args.challenge)):
        cli.error("library, out, run, and challenge are required unless --verify-file is given")
    if not 0 < args.count <= MAX_COUNT or not 0 <= args.run < 10:
        cli.error("out of fixed domain")
    if not re.fullmatch(r"[0-9a-f]{64}", args.challenge):
        cli.error("require a current 32-byte build challenge")
    challenge = bytes.fromhex(args.challenge)
    loaded = bind(args.library)
    configure(loaded.library)
    start = time.monotonic_ns()
    blast(loaded.library, args.out, args.count, args.run, challenge)
    receipt = dict(startNs=start, endNs=time.monotonic_ns(), pid=os.getpid(),
                   sha256=sha256(args.out.read_bytes()).hexdigest(), challenge=args.challenge)
    if args.verify:
        ok, summary = verify_checkpoint_file(args.out)
        receipt["verification"] = summary
        print(json.dumps(receipt))
        if not ok:
            raise SystemExit(1)
        return
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
