# 【模块职责】逐例核验双人练习录制器跨环边界、终局撤销、时钟保留和片段损坏后的拒绝行为。
# 【上游入口与下游输出】以自有练习输入生成完整真值；每次成功读取都交给生产回放器比较原始状态。
# 【线程模型与不变量】调用者单写。拒绝不能改变读缓冲区；原始终局内容必须跨多次环回保持不变。
# 【安全修改指南（供人类与轻量 AI 阅读）】CRC 只验证意外损坏，不能证明任意输入可信，更不能写回真实游戏。
import base64
import binascii
import ctypes as ct
import hashlib
import random
import struct

from arena_inputs import OWNERS, full_trace
from zenith_physics_capture import require
from zenith_physics_duel import SIZE, configure, controls, duel
from zenith_physics_replay import Byte, LIMIT, arm, packet, play, replay, setup


def longer():
    frames = full_trace()
    for tick in range(1001, 1281):
        a = controls(1, -1, int(tick % 59 == 0), 80, 15)
        b = controls(-1, 1, 4 if tick % 71 == 0 else 0, 200, 35)
        frames.append([a, b])
    return frames


def short(api):
    frames = []
    for tick in range(1, 601):
        pressed = any(0 <= tick - start < 60 and (tick - start) % 11 == 0 for start in (9, 115, 221))
        frames.append([controls(0, 0, int(pressed), 220, 80), controls(0, 0, 0, 180, 40)])
    result = duel(api, dict(frames=frames, uids=OWNERS, record=600))
    final = result["archive"]["decision"]
    require(final["first"] == 1 and final["ticks"] == 265, "artificial padding at early end")
    reproduced = replay(api, final)
    require(reproduced["sha256_by_tick"] == result["sha256_by_tick"][:265], "short clip divergence")
    return reproduced["clip"]


def raw_clip(native, room, count):
    payload = packet(native, room, count)
    return base64.b64decode(payload["payload"], validate=True) if payload else None


def compare(native, room, count, reference):
    raw = raw_clip(native, room, count)
    info, frames = play(native, raw, 0)
    require(info["last"] == len(reference) and info["ticks"] == count, "bad capture bounds")
    require(frames == b"".join(reference[-count:]), "divergence near ring boundary")
    return info["warmup"]


def withdraw(native, room, frames, end):
    prior = raw_clip(native, room, 0)
    require(prior, "automatic ending missing")
    require(native.kpu_duel_correct(room, end, OWNERS[0], 0), "revision failed")
    require(raw_clip(native, room, 0) is None, "superseded ending retained")
    require(native.kpu_duel_correct(room, end, OWNERS[0], frames[end - 1][0]), "restoration failed")
    require(raw_clip(native, room, 0) == prior, "restored ending or elapsed clock changed")
    return prior


def immutable(native, room):
    dst = (Byte * LIMIT)(*([0x53] * LIMIT))
    expected = bytes(dst)
    for count, size in ((601, LIMIT), (1, 10), (0, 40), (2**32 - 1, LIMIT)):
        require(not native.kpu_duel_clip(room, count, dst, size), "invalid export accepted")
        require(bytes(dst) == expected, "failed export wrote bytes")
    return 4


def boundaries(native, frames):
    configure(native)
    setup(native)
    room = native.kpu_duel_create(*OWNERS, 0)
    require(room, "cannot allocate boundary test")
    outcome = None
    reference = []
    warm = set()
    total = 0
    try:
        arm(native, room)
        require(not native.kpu_duel_record(room), "duplicate recording accepted")
        require(not raw_clip(native, room, 0), "premature decision clip")
        buffer = (Byte * SIZE)()
        for tick, pair in enumerate(frames, 1):
            require(native.kpu_duel_step(room, *pair), "frame rejected")
            require(native.kpu_duel_history(room, tick, buffer, SIZE) == SIZE, "snapshot missing")
            reference.append(bytes(buffer))
            if tick == 1071:
                outcome = withdraw(native, room, frames, 1062)
            if tick in (1, 9, 10, 11, 39, 599, 600, 609, 638, 640, 720, 1000, 1062, 1071, 1280):
                for length in {1, min(300, tick), min(tick, 600)}:
                    warm.add(compare(native, room, length, reference))
                    total += 1
        for length in range(1, 601):
            warm.add(compare(native, room, length, reference))
            total += 1
        require(warm == set(range(30)), "not all checkpoint offsets seen")
        rejected = immutable(native, room)
        recent = raw_clip(native, room, 600)
        for _ in range(1300):
            require(native.kpu_duel_step(room, 0, 0), "post-decision input rejected")
        require(raw_clip(native, room, 0) == outcome, "ending lost after ring overwrite")
        info = dict(windows=total, warmups=sorted(warm), rejected=rejected, retained_extra=1300)
        return recent, outcome, b"".join(reference), info
    finally:
        native.kpu_duel_release(room)


def reseal(buffer):
    checksum = binascii.crc32(buffer[:28] + buffer[32:]) & 0xffffffff
    struct.pack_into("<I", buffer, 28, checksum)


