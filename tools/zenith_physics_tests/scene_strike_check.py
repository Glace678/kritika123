# 【模块职责】通过真实本地 CLI 交叉核验原创柱体破碎、骨骼扭矩与未变默认世界。
# 【上游入口与下游输出】两个明确版本的 C++ 冷编产物；输出独立统计而不写资产。
# 【线程模型与不变量】有状态对照分开用新房间，闭合/体积由原始三角形重算。
# 【安全修改指南】合成原创场景验证不能代替正式游戏角色、地图或实服接线。
from collections import Counter
import ctypes as ct
from hashlib import sha256
import json
from math import fsum, isclose, sqrt
from pathlib import Path
from random import Random
import subprocess
import sys

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))

from zenith_physics import vector
from zenith_physics_slice import Handle, Word, signature
from zenith_scene_strike import configure, Frame


def command(library, extra=None):
    base = [sys.executable, "-B", str(TOOLS / "zenith_physics.py"), "scene-strike", "--library", str(library)]
    if extra:
        base.extend(extra)
    return base


def call(library, scenario):
    raw = json.dumps(scenario).encode()
    proc = subprocess.run(command(library), input=raw, capture_output=True, timeout=20, check=True)
    assert not proc.stderr
    data = json.loads(proc.stdout)
    assert data["input_sha256"] == sha256(raw).hexdigest() and data["operator"] == "scene-strike"
    return data


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def dot(a, b):
    return fsum(x * y for x, y in zip(a, b))


def volume(shard):
    points, faces = shard["positions"], shard["triangles"]
    oriented = Counter()
    moments = []
    for i, j, k in faces:
        assert len({i, j, k}) == 3 and all(0 <= n < len(points) for n in (i, j, k))
        oriented.update(((i, j), (j, k), (k, i)))
        a, b, c = points[i], points[j], points[k]
        moments.append(dot(a, cross(b, c)) / 6)
    assert len(faces) == 2 * len(points) - 4 and all(count == 1 for count in oriented.values())
    assert all((v, u) in oriented for u, v in oriented)
    result = fsum(moments)
    assert result > 0 and isclose(result, shard["volume"], rel_tol=2.e-7, abs_tol=1.e-11)
    return result


def table(library):
    worst = 0.
    sequences = [(6326, 1, [.30, .80, .28]), (712, 8, [.26, .97, .31]), (91737, 31, [.43, .65, .17])]
    sampling = Random(2947)
    for index in range(24):
        shape = [sampling.uniform(amin, amax) for amin, amax in ((.17, .47), (.55, 1.2), (.16, .43))]
        sequences.append((sampling.getrandbits(32), 1 + index % 31, shape))
    rows = []
    for seed, tick, half in sequences:
        drive = {"from": [5., 1.5, 6.4], "to": [7.5, 1.5, 6.4], "impulse": 10}
        result = call(library, setup(seed, [None] * (tick - 1) + [drive, drive, None], half))
        events, shards = result["frames"], result["shards"]
        assert all(x["kind"] == x["pieces"] == 0 for x in events[:tick - 1])
        event = events[tick - 1]
        assert event["kind"] == 1 and event["tick"] == tick and len(shards) == event["pieces"] == 20
        assert all(x["pieces"] == 20 and x["kind"] == 0 for x in events[tick:])
        assert abs(event["point"][0] - (6.4 - half[0] - .035)) < 2.e-6
        expected = 8 * half[0] * half[1] * half[2]
        measured = fsum(volume(piece) for piece in shards)
        drift = abs(measured / expected - 1)
        assert drift < 1.e-5 and shards[0]["residual"][-1] < shards[0]["residual"][0]
        worst = max(worst, drift)
        rows.append(dict(seed=seed, tick=tick, volume=measured, relative_error=drift, piece_count=len(shards)))
    return {"worst_relative_error": worst, "scenes": rows}


def setup(seed, frames, half=None):
    return {"seed": seed, "pillar": {"center": [6.4, 1.5, 6.4], "half": half or [.30, .80, .28]}, "frames": frames}


def miss_or_light(library):
    miss = {"from": [5., 2.5, 6.4], "to": [7.5, 2.5, 6.4], "impulse": 10}
    light = {"from": [5., 1.5, 6.4], "to": [7.5, 1.5, 6.4], "impulse": 4}
    seen = call(library, setup(6326, [miss, *([None] * 18), light, None]))["frames"]
    assert all(x["kind"] == 0 and x["pieces"] == 0 for x in seen[:19])
    assert seen[19]["kind"] == 1 and seen[19]["pieces"] == seen[20]["pieces"] == 0


