# 【模块职责】用独立投影公式和区间二分验证双体连续运动，不以生产 GJK 或复用的运动生成器充当判据。
# 【上游入口与下游输出】编译主房间和桥后运行，逐种子保留时间、误差、负对照和独立进程摘要。
# 【线程模型与不变量】每次遍历固定一万种子，计时仅包围 C ABI；分离、未裁决、初始重叠都单独核实。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增对照不能移除仅旋转穿越和端点离散必漏的两类场景。
import argparse
from collections import Counter
import ctypes as ct
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import random
import sys
import time

from verify import ENGINE, FLAGS, ROOT, STRICT, TESTS, distribution, invoke, provenance, sha, windows, write

sys.path.insert(0, str(TESTS.parent))
from zenith_physics import bind
from zenith_physics_sweep import Result, configure, prepare


STEP = 1 / 120


def box(extent):
    return [list(point) for point in itertools.product(*((-d, d) for d in extent))]


def scaled(axis, scale):
    return [v * scale for v in axis]


def rotation(rng):
    raw = [rng.gauss(0., 1.) for _ in range(4)]
    w, x, y, z = scaled(raw, 1 / math.hypot(*raw))
    normal = [1 - 2 * (y * y + z * z), 2 * (x * y + z * w), 2 * (x * z - y * w)]
    third = [2 * (x * z + y * w), 2 * (y * z - x * w), 1 - 2 * (x * x + y * y)]
    return [w, x, y, z], normal, third


def tilted(frame, theta):
    w, x, y, z = frame
    a, b = math.cos(theta / 2), math.sin(theta / 2)
    return [a * w - b * z, a * x + b * y, a * y - b * x, a * z + b * w]


# 沿板面法向求精确间距。两中心在法向轴上，较小物体的所有垂直投影均落在大面内部；
# 旋转的长方体在法向的支撑距离由前两条半轴投影的绝对值之和给出。
def generate(seed, only_turn=False):
    rng = random.Random(seed)
    frame, normal, third = rotation(rng)
    angular = rng.uniform(-45., 45.)
    tilt = rng.uniform(-1.4, 1.4)
    delta = rng.uniform(-.4, .4)
    a, b, c = (rng.uniform(.002, .06) for _ in range(3))
    wall = rng.uniform(.0001, .005)
    skin = rng.uniform(0., .0001) if seed % 2 else 0.
    offset = rng.uniform(.18, 1.84)
    left_speed = 300.
    right_speed = rng.uniform(-42., 42.)
    if only_turn:
        a, b, c = .03125, .25, .025
        tilt = .02
        delta = 1.25
        left_speed = right_speed = angular = 0.
        offset = rng.uniform(.075, .222)

    def gap(t):
        angle = tilt + delta * t
        support = a * abs(math.cos(angle)) + b * abs(math.sin(angle))
        return offset - (left_speed - right_speed) * STEP * t - support - wall - skin

    if not gap(0.) > 0. > gap(1.):
        raise RuntimeError("invalid analytic bracket")
    start, stop = 0., 1.
    for _ in range(56):
        mid = (start + stop) * .5
        if gap(mid) > 0:
            start = mid
        else:
            stop = mid
    along = scaled(normal, -offset)
    margin = scaled(third, rng.uniform(-.15, .15))
    center = [u + v for u, v in zip(along, margin)]
    left = dict(
        vertices=box([a, b, c]), center=center, velocity=scaled(normal, left_speed),
        rotation=tilted(frame, tilt), angular=scaled(third, delta / STEP),
    )
    right = dict(
        vertices=box([wall, .55, .65]), center=[0, 0, 0], velocity=scaled(normal, right_speed),
        rotation=frame, angular=scaled(normal, angular),
    )
    separated = dict(left, center=[u + 1.25 * v for u, v in zip(left["center"], third)])
    end_gap = abs(offset - (left_speed - right_speed) * STEP) - math.hypot(a, b, c) - wall - skin
    return dict(left=left, right=right, seconds=STEP, skin=skin), separated, stop, end_gap


