# 【模块职责】读写 Phase 11 的 PreloadingElement 与 StagePreloadingElement，按 StageList 的出生扇区切分预热层。
# 【上游入口与下游输出】预热编译器输入带符号 SDBM 主键和原版二进制；输出分层内容及可回装的同型记录，不改原库。
# 【线程模型与不变量】不排序、不裁剪路径空格、不把首行认作出生点。未识别的尾字节、错误的长度、歧义身份一律拒绝。
# 【安全修改指南（供人类与轻量 AI 阅读）】先运行 test_zenith_preload.py，再用原件重读所有行。任务条件是整个集合，不为每个难度多读一份资源。

from dataclasses import dataclass
from functools import lru_cache
from struct import Struct, iter_unpack, pack

SLOTS = ("Models", "Effects", "Animations", "Sounds", "Textures")
MAX_ROW = 8 * 1024 * 1024
EMPTY = ((), (), (), (), ())
WORD = Struct("<I")
MAX_CACHED_TEXT = 256


def require(ok, message):
    if not ok:
        raise ValueError(message)


def stage_hash(name):
    # SDBM 是每个 UTF-16 码元一步。SQLite 主键使用相同 32 位模式的有符号表示。
    require(name and "\0" not in name, "invalid stage id")
    value = 0
    for unit, in iter_unpack("<H", name.encode("utf-16le")):
        value = (value * 65599 + unit) & 0xFFFFFFFF
    if value >= (1 << 31):
        return value - (1 << 32)
    return value


@dataclass(frozen=True)
class Quest:
    name: str
    modes: tuple
    slots: tuple

    def empty(self):
        return Quest(self.name, self.modes, EMPTY)


@dataclass(frozen=True)
class Sector:
    name: str
    base: tuple
    quests: tuple

    def empty(self):
        return Sector(self.name, EMPTY, tuple(q.empty() for q in self.quests))

    def resources(self):
        for category in self.base:
            yield from category
        for quest in self.quests:
            for category in quest.slots:
                yield from category


class Reader:
    def __init__(self, blob):
        require(isinstance(blob, bytes) and 0 < len(blob) <= MAX_ROW, "invalid binary length")
        self.blob = blob
        self.at = 0

    def take(self, length):
        start = self.at
        self.at += length
        require(start <= self.at <= len(self.blob), "preload boundary")
        return self.blob[start:self.at]

    def count(self, limit=65536):
        end = self.at + WORD.size
        require(end <= len(self.blob), "preload boundary")
        value, = WORD.unpack_from(self.blob, self.at)
        self.at = end
        require(value <= limit, "count too large")
        return value

    def string(self):
        n = self.count(4096)
        require(n > 0, "missing NUL terminator")
        value = self.take(2 * n).decode("utf-16le")
        require(value.find("\0") == len(value) - 1, "invalid preload string")
        return value[:-1]

    def strings(self):
        return tuple(self.string() for _ in range(self.count()))

    def element(self):
        return tuple(self.strings() for _ in SLOTS)

    def sector(self):
        name = self.string()
        require(name != "", "missing sector name")
        base = self.element()
        quests = []
        for _ in range(self.count(4096)):
            quests.append(Quest(self.string(), self.strings(), self.element()))
        require(len({q.name for q in quests}) == len(quests), "ambiguous quest")
        return Sector(name, base, tuple(quests))

    def finish(self):
        require(len(self.blob) == padded_size(self.at), "non-canonical capacity")
        require(not any(self.blob[self.at:]), "nonzero trailing payload")


def stage_identity(key, blob):
    # 只读到出生门。扇区、门和触发图的全结构由服务端关卡工具另外核验。
    src = Reader(blob)
    kind = src.string()
    require(kind in {"STAGE", "PVP", "VILLAGE", "PVP_LOBBY"}, "unexpected StageList row type")
    name = src.string()
    require(key == stage_hash(name), "SDBM mismatch")
    for _ in range(4):
        src.string()
    src.take(52)
    start = src.string()
    require(start, "missing start sector")
    return kind, name, start


def decode_stage(blob):
    src = Reader(blob)
    count = src.count(4096)
    require(count, "empty stage")
    sectors = tuple(src.sector() for _ in range(count))
    require(len({s.name for s in sectors}) == count, "ambiguous sector")
    src.finish()
    return sectors


def padded_size(used):
    return max(1024, 1 << (used - 1).bit_length())


def encoded_text(text):
    require("\0" not in text, "embedded NUL")
    raw = text.encode("utf-16le") + b"\x00\x00"
    require(len(raw) <= 8192, "string too long")
    return WORD.pack(len(raw) // 2) + raw


# 常见资源路径跨关重复。只缓存已验证的短字符串，限制跨关驻留内存。
@lru_cache(maxsize=4096)
def cached_text(text):
    return encoded_text(text)


def write_string(out, text):
    if len(text) > MAX_CACHED_TEXT:
        out.extend(encoded_text(text))
    else:
        out.extend(cached_text(text))


def write_strings(out, values):
    out.extend(pack("<I", len(values)))
    for value in values:
        write_string(out, value)


def write_element(out, element):
    require(len(element) == len(SLOTS), "wrong category count")
    for entries in element:
        write_strings(out, entries)


def padded(out):
    capacity = padded_size(len(out))
    require(capacity <= MAX_ROW, "repacked stage too large")
    return bytes(out).ljust(capacity, b"\0")


def verify_class(blob):
    decoder = Reader(blob)
    slots = decoder.element()
    decoder.finish()
    out = bytearray()
    write_element(out, slots)
    require(padded(out) == blob, "class preload changed")
    return sum(map(len, slots))


def encode_stage(sectors):
    out = bytearray(pack("<I", len(sectors)))
    for sector in sectors:
        write_string(out, sector.name)
        write_element(out, sector.base)
        out.extend(pack("<I", len(sector.quests)))
        for quest in sector.quests:
            write_string(out, quest.name)
            write_strings(out, quest.modes)
            write_element(out, quest.slots)
    return padded(out)


def split_by_entry(sectors, start):
    require(sum(s.name == start for s in sectors) == 1, "missing or ambiguous start")
    now = []
    later = []
    for sector in sectors:
        if sector.name == start:
            now.append(sector)
            later.append(sector.empty())
        else:
            now.append(sector.empty())
            later.append(sector)
    return tuple(now), tuple(later)


def joined(now, later, start):
    require(len(now) == len(later), "sector count changed")
    output = []
    for head, tail in zip(now, later):
        if head.name == start:
            require(tail == head.empty(), "deferred bootstrap data")
            output.append(head)
        else:
            require(head == tail.empty(), "wrong deferred data")
            output.append(tail)
    require(sum(s.name == start for s in output) == 1, "entry mismatch")
    return tuple(output)
