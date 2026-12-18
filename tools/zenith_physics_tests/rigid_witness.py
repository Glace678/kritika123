# 【模块职责】在真实原生导出上复核三个不对称自由刚体的 SO(3) 长时间步进。
# 【上游入口与下游输出】接收本次 Makefile 新编出的动态库，写三进程见证及总账。
# 【线程模型与不变量】进程互相独立；不重置体动量、不固定姿态，不替代房间联线验收。
# 【安全修改指南（供人类与轻量 AI 阅读）】只加载自己刚编译的仓内动态库；不要加载交付归档中的二进制。
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys

from rotation_check import Axes, State, bind, dot, matrix

STEPS = 50_000
DT = 1.0 / 120
TRACKS = (
    ("middle-axis", (1.25, 1.75, 2.25), (0.5, 0.5, 0.5, 0.5, 0.003, 1.6, -0.01)),
    ("mixed-axis", (2.7, 2.1, 1.3), (0.5, -0.5, 0.5, -0.5, -0.65, 1.15, 0.75)),
    ("tilted-fast", (0.8, 1.1, 1.5), (0.0, -0.6, 0.0, 0.8, 1.4, 0.17, -0.88)),
)
SOURCE_FILES = (
    "engine_physics_next/Makefile", "engine_physics_next/zenith_bridge.cpp",
    "zenith/physics/rotation.hpp", "zenith/physics/vectors.hpp",
)


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def transpose(table):
    return tuple(zip(*table))


def mul(left, right):
    return tuple(tuple(dot(row, col) for col in transpose(right)) for row in left)


def orthogonality(rotation):
    square = mul(transpose(rotation), rotation)
    return math.hypot(*(value - (i == j) for i, row in enumerate(square) for j, value in enumerate(row)))


def determinant(m):
    a, b, c = m
    return a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (
        b[0] * c[1] - b[1] * c[0]
    )


def energy(momentum, inertia):
    return sum(value * value / (2 * axis) for value, axis in zip(momentum, inertia))


def variation_error(before, after, principal, momentum):
    # Since DT * |Π| / min(J) < .32 throughout, this checks the actual single-step
    # discrete Legendre equation h*hat(Π) = F Jd - Jd F^T, with F = R_old^T R_new.
    f = mul(transpose(before), after)
    j = [sum(principal) / 2 - axis for axis in principal]
    skew = [f[i][k] * j[k] - j[i] * f[k][i] for i, k in ((2, 1), (0, 2), (1, 0))]
    return math.dist(skew, [value * DT for value in momentum])


def track(advance, case):
    name, principal, initial = case
    inertia, state = Axes(*principal), State(*initial)
    previous = matrix(state)
    momentum = state[4:]
    start_world = tuple(dot(row, momentum) for row in previous)
    start_energy = energy(momentum, principal)
    peaks = dict(orthogonality=0., determinant=0., world=0., energy=0., variation=0.)
    endpoints, middle_turns, prior_sign = [], 0, math.copysign(1, momentum[1])
    for step in range(1, STEPS + 1):
        if DT * math.hypot(*momentum) / min(principal) >= .32:
            raise ArithmeticError("this witness needs a single native substep")
        if not advance(state, inertia, DT):
            raise ArithmeticError(("native rotation rejected", name, step))
        current = matrix(state)
        current_momentum = state[4:]
        world = tuple(dot(row, current_momentum) for row in current)
        measures = (
            orthogonality(current), abs(determinant(current) - 1),
            math.dist(world, start_world) / math.hypot(*start_world),
            abs(energy(current_momentum, inertia) / start_energy - 1),
            variation_error(previous, current, principal, momentum),
        )
        if not all(math.isfinite(value) for value in measures):
            raise ArithmeticError(("nonfinite rotation", name, step))
        peaks = {key: max(old, new) for (key, old), new in zip(peaks.items(), measures)}
        sign = math.copysign(1, current_momentum[1])
        middle_turns += int(prior_sign != sign)
        previous, momentum, prior_sign = current, current_momentum, sign
        if step % 5_000 == 0:
            endpoints.append({"step": step, "state": state[:], "peaks": peaks.copy()})
    if peaks["orthogonality"] >= 1e-13 or peaks["determinant"] >= 1e-13:
        raise ArithmeticError(("not SO(3)", name, peaks))
    if peaks["world"] >= 1e-12 or peaks["variation"] >= 1e-13:
        raise ArithmeticError(("not the variational update", name, peaks))
    if name == "middle-axis" and middle_turns == 0:
        raise ArithmeticError("intermediate-axis witness did not flip")
    return dict(name=name, inertia=principal, initial=initial, steps=STEPS, dt=DT,
                peaks=peaks, middle_axis_sign_changes=middle_turns, checkpoints=endpoints)


def write(path, report):
    with path.open("x", encoding="utf-8") as output:
        json.dump(report, output, sort_keys=True, allow_nan=False, indent=2)
        output.write("\n")


def child(library, target):
    advance = bind(library)
    records = [track(advance, case) for case in TRACKS]
    wrong = matrix(TRACKS[0][2])
    rejected = variation_error(wrong, wrong, TRACKS[0][1], TRACKS[0][2][4:]) >= 1e-13
    if not rejected:
        raise ArithmeticError("stationary (orthogonal but not variational) control passed")
    write(target, dict(pid=os.getpid(), binary_sha256=digest(library),
                       tracks=records, stationary_rejected=rejected))


def run(library, target):
    source_root = Path(__file__).resolve().parents[2]
    sources = {name: digest(source_root / name) for name in SOURCE_FILES}
    target.mkdir(mode=0o700)
    runs = []
    for index in range(3):
        result = target / f"process-{index + 1}.json"
        subprocess.run([sys.executable, "-B", __file__, str(library), str(result), "--worker"], check=True)
        data = json.loads(result.read_text(encoding="utf-8"))
        runs.append(dict(pid=data["pid"], sha256=digest(result), binary_sha256=data["binary_sha256"],
                         tracks=[{k: v for k, v in row.items() if k != "checkpoints"} for row in data["tracks"]]))
    binary = digest(library)
    if len({run["pid"] for run in runs}) != 3 or any(row["binary_sha256"] != binary for row in runs):
        raise ArithmeticError("process/executable consistency failed")
    if any(row["tracks"] != runs[0]["tracks"] for row in runs[1:]):
        raise ArithmeticError("numeric repeatability failed")
    write(target / "receipt.json", dict(scope="native discrete rigid body export; no Java or live scene claim",
                                        sources=sources, binary_sha256=binary, runs=runs))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--worker", action="store_true")
    args = parser.parse_args()
    if args.worker:
        child(args.library.resolve(strict=True), args.output.resolve())
    else:
        run(args.library.resolve(strict=True), args.output.resolve())
