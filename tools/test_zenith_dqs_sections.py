"""【模块职责】穿过 Linux 工坊 HTTP 路由测 150° 刚性 DQS 的实际横截面。
【上游入口与下游输出】自有三种解析管体与骨骼；输出未经聚合的归一化顶点和独立复算。
【线程模型与不变量】只启回环诊断工坊；不读真实资产，不写原仓。
【安全修改指南】不可把工坊 CPU 几何写成游戏 D3D9 蒙皮、原角色表现或整条 GV 签收。
"""
from argparse import ArgumentParser
from hashlib import sha256
import json
import math
import os
from pathlib import Path

import numpy as np

from test_zenith_workshop_shutter import request, workshop
from zenith.mesh.native import Surface
from zenith.mesh.rig import Motion
from zenith_motion_view import SESSIONS, open_session


ANGLE = math.radians(150.)
N = 96
STATIONS = (0., .125, .25, .5, .75, .875, 1.)
SHIFT = np.array((.7, -1.1, .4))
JOINTS = {
    "wrist": (0, (2., -1., 4.), (.16, .14)),
    "shoulder": (1, (-5., 3., 2.), (.52, .34)),
    "hip": (2, (3., 5., -4.), (.64, .40)),
}


def tube(name):
    axis, origin, radii = JOINTS[name]
    radial = np.eye(3)[[(axis + 1) % 3, (axis + 2) % 3]]
    tangent = np.eye(3)[axis]
    angles = np.arange(N) * (2. * math.pi / N)
    uv = np.column_stack((np.cos(angles), np.sin(angles)))
    center = np.asarray(origin) + np.asarray(STATIONS)[:, None] * tangent
    taper = np.linspace(*radii, len(STATIONS))
    offsets = taper[:, None, None] * (uv @ radial)
    points = (center[:, None, :] + offsets).reshape((-1, 3))
    directions = np.tile(uv @ radial, (len(STATIONS), 1))
    weights = np.repeat(STATIONS, N)
    texture = np.column_stack((np.tile(np.arange(N) / N, len(STATIONS)), weights))
    return points, directions, texture, taper, radial


def faces():
    triangles = []
    for layer in range(len(STATIONS) - 1):
        for i in range(N):
            left = layer * N + i
            right = layer * N + (i + 1) % N
            triangles.extend(((left, right, left + N), (right, right + N, left + N)))
    return np.asarray(triangles)


def palette(orientation, origin):
    transforms = np.repeat(np.eye(4)[None, None, :, :], 3, axis=0)
    transforms = np.repeat(transforms, 2, axis=1)
    transforms[1:, :, :3, 3] = SHIFT
    for frame in (1, 2):
        transforms[frame, 1, :3, :3] = orientation
        transforms[frame, 1, :3, 3] += origin - orientation @ origin
    transforms[2, 1, :3, 0] *= 1.04
    return transforms


def own_motion(name):
    points, directions, texture, _, radial = tube(name)
    axis, origin, _ = JOINTS[name]
    basis = np.eye(3)[axis]
    orientation = np.outer(basis, basis)
    for i in range(2):
        orientation += math.cos(ANGLE) * np.outer(radial[i], radial[i])
    skew = np.outer(radial[1], radial[0]) - np.outer(radial[0], radial[1])
    orientation += math.sin(ANGLE) * skew
    triangles = faces()
    weights = np.column_stack((1 - texture[:, 1], texture[:, 1]))
    mesh = Surface("owned-" + name, "", points, directions, triangles, texture,
                   weights, np.arange(2), np.zeros(len(triangles), dtype=int), True)
    return Motion(mesh, palette(orientation, origin), ("fixed", "touched"), 30., {"frames": 3})


def capture(name, port):
    token = open_session(own_motion(name))
    route = f"/zenith/pose/{token}"
    output = {}
    for frame, method in ((0, "dqs"), (1, "dqs"), (1, "lbs")):
        raw, _ = request(port, f"{route}/{frame}/{method}")
        pose = json.loads(raw)
        assert pose["motion"]["method"] == method and pose["motion"]["frame"] == frame
        assert pose["source"]["vertices"] == len(STATIONS) * N
        assert pose["source"]["indices"] == faces().ravel().tolist()
        output[f"{method}{frame}"] = pose["source"]["positions"]
    request(port, f"{route}/2/dqs", status=422)
    output["nonrigid_dqs_http"] = 422
    SESSIONS.pop(token)
    return output