def direction(library):
    before = [4.83, 1.19, 4.05]
    after = [4.83, 1.19, 5.60]
    done = []
    for begin, end in ((before, after), (after, before)):
        event = {"from": begin, "to": end, "impulse": 6}
        row = call(library, setup(6326, [None, None, event]))["frames"][-1]
        assert (row["kind"], row["doll"], row["joint"], row["pieces"]) == (2, 0, 2, 0)
        ray = [b - a for a, b in zip(begin, end)]
        arm = [x - y for x, y in zip(row["point"], row["anchor"])]
        angular = cross(arm, row["impulse"])
        assert dot(ray, row["impulse"]) / sqrt(dot(ray, ray)) == 6
        assert max(abs(a - b) for a, b in zip(angular, row["angular_impulse"])) < 1.e-6
        assert dot(angular, row["omega"]) > 1.15
        assert dot(angular, row["rotation"][1:]) > .0048
        done.append(row)
    assert done[0]["anchor"] == done[1]["anchor"]
    assert done[0]["angular_impulse"] == [-v for v in done[1]["angular_impulse"]]
    assert done[0]["omega"][0] > 1.4 and done[1]["omega"][0] < -1.4
    return done


def default_hashes(library):
    native = ct.CDLL(str(library))
    configure(native)
    signature(native, "snapshot", ct.c_size_t, Handle, Handle, ct.c_size_t)
    room = native.kpu_create(6326)
    try:
        size = native.kpu_snapshot(room, None, 0)
        buffer = ct.create_string_buffer(size)
        hashes = []
        for _ in range(35):
            assert native.kpu_step(room) and native.kpu_snapshot(room, buffer, size) == size
            hashes.append(sha256(buffer).hexdigest())
        assert native.kpu_valid(room)
        return hashes
    finally:
        native.kpu_release(room)


def bad_calls(library):
    native = ct.CDLL(str(library))
    configure(native)
    room = native.kpu_create(6326)
    try:
        center = vector([6.4, 1.5, 6.4], 3)
        half = vector([.30, .80, .28], 3)
        invalid = vector([-1., .80, .28], 3)
        assert not native.kpu_room_bind_pillar(room, center, invalid)
        assert native.kpu_room_bind_pillar(room, center, half)
        assert not native.kpu_room_bind_pillar(room, center, half)
        start, end = vector([5., 1.5, 6.4], 3), vector([7.5, 1.5, 6.4], 3)
        assert not native.kpu_room_drive_swing(room, start, start, 10.)
        assert native.kpu_room_drive_swing(room, start, end, 10.)
        assert not native.kpu_room_drive_swing(room, start, end, 10.)
        assert native.kpu_step(room)
        frame = Frame()
        assert not native.kpu_room_read_swing(room, ct.byref(frame), ct.sizeof(frame) - 1)
        assert native.kpu_room_read_swing(room, ct.byref(frame), ct.sizeof(frame))
        assert frame.kind == 1 and frame.pieces == 20 and frame.tick == 1
    finally:
        native.kpu_release(room)


def main(current, baseline):
    missing = setup(6326, [None])
    missing["pillar"]["half"][0] = .01
    proc = subprocess.run(command(current), input=json.dumps(missing).encode(), capture_output=True, timeout=20)
    assert proc.returncode == 2 and not proc.stdout and b"invalid authored pillar" in proc.stderr
    miss_or_light(current)
    bad_calls(current)
    verified = table(current)
    torque = direction(current)
    # The previous library has no opt-in API, so use only its unchanged legacy entry points.
    verified.update(torques=torque, baseline=legacy(current, baseline), controls=7)
    print(json.dumps(verified, sort_keys=True, allow_nan=False))


def legacy(current, baseline):
    kept = default_hashes(current)
    prior = ct.CDLL(str(baseline))
    signature(prior, "create", Handle, Word)
    signature(prior, "release", None, Handle)
    signature(prior, "step", ct.c_int, Handle)
    signature(prior, "snapshot", ct.c_size_t, Handle, Handle, ct.c_size_t)
    room = prior.kpu_create(6326)
    try:
        size = prior.kpu_snapshot(room, None, 0)
        buffer = ct.create_string_buffer(size)
        for digest in kept:
            assert prior.kpu_step(room) and prior.kpu_snapshot(room, buffer, size) == size
            assert sha256(buffer).hexdigest() == digest
        return kept
    finally:
        prior.kpu_release(room)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True))
