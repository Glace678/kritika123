# 【模块职责】从本地物理 CLI 推进原创带柱体与陪练骨骼的互动场景。
# 【上游入口与下游输出】每拍可送一条动画轨迹，输出真实接触、碎片网格与后续姿态。
# 【线程模型与不变量】单线程创建释放场景；只写用户显式指定的新 JSON。
# 【安全修改指南】原图、商业模型、网络竞技和原服务器不由此工具加载。
import ctypes as ct

from zenith_physics import integer, number, vector
from zenith_physics_slice import Handle, Piece, Vec, Word, geometry, signature


class Frame(ct.Structure):
    _fields_ = [
        ("tick", Word), ("kind", Word), ("doll", Word), ("joint", Word),
        ("pieces", Word), ("reserved", Word), ("fraction", ct.c_double),
        ("point", Vec), ("impulse", Vec), ("anchor", Vec), ("angular_impulse", Vec),
        ("omega", Vec), ("rotation", ct.c_double * 4),
    ]


def configure(native):
    point = ct.POINTER(ct.c_double)
    signature(native, "create", Handle, Word)
    signature(native, "release", None, Handle)
    signature(native, "step", ct.c_int, Handle)
    signature(native, "valid", ct.c_int, Handle)
    signature(native, "room_bind_pillar", ct.c_int, Handle, point, point)
    signature(native, "room_drive_swing", ct.c_int, Handle, point, point, ct.c_double)
    signature(native, "room_read_swing", ct.c_int, Handle, ct.POINTER(Frame), Word)
    signature(native, "shard", ct.c_int, Handle, Word, ct.POINTER(Piece), Word)


def capture(native, room, count, moves, record):
    events = []
    for entry in moves:
        if entry is not None:
            start = vector(entry["from"], 3)
            end = vector(entry["to"], 3)
            impulse = number(entry["impulse"])
            if not native.kpu_room_drive_swing(room, start, end, impulse):
                raise ValueError("local scene animation segment rejected")
        frame = Frame()
        if not native.kpu_step(room) or not native.kpu_room_read_swing(room, ct.byref(frame), ct.sizeof(frame)):
            raise RuntimeError("local scene step rejected")
        scalars = ("tick", "kind", "doll", "joint", "pieces", "fraction")
        arrays = ("point", "impulse", "anchor", "angular_impulse", "omega", "rotation")
        events.append({**{name: getattr(frame, name) for name in scalars},
                       **{name: getattr(frame, name)[:] for name in arrays}})
        if record:
            events[-1]["shard_poses"] = [item.position[:] + item.quaternion[:]
                                          for item in shard_views(native, room, frame.pieces)]
    if not native.kpu_valid(room) or len(events) != count:
        raise RuntimeError("invalid local scene")
    return events


def shard_views(native, room, count):
    integer(count, 0, 20)
    for index in range(count):
        item = Piece()
        if not native.kpu_shard(room, index, ct.byref(item), ct.sizeof(item)):
            raise RuntimeError("local geometry not available")
        yield item


def pieces(native, room, count):
    return [dict(geometry(item), position=item.position[:], rotation=item.quaternion[:],
                 residual=item.residual[:], volume=item.volume, neighbors=item.neighbors)
            for item in shard_views(native, room, count)]


def strike_scene(api, data):
    moves = data["frames"]
    if not isinstance(moves, list):
        raise ValueError("scheduled local animation frames required")
    record = data.get("record_shards", False)
    if type(record) is not bool:
        raise ValueError("record_shards must be true or false")
    limit = 120 if record else 240
    count = integer(len(moves), 1, limit)
    native = api.library
    configure(native)
    room = native.kpu_create(integer(data["seed"], 0, 2**32 - 1))
    if not room:
        raise RuntimeError("local scene not allocated")
    try:
        pillar = data["pillar"]
        if not native.kpu_room_bind_pillar(room, vector(pillar["center"], 3), vector(pillar["half"], 3)):
            raise ValueError("invalid authored pillar bounds")
        frames = capture(native, room, count, moves, record)
        return dict(scope="authored local scene", frames=frames, shards=pieces(native, room, frames[-1]["pieces"]))
    finally:
        native.kpu_release(room)