def actual(values, rest):
    flat = np.asarray(values, dtype=float)
    assert flat.shape == (len(rest) * 3,) and np.isfinite(flat).all()
    center = (rest.max(axis=0) + rest.min(axis=0)) * .5
    return flat.reshape(rest.shape) * np.linalg.norm(np.ptp(rest, axis=0)) + center


def signed_area(points, radial):
    projection = points @ radial.T
    projection -= projection.mean(axis=0)
    x, y = projection.T
    return .5 * (x @ np.roll(y, -1) - y @ np.roll(x, -1))


def independent_dqs(rest, radial, weight):
    # For these coaxial rigid transforms, a unit blend rotates by twice the
    # argument of the weighted complex half-angle. No production DQ helpers.
    half = ANGLE / 2
    phase = 2 * math.atan2(weight * math.sin(half), 1 - weight + weight * math.cos(half))
    center = rest.mean(axis=0)
    x, y = ((rest - center) @ radial.T).T
    a = np.cos(phase) * x - np.sin(phase) * y
    b = np.sin(phase) * x + np.cos(phase) * y
    return a[:, None] * radial[0] + b[:, None] * radial[1] + center + SHIFT


def read_joint(name, output):
    assert output["nonrigid_dqs_http"] == 422
    rest, _, _, radii, radial = tube(name)
    base = actual(output["dqs0"], rest)
    dqs = actual(output["dqs1"], rest)
    lbs = actual(output["lbs1"], rest)
    assert np.max(np.abs(base - rest)) < 1e-12
    checks = []
    for i, (weight, radius) in enumerate(zip(STATIONS, radii, strict=True)):
        band = slice(i * N, (i + 1) * N)
        baseline = .5 * N * radius ** 2 * math.sin(2 * math.pi / N)
        actual_dqs = signed_area(dqs[band], radial) / baseline
        actual_lbs = signed_area(lbs[band], radial) / baseline
        expected_lbs = 1 - 2 * weight * (1 - weight) * (1 - math.cos(ANGLE))
        expected_points = independent_dqs(rest[band], radial, weight)
        point_max = float(np.max(np.abs(dqs[band] - expected_points)))
        assert abs(actual_dqs - 1) < 1e-12
        assert abs(actual_lbs - expected_lbs) < 1e-12 and point_max < 1e-12
        checks.append(dict(weight=weight, dqs=float(actual_dqs), lbs=float(actual_lbs),
                           max_xyz=point_max))
    assert checks[3]["dqs"] >= .97 and checks[3]["lbs"] < .07
    return checks


def evaluate(record):
    assert type(record["pid"]) is int and record["pid"] > 0
    assert set(record["joints"]) == set(JOINTS)
    return {name: read_joint(name, output) for name, output in record["joints"].items()}


def invalid(record, name, changed):
    old = record["joints"][name]["dqs1"]
    record["joints"][name]["dqs1"] = changed
    try:
        evaluate(record)
    except AssertionError:
        return
    finally:
        record["joints"][name]["dqs1"] = old
    raise AssertionError("substituted vertices passed")


def recheck(paths):
    runs = []
    seen = set()
    for path in paths:
        assert path.stat().st_size <= 1_000_000
        payload = path.read_bytes()
        record = json.loads(payload)
        checks = evaluate(record)
        assert record["pid"] not in seen
        seen.add(record["pid"])
        subject = record["joints"]["wrist"]
        invalid(record, "wrist", subject["dqs0"])
        invalid(record, "wrist", subject["lbs1"])
        invalid(record, "wrist", subject["dqs1"][:-3])
        runs.append(dict(pid=record["pid"], checks=checks, sha256=sha256(payload).hexdigest()))
    return dict(runs=runs, scope="local workshop HTTP geometry, not game D3D9")


def main():
    if not __debug__:
        raise RuntimeError("Proof checks cannot run under Python optimization")
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--recheck", type=Path, nargs=3)
    args = parser.parse_args()
    if args.recheck is not None and args.output is None:
        print(json.dumps(recheck(args.recheck), allow_nan=False))
        return
    if args.recheck is not None or args.output is None:
        parser.error("choose one new output or three retained inputs")
    with workshop() as port:
        joints = {name: capture(name, port) for name in JOINTS}
    record = dict(pid=os.getpid(), joints=joints)
    checks = evaluate(record)
    payload = json.dumps(record, allow_nan=False, separators=(",", ":")).encode("utf-8")
    with args.output.open("xb") as stream:
        stream.write(payload)
    result = dict(pid=os.getpid(), checks=checks, sha256=sha256(payload).hexdigest())
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
