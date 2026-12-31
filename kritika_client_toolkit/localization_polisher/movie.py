# 【模块职责】只读解析 SWF 声明长度、帧头、标签和旧版界面常量，不启动播放器。
# 【上游入口与下游输出】静态核查入口读取完整 Main.swf 和字体库，按标签边界汇总字符串与字体。
# 【线程模型与不变量】单线程受限解压，禁止忽略尾随字节、未闭合记录或缺失的常量索引。
# 【安全修改指南（供人类与轻量 AI 阅读）】新标签只在明示结构后纳入覆盖范围；常量被引用不等于用户能看到。

from collections import Counter
from hashlib import sha256
import zlib

from .typefaces import font


LIMIT = 96 * 1024 * 1024
PUSH_FIELDS = {1: 4, 2: 0, 3: 0, 4: 1, 5: 1, 6: 8, 7: 4}


class Cursor:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def remaining(self):
        return len(self.data) - self.pos

    def take(self, count):
        if count < 0 or count > self.remaining():
            raise ValueError("SWF record outside range")
        start = self.pos
        self.pos += count
        return self.data[start:self.pos]

    def number(self, size):
        return int.from_bytes(self.take(size), "little")

    def string(self):
        end = self.data.index(0, self.pos)
        word = self.take(end - self.pos)
        self.take(1)
        return word.decode("utf-8")

    def finish(self):
        if self.remaining():
            raise ValueError("Unexpected bytes after record")


def movie(raw):
    if len(raw) < 12 or len(raw) > LIMIT:
        raise ValueError("SWF size")
    expected = int.from_bytes(raw[4:8], "little")
    if not 12 < expected <= LIMIT:
        raise ValueError("SWF expansion")
    payload = raw[8:]
    if raw[:3] in (b"CWS", b"CFX"):
        decoder = zlib.decompressobj()
        payload = decoder.decompress(payload, expected - 7)
        if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError("SWF frame incomplete or overlong")
    elif raw[:3] not in (b"FWS", b"GFX"):
        raise ValueError("Unsupported Flash stream")
    if len(payload) != expected - 8:
        raise ValueError("Declared SWF size mismatch")
    bits = payload[0] >> 3
    cursor = Cursor(payload)
    cursor.take((5 + 4 * bits + 7) // 8)
    cursor.take(4)
    return cursor


class SwfTagError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def movie_tags(cursor, *, max_tags=None):
    """Yield tags in file order, counting Sprite and End records at every level."""
    stack = [cursor]
    seen = 0
    while stack:
        current = stack[-1]
        if not current.remaining():
            raise SwfTagError("missing_swf_end", "Missing SWF End tag")
        head = current.number(2)
        tag, size = head >> 6, head & 63
        if size == 63:
            size = current.number(4)
        record = Cursor(current.take(size))
        seen += 1
        if max_tags is not None and seen > max_tags:
            raise ValueError("SWF tag count exceeds limit")
        if tag == 0:
            record.finish()
            current.finish()
            stack.pop()
        elif tag == 39:
            if len(stack) > 32:
                raise SwfTagError("sprite_nesting", "SWF sprite nesting exceeded limit")
            record.take(4)
            stack.append(record)
        # Only leaf payloads belong to callers; the walker owns each sprite cursor.
        if tag in (0, 39):
            yield tag, None
        else:
            yield tag, record


class Actions:
    def __init__(self):
        self.words = Counter()
        self.uses = Counter()
        self.pool = []
        self.direct = 0
        self.references = 0
        self.records = 0

    def pool_values(self, body):
        amount = body.number(2)
        pool = [body.string() for _ in range(amount)]
        body.finish()
        self.pool = pool
        self.words.update(pool)

    def push(self, body):
        while body.remaining():
            self.push_value(body, body.number(1))

    def push_value(self, body, kind):
        if not kind:
            value = body.string()
            self.words[value] += 1
            self.uses[value] += 1
            self.direct += 1
            return
        if kind in (8, 9):
            index = body.number(kind - 7)
            if index >= len(self.pool):
                raise ValueError("Unresolved pool index")
            self.references += 1
            self.uses[self.pool[index]] += 1
            return
        if kind not in PUSH_FIELDS:
            raise ValueError("Unsupported ActionPush variant")
        body.take(PUSH_FIELDS[kind])

    def read(self, block):
        self.pool = []
        while block.remaining():
            kind = block.number(1)
            self.records += 1
            if self.records > 4_000_000:
                raise ValueError("Too many action records")
            if not kind:
                block.finish()
                return
            if kind < 128:
                continue
            body = Cursor(block.take(block.number(2)))
            if kind == 0x88:
                self.pool_values(body)
            elif kind == 0x96:
                self.push(body)
        raise ValueError("Action stream has no terminator")


class Inventory:
    def __init__(self, raw, points=None):
        self.points = points
        self.digest = sha256(raw).hexdigest()
        self.head = raw[:3].decode("ascii")
        self.tags = Counter()
        self.actions = Actions()
        self.fonts = {}
        self.total = 0
        for tag, payload in movie_tags(movie(raw), max_tags=1_000_000):
            self.total += 1
            self.tags[tag] += 1
            self.inspect(tag, payload)

    def inspect(self, tag, payload):
        if tag in (12, 59):
            if tag == 59:
                payload.take(2)
            self.actions.read(payload)
            return
        if tag not in (48, 75):
            return
        identity, face = font(payload, tag, self.points)
        if identity in self.fonts:
            raise ValueError("Duplicate font character identifier")
        self.fonts[identity] = face

    def receipt(self):
        actions = self.actions
        return {
            "sha256": self.digest, "format": self.head, "tags": self.tags,
            "actionRecords": actions.records, "literalPushes": actions.direct,
            "constantReferences": actions.references, "distinct": len(actions.words),
            "literalOccurrences": sum(actions.words.values()),
            "pushedDistinct": len(actions.uses), "pushedOccurrences": sum(actions.uses.values()),
            "fonts": [face.summary() for face in self.fonts.values()],
        }
