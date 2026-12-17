# 【模块职责】核查 DefineFont2 / DefineFont3 字形代码表，不提取或分发字体数据。
# 【上游入口与下游输出】movie 给出单个有界字体标签，输出名称、字表与非空轮廓记录的数量。
# 【线程模型与不变量】严格区分代码存在、形状记录存在和真机渲染通过，三者不能替代。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增指令必须使用独立字体夹具检查偏移表和宽字节代码。

from dataclasses import dataclass

from .outlines import measure


@dataclass
class Typeface:
    name: str
    tag: int
    flags: int
    codes: list
    recorded: set
    inspected: tuple | None = None
    advances: tuple | None = None

    def summary(self):
        return {
            "name": self.name, "tag": self.tag, "flags": self.flags,
            "entries": len(self.codes), "distinct": len(set(self.codes)),
            "shapeRecords": len(self.recorded),
        }


def font(payload, tag, points=None):
    identity = payload.number(2)
    flags = payload.number(1)
    payload.take(1)
    name = payload.take(payload.number(1)).rstrip(b"\0").decode("utf-8")
    count = payload.number(2)
    width = 2
    if flags & 8:
        width = 4
    codesize = 1
    if flags & 4:
        codesize = 2
    if not count:
        empty = Typeface(name, tag, flags, [], set())
        if points is not None:
            empty.inspected = set(), {}
        return identity, empty
    start = payload.pos
    offsets = [payload.number(width) for _ in range(count + 1)]
    if offsets[0] != payload.pos - start or offsets != sorted(offsets):
        raise ValueError("Invalid glyph shape directory")
    payload.take(offsets[-1] - offsets[0])
    codes = [payload.number(codesize) for _ in range(count)]
    present = set()
    for index, code in enumerate(codes):
        if offsets[index + 1] - offsets[index] > 2:
            present.add(code)
    advances = None
    if flags & 128:
        payload.take(6)
        table = payload.take(2 * count)
        if points is not None:
            from struct import unpack
            advances = unpack(f"<{count}h", table)
        for _ in range(count):
            if not payload.remaining():
                raise ValueError("Missing glyph bounds")
            bits = payload.data[payload.pos] >> 3
            payload.take((5 + 4 * bits + 7) // 8)
        pairs = payload.number(2)
        payload.take(pairs * (2 * codesize + 2))
    payload.finish()
    face = Typeface(name, tag, flags, codes, present, advances=advances)
    if points is not None:
        face.inspected = measure(payload.data, start, offsets, codes, points)
    return identity, face
