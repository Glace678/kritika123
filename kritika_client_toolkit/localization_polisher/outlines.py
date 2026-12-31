"""【模块职责】按字形位流核算封闭且有面积的轮廓，区分空槽、空白符、缺码与实际绘制。
【上游入口与下游输出】读取单字 SHAPE；按直线和二次曲线积分累加，不保存或输出字形坐标。
【线程模型与不变量】单线程，坐标与面积全程整数，以 6 倍有向面积避免舍入。无全局缓存。
【安全修改指南（供人类与轻量 AI 阅读）】不能把几何非空当作显示成功；新格式先用独立夹具逐位验证。
"""
from collections import Counter
from dataclasses import dataclass


class Bits:
    def __init__(self, raw):
        self.raw = raw
        self.offset = 0

    def take(self, width):
        end = self.offset + width
        if end > len(self.raw) * 8:
            raise ValueError("Truncated glyph shape")
        stop = (end + 7) // 8
        word = int.from_bytes(self.raw[self.offset // 8:stop], "big")
        self.offset = end
        return (word >> (stop * 8 - end)) & ((1 << width) - 1)

    def signed(self, width):
        number = self.take(width)
        if width and number >= 1 << (width - 1):
            number -= 1 << width
        return number

    def end(self):
        remaining = len(self.raw) * 8 - self.offset
        if remaining >= 8 or self.take(remaining):
            raise ValueError("Trailing glyph bits")


def read_rect_twips(cursor) -> tuple[int, int, int, int]:
    if not cursor.remaining():
        raise ValueError("Missing SWF RECT")
    nbits = cursor.data[cursor.pos] >> 3
    reader = Bits(cursor.take((5 + 4 * nbits + 7) // 8))
    reader.take(5)
    return reader.signed(nbits), reader.signed(nbits), reader.signed(nbits), reader.signed(nbits)


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def shifted(origin, reader, width):
    return origin[0] + reader.signed(width), origin[1] + reader.signed(width)


def edge(reader, previous):
    straight = reader.take(1)
    width = reader.take(4) + 2
    if not straight:
        control = shifted(previous, reader, width)
        end = shifted(control, reader, width)
        area6 = 2 * (cross(previous, control) + cross(control, end)) + cross(previous, end)
        return end, area6
    if reader.take(1):
        end = shifted(previous, reader, width)
    elif reader.take(1):
        end = previous[0], previous[1] + reader.signed(width)
    else:
        end = previous[0] + reader.signed(width), previous[1]
    return end, 3 * cross(previous, end)


@dataclass
class Contour:
    anchor: tuple = (0, 0)
    point: tuple = (0, 0)
    fill0: int = 0
    fill1: int = 0
    area6: int = 0
    edges: int = 0
    closed: int = 0
    uncertain: int = 0

    def finish(self):
        if self.point != self.anchor:
            self.uncertain += 1
        elif self.area6:
            self.closed += 1
        self.area6 = 0

    def style(self, reader, flags, fills, lines):
        if flags & 16:
            raise ValueError("Unexpected new glyph style")
        if flags & 1:
            self.finish()
            self.point = shifted((0, 0), reader, reader.take(5))
            self.anchor = self.point
        if flags & 2:
            self.fill0 = reader.take(fills)
        if flags & 4:
            self.fill1 = reader.take(fills)
        if flags & 8 and reader.take(lines):
            raise ValueError("Unexpected glyph line style")
        if self.fill0 > 1 or self.fill1 > 1:
            raise ValueError("Unexpected glyph fill index")

    def add(self, reader):
        self.point, value = edge(reader, self.point)
        self.edges += 1
        if self.fill0 == self.fill1:
            self.uncertain += 1
        self.area6 += (self.fill1 - self.fill0) * value


def observe(raw):
    if not raw:
        return "absent", 0
    reader = Bits(raw)
    fills = reader.take(4)
    lines = reader.take(4)
    contour = Contour()
    while True:
        if reader.take(1):
            contour.add(reader)
            continue
        flags = reader.take(5)
        if not flags:
            break
        contour.style(reader, flags, fills, lines)
    contour.finish()
    reader.end()
    if contour.uncertain:
        return "uncertain", contour.edges
    if not contour.closed:
        return "zero", contour.edges
    return "ink", contour.edges


def measure(data, start, offsets, codes, points):
    result = Counter()
    covered = set()
    seen = set()
    for index, code in enumerate(codes):
        if code not in points:
            continue
        if code in seen:
            raise ValueError("Ambiguous character binding")
        seen.add(code)
        raw = data[start + offsets[index]:start + offsets[index + 1]]
        state, count = observe(raw)
        result[state] += 1
        result["edges"] += count
        if state == "ink":
            covered.add(code)
    return covered, dict(result)


def spacing(code):
    return chr(code).isspace() or code == 0x200B
