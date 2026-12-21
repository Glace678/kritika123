# 【模块职责】使用本地物理桥回放 60 Hz 的双人练习动作，提供跨语言可审计的完整帧摘要。
# 【上游入口与下游输出】physics duel 从 JSON 读取席位、动作和获准的历史修正，输出小端帧哈希与终态。
# 【线程模型与不变量】单线程持有房间；修正重算影响区间后才发布摘要，拒绝超窗操作和不可用硬件。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改字段须同时更新客户端和服务端；这里不连接账户、网络或真实存档。
import ctypes as ct
import hashlib
import struct

from zenith_physics import integer

BACKENDS = ("scalar", "sse2", "avx2")
METRICS = "contacts friction casts scores evades stops escapes caps walls".split()
FIELDS = (
    "hp mp action dash guard armor stop cooldown dash_wait combo loss life gauge "
    "burst_wait uses event lag word"
).split()
STATE = struct.Struct("<Q6d18I")
HEADER = struct.Struct("<4sQ9I")
SIZE = HEADER.size + 2 * STATE.size


def decode(raw):
    marker, tick, *counts = HEADER.unpack_from(raw)
    if marker != b"DUL1" or len(raw) != SIZE:
        raise ValueError("invalid duel snapshot")
    actors = []
    for seat in range(2):
        values = STATE.unpack_from(raw, HEADER.size + seat * STATE.size)
        actors.append(dict(uid=values[0], position=values[1:4], velocity=values[4:7],
                           fields=dict(zip(FIELDS, values[7:], strict=True))))
    return dict(tick=tick, counts=dict(zip(METRICS, counts, strict=True)), actors=actors)


def configure(native):
    room = ct.c_void_p
    word = ct.c_uint32
    wide = ct.c_uint64
    fields = (
        ("backends", word, []),
        ("create", room, [wide, wide, word]),
        ("step", ct.c_int, [room, word, word]),
        ("correct", ct.c_int, [room, wide, wide, word]),
        ("history", word, [room, wide, ct.POINTER(ct.c_uint8), word]),
        ("release", None, [room]),
    )
    for name, result, types in fields:
        function = getattr(native, "kpu_duel_" + name)
        function.restype = result
        function.argtypes = types


def owners(data):
    seats = data["uids"]
    if not isinstance(seats, list) or len(seats) != 2 or seats[0] == seats[1]:
        raise ValueError("two distinct seat owners required")
    return [integer(uid, 1, 2**63 - 1) for uid in seats]


def controls(x, z, buttons, rtt_ms, interpolation_ms):
    ix = integer(x, -1, 1)
    iz = integer(z, -1, 1)
    packed_x = 2 if ix == -1 else ix
    packed_z = 2 if iz == -1 else iz
    axes = packed_x | (packed_z << 2)
    time = (integer(rtt_ms, 0, 2000) << 8) | (integer(interpolation_ms, 0, 100) << 19)
    return axes | (integer(buttons, 0, 15) << 4) | time


def commands(data, count, uids):
    corrections = data.get("corrections", [])
    if not isinstance(corrections, list) or len(corrections) > count * 2:
        raise ValueError("invalid corrections")
    result = {}
    for item in corrections:
        now = integer(item["after"], 1, count)
        tick = integer(item["tick"], max(1, now - 9), now)
        uid = integer(item["uid"], 1, 2**63 - 1)
        word = integer(item["input"], 0, 2**32 - 1)
        if uid not in uids:
            raise ValueError("unknown seat owner")
        result.setdefault(now, []).append((tick, uid, word))
    return result


def replay(native, room, frames, revisions, camera=None, *, observe=None):
    buffer = (ct.c_uint8 * SIZE)()
    hashes = [None] * len(frames)
    for tick, pair in enumerate(frames, 1):
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("a frame needs two input words")
        words = [integer(word, 0, 2**32 - 1) for word in pair]
        if not native.kpu_duel_step(room, *words):
            raise ValueError(f"duel rejected frame {tick}")
        start = tick
        for previous, uid, word in revisions.get(tick, []):
            if not native.kpu_duel_correct(room, previous, uid, word):
                raise ValueError(f"duel rejected correction at {previous}")
            start = min(start, previous)
        for at in range(start, tick + 1):
            if native.kpu_duel_history(room, at, buffer, SIZE) != SIZE:
                raise ValueError("snapshot unavailable")
            raw = bytes(buffer)
            hashes[at - 1] = hashlib.sha256(raw).hexdigest()
            if camera:
                camera.submit(at, decode(raw))
            if observe is not None:
                observe(at, raw)
    return dict(sha256_by_tick=hashes, last=decode(bytes(buffer)))


def duel(api, data, path=None, *, observe=None, observe_room=None):
    frames = data["frames"]
    if not isinstance(frames, list) or not 1 <= len(frames) <= 108000:
        raise ValueError("provide 1..108000 frames")
    record = integer(data.get("record", 0), 0, min(600, len(frames)))
    seats = owners(data)
    revisions = commands(data, len(frames), seats)
    mode = BACKENDS.index(data.get("backend", "scalar"))
    native = api.library
    configure(native)
    if not (native.kpu_duel_backends() & (1 << mode)):
        raise ValueError("requested backend unavailable")
    room = native.kpu_duel_create(*seats, mode)
    if not room:
        raise RuntimeError("cannot allocate duel room")
    camera = None
    try:
        if record:
            from zenith_physics_replay import arm, collect

            arm(native, room)
        if "camera" in data:
            from zenith_physics_camera import DuelCamera

            camera = DuelCamera(native, data["camera"], path, len(frames))
        elif path:
            raise ValueError("--map in duel requires camera settings")
        if observe_room is not None:
            if observe is not None or revisions:
                raise ValueError("room observation needs one canonical uncorrected input sequence")
            observe = lambda tick, raw: observe_room(native, room, tick, raw)
        result = replay(native, room, frames, revisions, camera, observe=observe)
        if record:
            result["archive"] = collect(native, room, record)
        if camera:
            result["camera"] = camera.result()
        result.update(backend=BACKENDS[mode], bytes_per_tick=SIZE, tick_hz=60)
        return result
    finally:
        if camera:
            camera.close()
        native.kpu_duel_release(room)