def api(path):
    lib = bind(path).library
    configure(lib)
    lib.kpu_wall.argtypes = [ct.c_float, ct.c_float, ct.c_float, ct.POINTER(ct.c_float)]
    lib.kpu_wall.restype = ct.c_int
    return lib


def evaluate(lib, seed, only_turn):
    pair, separated, expected, end = generate(seed, only_turn)
    a, b, far = prepare(pair["left"]), prepare(pair["right"]), prepare(separated)
    skin = pair["skin"]
    out, other = Result(), Result()
    hit = lib.kpu_hull_sweep(a, b, STEP, skin, out)
    away = lib.kpu_hull_sweep(far, b, STEP, skin, other)
    mirror = Result()
    swapped = lib.kpu_hull_sweep(b, a, STEP, skin, mirror)
    error = abs(out.fraction - expected)
    symmetry = abs(mirror.fraction - out.fraction)
    checks = (
        (hit == 1 and away == 0 and swapped == 1, "unexpected status"),
        (error <= 1.e-9 and symmetry <= 1.e-9 and 0 < out.fraction < 1, "bad time"),
        (out.lower <= skin + 1.e-10 and out.upper <= skin + 1.e-10, "bad bounds"),
        (abs(math.hypot(*out.normal) - 1) <= 1.e-8, "bad normal"),
        (end > 0. or only_turn, "discrete control did not miss"),
    )
    label = next((reason for valid, reason in checks if not valid), "ok")
    return dict(
        seed=seed, hit=hit, away=away, swapped=swapped, reason=label, error=error,
        fraction=out.fraction, expected=expected, symmetry=symmetry, lower=out.lower, upper=out.upper,
        skin=skin, advances=out.advances, gjk=out.gjk, discrete_clear=end > 0.,
    )


def validate(lib, output, count, only_turn):
    rows = [evaluate(lib, seed, only_turn) for seed in range(1, count + 1)]
    failures = [row for row in rows if row["reason"] != "ok"]
    filename = "turn.json" if only_turn else "translate.json"
    write(output / filename, rows)
    summary = dict(
        count=count, failures=len(failures), reasons=Counter(row["reason"] for row in rows),
        rejected=failures[:3], discrete_misses=sum(row["discrete_clear"] for row in rows),
        max_error=max(row["error"] for row in rows), max_steps=max(row["advances"] for row in rows),
        max_gjk=max(row["gjk"] for row in rows), max_symmetry=max(row["symmetry"] for row in rows),
        sha256=sha(output / filename),
    )
    print(filename, json.dumps(summary), flush=True)
    return summary


def controls(lib):
    pair, _, _, _ = generate(351)
    a, b = prepare(pair["left"]), prepare(pair["right"])
    out = Result()
    evidence = []

    def assert_status(label, actual, expected):
        if actual != expected:
            raise RuntimeError(label + " status " + str(actual))
        evidence.append(dict(name=label, status=actual))

    assert_status("overlap", lib.kpu_hull_sweep(a, a, STEP, 0., out), 1)
    if out.fraction != 0.:
        raise RuntimeError("overlap time")
    assert_status("empty", lib.kpu_hull_sweep(None, b, STEP, 0., out), -2)
    assert_status("negative_skin", lib.kpu_hull_sweep(a, b, STEP, -.1, out), -2)
    assert_status("nan_time", lib.kpu_hull_sweep(a, b, math.nan, 0., out), -2)
    a.rotation[1] = math.nan
    assert_status("nan_rotation", lib.kpu_hull_sweep(a, b, STEP, 0., out), -2)
    a = prepare(pair["left"])
    a.xyz[0] = math.inf
    assert_status("inf_vertex", lib.kpu_hull_sweep(a, b, STEP, 0., out), -2)
    a.count = 257
    assert_status("large_hull", lib.kpu_hull_sweep(a, b, STEP, 0., out), -2)
    return evidence


