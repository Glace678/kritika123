# 【模块职责】双人练习时间轴的只读片段打包与独立复演，禁止将片段装载成可写游戏房间。
# 【上游入口与下游输出】physics duel 的 record 保存最近帧与自动终局；physics replay 输出完整帧散列和末帧。
# 【线程模型与不变量】本地调用者持有房间生命周期，片段均为独立拷贝，重播没有奖励、网络或存档写入。
# 【安全修改指南（供人类与轻量 AI 阅读）】文件含练习席位编号，只在本地保管；校验和只能发现意外损坏。
import base64
import binascii
import ctypes as ct
import hashlib
import struct

from zenith_physics_duel import BACKENDS, SIZE, configure as room_api, decode


LIMIT = 15652
HEADER = struct.Struct("<4s7I")
SAMPLE = struct.Struct("<IIIQ")
Byte = ct.c_uint8
Word = ct.c_uint32


def setup(native):
    pointer = ct.POINTER(Byte)
    native.kpu_duel_record.argtypes = [ct.c_void_p]
    native.kpu_duel_record.restype = ct.c_int
    native.kpu_duel_record_bytes.argtypes = []
    native.kpu_duel_record_bytes.restype = Word
    native.kpu_duel_clip.argtypes = [ct.c_void_p, Word, pointer, Word]
    native.kpu_duel_clip.restype = Word
    native.kpu_duel_play.argtypes = [pointer, Word, Word, pointer, Word]
    native.kpu_duel_play.restype = Word


def arm(native, room):
    setup(native)
    if native.kpu_duel_record_bytes() > 128 * 1024 or native.kpu_duel_record(room) != 1:
        raise ValueError("could not start local duel recorder")


def describe(raw):
    if not HEADER.size <= len(raw) <= LIMIT:
        raise ValueError("invalid clip size")
    name, size, last, count, base, history, warm, check = HEADER.unpack_from(raw)
    if name != b"DLR1" or size != len(raw) or check != (binascii.crc32(raw[:28] + raw[32:]) & 0xffffffff):
        raise ValueError("invalid practice recording")
    if not 1 <= count <= 600 or not count <= last <= 5184000:
        raise ValueError("invalid practice clock")
    expected = min(last - count + 1, 10)
    offset = HEADER.size + SIZE * history
    if history != expected or base % 30 or warm >= 30 or base + history - 1 + warm + count != last:
        raise ValueError("invalid practice checkpoint")
    if offset + SAMPLE.size * (warm + count) != size:
        raise ValueError("invalid practice body size")
    timestamps = (entry[3] for entry in SAMPLE.iter_unpack(raw[offset + SAMPLE.size * warm:]))
    return dict(
        first=last - count + 1, last=last, ticks=count, warmup=warm, history=history, bytes=size,
        elapsed_ns=sum(timestamps), sha256=hashlib.sha256(raw).hexdigest(),
    )


def packet(native, room, count):
    storage = (Byte * LIMIT)()
    written = native.kpu_duel_clip(room, count, storage, LIMIT)
    if not written:
        if count:
            raise ValueError("practice window unavailable")
        return None
    raw = bytes(storage[:written])
    result = describe(raw)
    result["payload"] = base64.b64encode(raw).decode("ascii")
    return result


def collect(native, room, count):
    return dict(
        bytes=native.kpu_duel_record_bytes(), recent=packet(native, room, count),
        decision=packet(native, room, 0),
        scope="local practice only",
    )


def play(native, raw, mode):
    info = describe(raw)
    source = (Byte * len(raw)).from_buffer_copy(raw)
    limit = info["ticks"] * SIZE
    snapshots = (Byte * limit)()
    if native.kpu_duel_play(source, len(source), mode, snapshots, limit) != limit:
        raise ValueError("unaligned or inconsistent replay")
    return info, bytes(snapshots)


def replay(api, data):
    from zenith_round_replay import EXPORT_SCHEMA, SCHEMA, SEEK_SCHEMA, export_view, replay_rounds, seek_round

    if data.get("schema") == EXPORT_SCHEMA:
        return export_view(api, data)
    if data.get("schema") == SEEK_SCHEMA:
        return seek_round(api, data)
    if data.get("schema") == SCHEMA:
        return replay_rounds(api, data)
    native = api.library
    room_api(native)
    setup(native)
    encoded = data["payload"]
    if not isinstance(encoded, str) or len(encoded) > 4 * ((LIMIT + 2) // 3):
        raise ValueError("invalid local clip")
    raw = base64.b64decode(encoded, validate=True)
    mode = BACKENDS.index(data.get("backend", "scalar"))
    if not native.kpu_duel_backends() & (1 << mode):
        raise ValueError("requested replay backend unavailable")
    info, snapshots = play(native, raw, mode)
    hashes = []
    for index in range(0, len(snapshots), SIZE):
        current = snapshots[index:index + SIZE]
        hashes.append(hashlib.sha256(current).hexdigest())
    return dict(
        clip=info, backend=BACKENDS[mode], sha256_by_tick=hashes, last=decode(snapshots[-SIZE:]),
        states_sha256=hashlib.sha256(snapshots).hexdigest(),
    )
