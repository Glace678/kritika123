# 【模块职责】比对真实本地场景的 Java FFM、原生帧字节和 Python CLI。
# 【上游入口与下游输出】使用授权自制场景并输出接触帧、拓扑与双向关节角冲量。
# 【线程模型与不变量】每个进程单写本地场景；输出目录必须单独新建。
# 【安全修改指南（供人类与轻量 AI 阅读）】不接游戏角色、服务器网络或真实玩家数据。
import ctypes as ct
import hashlib
import json
import math
from pathlib import Path
import struct
import subprocess
import sys

from zenith_physics_slice import Piece, geometry
from zenith_physics import vector
from zenith_scene_strike import Frame, configure
from scene_strike_check import call, cross, dot, setup, volume


HEADER = struct.Struct("<III")
MOVE = struct.Struct("<I7d")
FRAME_SCALARS = ("tick", "kind", "doll", "joint", "pieces", "fraction")
FRAME_VECTORS = ("point", "impulse", "anchor", "angular_impulse", "omega", "rotation")


def scenario_bytes(data):
    pillar = data["pillar"]
    frames = data["frames"]
    raw = HEADER.pack(0x3143535A, data["seed"], len(frames))
    raw += struct.pack("<6d", *pillar["center"], *pillar["half"])
    for move in frames:
        if move is None:
            raw += MOVE.pack(0, 0., 0., 0., 0., 0., 0., 0.)
        else:
            raw += MOVE.pack(1, *move["from"], *move["to"], move["impulse"])
    return raw


def execute(java, classes, lib, arguments, data=None):
    cmd = [str(java), "-Xmx256m", "--enable-preview", "--enable-native-access=ALL-UNNAMED",
           "-cp", str(classes), "NativePhysicsBridge", *arguments, str(lib)]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        raw, err = process.communicate(input=data, timeout=25)
        if process.returncode or err:
            raise RuntimeError(err.decode(errors="replace"))
        return raw, process.pid


def decode(raw):
    frames, count, size = HEADER.unpack_from(raw)
    assert size == ct.sizeof(Piece) and len(raw) == 12 + frames * ct.sizeof(Frame) + count * size
    out = []
    at = HEADER.size
    for _ in range(frames):
        data = Frame.from_buffer_copy(raw, at)
        row = {name: getattr(data, name) for name in FRAME_SCALARS}
        row.update({name: getattr(data, name)[:] for name in FRAME_VECTORS})
        out.append(row)
        at += ct.sizeof(Frame)
    pieces = []
    for _ in range(count):
        data = Piece.from_buffer_copy(raw, at)
        pieces.append(dict(geometry(data), position=data.position[:], rotation=data.quaternion[:],
                           residual=data.residual[:], volume=data.volume, neighbors=data.neighbors))
        at += size
    return out, pieces


def native_frame(native, room, move, frame):
    if move is not None:
        start = vector(move["from"], 3)
        end = vector(move["to"], 3)
        assert native.kpu_room_drive_swing(room, start, end, float(move["impulse"]))
    assert native.kpu_step(room) == 1
    assert native.kpu_room_read_swing(room, ct.byref(frame), ct.sizeof(frame)) == 1
    return bytes(frame)


def native_bytes(lib, sample):
    native = ct.CDLL(str(lib))
    configure(native)
    room = native.kpu_create(sample["seed"])
    assert room
    try:
        pillar = sample["pillar"]
        assert native.kpu_room_bind_pillar(room, vector(pillar["center"], 3), vector(pillar["half"], 3))
        frame = Frame()
        samples = [native_frame(native, room, move, frame) for move in sample["frames"]]
        shard = Piece()
        count = frame.pieces
        pieces = []
        for i in range(count):
            assert native.kpu_shard(room, i, ct.byref(shard), ct.sizeof(shard))
            pieces.append(bytes(shard))
        return HEADER.pack(len(samples), count, ct.sizeof(shard)) + b"".join(samples) + b"".join(pieces)
    finally:
        native.kpu_release(room)


def fixture_cases():
    strike = {"from": [5., 1.5, 6.4], "to": [7.5, 1.5, 6.4], "impulse": 10}
    yield "pillar1", setup(6326, [strike, strike, None])
    yield "pillar8", setup(712, [None] * 7 + [strike, strike, None], [.26, .97, .31])
    yield "pillar31", setup(91737, [None] * 30 + [strike, strike, None], [.43, .65, .17])
    before, after = [4.83, 1.19, 4.05], [4.83, 1.19, 5.60]
    yield "forward", setup(6326, [None, None, {"from": before, "to": after, "impulse": 6}])
    yield "reverse", setup(6326, [None, None, {"from": after, "to": before, "impulse": 6}])


def verify_scene(name, sample, frames, shards):
    fired = [row for row in frames if row["kind"] != 0]
    assert len(fired) == 1
    row = fired[0]
    if name.startswith("pillar"):
        assert row["tick"] == int(name[6:]) and row["kind"] == 1 and len(shards) == row["pieces"] == 20
        expected = 8 * math.prod(sample["pillar"]["half"])
        actual = math.fsum(volume(shard) for shard in shards)
        error = abs(actual / expected - 1.)
        assert error < 1.e-5
        return dict(tick=row["tick"], visible_shards=len(shards), relative_volume_error=error)
    assert row["tick"] == 3 and row["kind"] == 2 and row["joint"] == 2 and not shards
    arm = [a - b for a, b in zip(row["point"], row["anchor"])]
    torque = cross(arm, row["impulse"])
    assert math.dist(torque, row["angular_impulse"]) < 1.e-6
    assert dot(torque, row["omega"]) > 1.15
    assert dot(torque, row["rotation"][1:]) > .0048
    return dict(tick=row["tick"], joint=row["joint"], torque=torque, angular_impulse=row["angular_impulse"],
                omega=row["omega"], rotation=row["rotation"])


def main(java, classes, lib, destination):
    root = Path(__file__).resolve()
    if root.parent.name == "zenith_physics_tests" and destination.resolve().is_relative_to(root.parents[2]):
        raise ValueError("use a fresh artifact directory outside source")
    destination.mkdir()
    reports = {}
    for name, sample in fixture_cases():
        raw, pid = execute(java, classes, lib, ["--scene-strike"], scenario_bytes(sample))
        assert raw == native_bytes(lib, sample)
        frames, shards = decode(raw)
        target = call(lib, sample)
        assert target["frames"] == frames and target["shards"] == shards
        values = verify_scene(name, sample, frames, shards)
        values.update(pid=pid, count=len(frames), raw_sha256=hashlib.sha256(raw).hexdigest())
        (destination / (name + ".bin")).write_bytes(raw)
        reports[name] = values
    forward, reverse = reports["forward"], reports["reverse"]
    assert forward["angular_impulse"] == [-v for v in reverse["angular_impulse"]]
    assert forward["omega"][0] > 1.4 and reverse["omega"][0] < -1.4
    assert len({row["pid"] for row in reports.values()}) == len(reports)
    print(json.dumps(reports, sort_keys=True))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
