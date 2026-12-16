# 【模块职责】本地双人练习九十秒录像：记录最终修正动作流，按字段拆列压缩，再逐字还原。
# 【上游入口与下游输出】练习天梯读取合法完整输入与两席已有 UID；读出的动作交给同一物理引擎复演。
# 【线程模型与不变量】每一份录像固定 5400 帧、两个动作字，迟到修订只能更新原有席。绝不截断超限文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】不读取客户端网络或玩家档案，不把回放摘要当作身份授权。
import hashlib
import struct
import zlib

from zenith_physics import integer
from zenith_physics_duel import commands, owners


TICKS = 90 * 60
HEADER = struct.Struct(">4sQQI32s")
PAIR = struct.Struct(">II")
LIMIT = 18 * 1024
MAX_BYTES = TICKS * PAIR.size + HEADER.size + 128


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def canonical(data):
    frames = data["frames"]
    require(isinstance(frames, list) and len(frames) == TICKS, "require exactly 5400 practice frames")
    seats = owners(data)
    revised = commands(data, TICKS, seats)
    values = []
    for pair in frames:
        require(isinstance(pair, list) and len(pair) == 2, "expected one pair per tick")
        values.append([integer(raw, 0, 2**32 - 1) for raw in pair])
    for tick in sorted(revised):
        for at, uid, word in revised[tick]:
            values[at - 1][seats.index(uid)] = word
    return dict(uids=seats, frames=values)


def stream_hash(result):
    digest = hashlib.sha256()
    require(len(result["sha256_by_tick"]) == TICKS, "incomplete snapshot stream")
    for value in result["sha256_by_tick"]:
        digest.update(bytes.fromhex(value))
    return digest.digest()


def columns(data):
    # 两个角色各拆成：轴与按键、往返毫秒低八位、高三位、插值延时。没有量化。
    raw = bytearray(8 * TICKS)
    for index, pair in enumerate(data["frames"]):
        for seat, word in enumerate(pair):
            require(0 <= word < 2**27, "unencodable input")
            start = seat * 4 * TICKS + index
            raw[start] = word & 255
            raw[start + TICKS] = (word >> 8) & 255
            raw[start + 2 * TICKS] = (word >> 16) & 7
            raw[start + 3 * TICKS] = word >> 19
    return raw


def pack(data, digest):
    first, second = data["uids"]
    head = HEADER.pack(b"ZDL1", first, second, TICKS, digest)
    payload = zlib.compress(columns(data), 9)
    require(len(head) + len(payload) <= MAX_BYTES, "unexpected encoded size")
    return head + payload


def sample(raw, start):
    control = raw[start]
    lag = raw[start + TICKS] | (raw[start + 2 * TICKS] << 8)
    delay = raw[start + 3 * TICKS]
    require(lag <= 2000 and delay <= 100, "time sample out of range")
    require((control & 3) != 3 and (control & 12) != 12, "invalid motion")
    return control | (lag << 8) | (delay << 19)


def unpack(tape):
    require(HEADER.size < len(tape) <= MAX_BYTES, "bad recording size")
    marker, first, second, ticks, digest = HEADER.unpack_from(tape)
    require(marker == b"ZDL1" and ticks == TICKS, "unknown practice format")
    stream = zlib.decompressobj()
    raw = stream.decompress(tape[HEADER.size:], TICKS * PAIR.size + 1)
    require(stream.eof and not stream.unused_data and not stream.unconsumed_tail, "incomplete recording")
    require(len(raw) == TICKS * PAIR.size, "wrong number of inputs")
    frames = []
    for index in range(TICKS):
        frames.append([sample(raw, index), sample(raw, index + TICKS * 4)])
    data = dict(uids=[first, second], frames=frames)
    owners(data)
    return data, digest


def judge_input(data, digest):
    first, second = data["uids"]
    out = bytearray(struct.pack(">QQI32s", first, second, TICKS, digest))
    for pair in data["frames"]:
        out.extend(PAIR.pack(*pair))
    return out