def wall(lib):
    worst = 0.
    for seed in range(1, 10001):
        draw = random.Random(seed)
        radius = draw.uniform(.001, .15)
        sign = 1. if seed % 2 else -1.
        start = -sign * draw.uniform(.25, 2.25)
        pos = ct.c_float()
        if lib.kpu_wall(start, sign * 300., radius, pos) != 1:
            raise RuntimeError(f"legacy query missed seed {seed}")
        error = -sign * pos.value - radius - .025
        if not 0. <= error < 1.1e-6:
            raise RuntimeError("legacy contact gap")
        worst = max(worst, error)
    return dict(count=10000, worst_gap=worst)


def bench(lib):
    run = hashlib.sha256()
    elapsed = []
    for seed in range(1, 1001):
        pair, _, _, _ = generate(seed)
        left, right = prepare(pair["left"]), prepare(pair["right"])
        out = Result()
        skin = pair["skin"]
        start = time.perf_counter_ns()
        hit = lib.kpu_hull_sweep(left, right, STEP, skin, out)
        elapsed.append(time.perf_counter_ns() - start)
        if hit != 1:
            raise RuntimeError("benchmark missed contact")
        run.update(bytes(out))
    ranked = sorted(elapsed)
    p = {str(n): ranked[(n * len(elapsed) - 1) // 100] for n in (50, 95, 99, 100)}
    print(json.dumps(dict(pid=os.getpid(), samples_ns=elapsed, percentiles_ns=p, sha256=run.hexdigest())))


def room(output):
    target = output / "room"
    command = [
        "g++", *FLAGS, *STRICT, "-I", ENGINE, TESTS / "sweep_room.cpp",
        "-L", output, "-lkritika_physics_next", "-Wl,-rpath,$ORIGIN", "-o", target,
    ]
    invoke(output, command, "room-build")
    return json.loads(invoke(output, [target], "room"))


def run_cli(output, library):
    path = output / "input.json"
    sample, _, expected, _ = generate(281)
    write(path, sample)
    args = [sys.executable, "-B", ROOT / "tools" / "zenith_physics.py", "sweep"]
    result = json.loads(invoke(output, [*args, "--input", path, "--library", library], "cli"))
    if not result["contact"] or abs(result["fraction"] - expected) > 1.e-9:
        raise RuntimeError("CLI disagrees with analytic roots")
    return result


def verify(output):
    output.mkdir(parents=True)
    (output / "tmp").mkdir()
    os.environ.update(TMPDIR=str(output / "tmp"), PYTHONDONTWRITEBYTECODE="1")
    sources = provenance()
    invoke(output, ["make", "-C", ENGINE, "-j1", f"OUT={output}", "ultra"], "native")
    library = output / "libkritika_physics_next.so"
    lib = api(library)
    result = dict(
        library_sha256=sha(library), sources=sources, controls=controls(lib), room=room(output),
        wall=wall(lib), cli=run_cli(output, library),
    )
    for label, only_turn in (("translate", False), ("turn", True)):
        result[label] = validate(lib, output, 10000, only_turn)
    args = [sys.executable, "-B", Path(__file__).resolve(), "--bench", library]
    runs = [json.loads(invoke(output, args, f"cold-{i}")) for i in range(3)]
    write(output / "timings.json", {"sweep": runs})
    result["timings_ns"] = distribution(runs)
    result["windows"] = windows(output)
    if sources != provenance():
        raise RuntimeError("source changed during run")
    result["exit"] = int(any(result[k]["failures"] for k in ("translate", "turn")))
    write(output / "receipt.json", result)
    print(json.dumps({k: result[k] for k in ("timings_ns", "room", "exit")}))
    return result["exit"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--bench", type=Path)
    choice.add_argument("--output", type=Path)
    options = parser.parse_args()
    if options.bench:
        bench(api(options.bench))
    else:
        raise SystemExit(verify(options.output.resolve()))