def rejection(native, raw):
    source = (Byte * len(raw)).from_buffer_copy(raw)
    output = (Byte * (600 * SIZE))()
    ct.memset(output, 0xab, len(output))
    original = bytes(output)
    for seed in range(1, 10001):
        generator = random.Random(seed)
        offset = generator.randrange(len(source))
        bit = 1 << generator.randrange(8)
        source[offset] ^= bit
        status = native.kpu_duel_play(source, len(raw), 0, output, len(output))
        require(not status, f"corruption accepted at seed {seed}")
        source[offset] ^= bit
        require(bytes(output) == original, "failed clip wrote destination")
    for size, mode, capacity in (
        (len(raw) - 1, 0, len(output)),
        (len(raw), 3, len(output)),
        (len(raw), 0, 10),
        (len(raw), 0, len(output) - 1),
    ):
        require(not native.kpu_duel_play(source, size, mode, output, capacity), "invalid size or backend")
        require(bytes(output) == original, "invalid size or capacity wrote destination")
    # Truncated headers size=0..32
    for trunc_size in range(33):
        trunc = (Byte * trunc_size).from_buffer_copy(raw[:trunc_size])
        require(not native.kpu_duel_play(trunc, trunc_size, 0, output, len(output)), f"truncated {trunc_size} accepted")
        require(bytes(output) == original, f"truncated {trunc_size} wrote destination")
    # Trailing 1-byte garbage (un-resealed and resealed)
    trailing_cases = 0
    for should_reseal in (False, True):
        copy = bytearray(raw) + b"\x42"
        if should_reseal:
            reseal(copy)
        buf = (Byte * len(copy)).from_buffer(copy)
        require(not native.kpu_duel_play(buf, len(copy), 0, output, len(output)), "trailing garbage accepted")
        require(bytes(output) == original, "trailing garbage wrote destination")
        trailing_cases += 1
    invalid = (
        (8, 0), (12, 601), (16, 0), (20, 11), (24, 30), (32, 0), (36, 0), (32 + 104, 10001),
        (32 + 10 * SIZE, 3), (32 + 10 * SIZE + 8, 0),
        # Deep header magic/version and large frame-count attacks (resealed)
        (0, 0x32524c44), (0, 0x30524c44), (0, 0), (0, 0xffffffff),
        (8, 0xffffffff), (12, 0xffffffff),
    )
    for offset, value in invalid:
        copy = bytearray(raw)
        struct.pack_into("<I", copy, offset, value)
        require(copy != raw, "control mutation was a no-op")
        reseal(copy)
        source = (Byte * len(copy)).from_buffer(copy)
        require(not native.kpu_duel_play(source, len(copy), 0, output, len(output)), "bad field accepted")
        require(bytes(output) == original, "bad field caused partial playback")
    # Deep DUL1 actor position/velocity float attacks (qNaN, +Inf, -Inf, >1000) with resealed CRC
    float_patterns = (
        0x7ff8000000000000,  # qNaN
        0x7ff0000000000000,  # +Inf
        0xfff0000000000000,  # -Inf
        struct.unpack("<Q", struct.pack("<d", 1000.0001))[0],  # out-of-range >1000
    )
    resealed_float_cases = 0
    for actor_offset in (32 + 48, 32 + 176):
        for field_idx in range(6):
            field_offset = actor_offset + 8 + field_idx * 8
            for bits in float_patterns:
                copy = bytearray(raw)
                struct.pack_into("<Q", copy, field_offset, bits)
                reseal(copy)
                buf = (Byte * len(copy)).from_buffer(copy)
                require(not native.kpu_duel_play(buf, len(copy), 0, output, len(output)), "bad float accepted")
                require(bytes(output) == original, "bad float caused partial playback")
                resealed_float_cases += 1
    return dict(
        bit_flips=10000,
        resealed_invalid_fields=len(invalid),
        invalid_lengths_or_modes=4,
        truncated_header_sizes=33,
        trailing_garbage=trailing_cases,
        resealed_invalid_floats=resealed_float_cases,
    )


def pathway(api, frames, reference, decision):
    withheld = [pair[:] for pair in frames]
    revisions = []
    for tick in range(30, len(frames) - 9, 17):
        seat = tick % 2
        word = withheld[tick - 1][seat]
        withheld[tick - 1][seat] = 0
        revisions.append(dict(after=tick + 9, tick=tick, uid=OWNERS[seat], input=word))
    result = duel(api, dict(frames=withheld, uids=OWNERS, corrections=revisions, record=600))
    expected = [hashlib.sha256(reference[i:i + SIZE]).hexdigest() for i in range(0, len(reference), SIZE)]
    require(result["sha256_by_tick"] == expected, "late corrected trajectory differs")
    for key in ("recent", "decision"):
        item = result["archive"][key]
        restored = replay(api, item)
        require(restored["sha256_by_tick"] == expected[item["first"] - 1:item["last"]], "practice CLI drift")
    _, raw = play(api.library, decision, 0)
    info = replay(api, result["archive"]["decision"])
    require(info["states_sha256"] == hashlib.sha256(raw).hexdigest(), "corrected end drift")
    return dict(revisions=len(revisions), movement_ticks=sum(bool((a | b) & 15) for a, b in frames))
