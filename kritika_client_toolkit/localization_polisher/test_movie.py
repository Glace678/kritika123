# 【模块职责】独立短字节夹具核对旧版界面常量与嵌入字形，不含商业字库。
# 【上游入口与下游输出】unittest 调用静态标签读取器，验证原始与压缩的同一合成影片。
# 【线程模型与不变量】仅读本测试内生成的字节，代码表与布局严格绑定。
# 【安全修改指南（供人类与轻量 AI 阅读）】增加格式必须保留过长、截断和索引超界拒绝。

from struct import pack
import unittest
import zlib

from .movie import Inventory, SwfTagError, movie, movie_tags


def tag(kind, content):
    return pack("<HI", 64 * kind + 63, len(content)) + content


def record(kind, content):
    return pack("<BH", kind, len(content)) + content


def swf(tags, packed=False):
    payload = b"\x08\0\0\x0c\x01\0" + tags + b"\0\0"
    mark = b"FWS"
    length = len(payload) + 8
    if packed:
        mark = b"CWS"
        payload = zlib.compress(payload)
    return mark + pack("<BI", 8, length) + payload


def make_font(wide=False, first=4):
    flags = 4
    layout = pack("<HH", first, 7)
    if wide:
        layout = pack("<II", first + 4, 11)
        flags += 8
    return pack("<HBBB", 7, flags, 0, 1) + b"M\x01\0" + layout + b"\x10\x0b\0" + "甲".encode("utf-16-le")


class MovieTests(unittest.TestCase):
    def test_action_pool_and_constant_reference(self):
        block = record(136, "\x01\0中文\0".encode())
        block += record(150, b"\x08\0\x09\0\0\0UiAs.Test\0") + b"\0"
        tags = tag(59, b"\x01\0" + block)
        for compressed in (False, True):
            actions = Inventory(swf(tags, compressed)).actions
            self.assertEqual(dict(actions.words), {"中文": 1, "UiAs.Test": 1})
            self.assertEqual(actions.references, 2)
            self.assertEqual(dict(actions.uses), {"中文": 2, "UiAs.Test": 1})

    def test_all_push_value_types_preserve_the_next_literal(self):
        pool = record(136, b"\x01\0Pool\0")
        scalars = b"".join(bytes([kind]) + bytes(size) for kind, size in
                           ((1, 4), (2, 0), (3, 0), (4, 1), (5, 1), (6, 8), (7, 4)))
        values = scalars + b"\x08\0\x09\0\0\0Literal\0"
        result = Inventory(swf(tag(12, pool + record(150, values) + b"\0")))
        actions = result.actions
        self.assertEqual(dict(actions.words), {"Pool": 1, "Literal": 1})
        self.assertEqual(dict(actions.uses), {"Pool": 2, "Literal": 1})
        self.assertEqual((actions.direct, actions.references, actions.records), (1, 2, 3))

    def test_unknown_push_and_truncated_scalars(self):
        for raw in (b"\x0a", b"\x01\0\0\0", b"\x06" + bytes(7)):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                Inventory(swf(tag(12, record(150, raw) + b"\0")))

    def test_sprite_scope(self):
        nested = tag(12, record(150, b"\0UiAs.Example\0") + b"\0")
        result = Inventory(swf(tag(39, b"\x01\0\x01\0" + nested + b"\0\0")))
        self.assertEqual(result.actions.words["UiAs.Example"], 1)

    def test_tag_budget_covers_containers_and_ends(self):
        wrapped = tag(39, b"\x01\0\x01\0" + tag(9, b"RGB") + b"\0\0")
        tags = [(kind, body.take(body.remaining()) if body is not None else None)
                for kind, body in movie_tags(movie(swf(wrapped)), max_tags=4)]
        self.assertEqual(tags, [(39, None), (9, b"RGB"), (0, None), (0, None)])
        with self.assertRaises(ValueError):
            list(movie_tags(movie(swf(wrapped)), max_tags=3))

    def test_sprite_depth_accepts_last_level_and_reports_next_level(self):
        nested = tag(9, b"RGB")
        for depth in range(1, 34):
            nested = tag(39, b"\x01\0\x01\0" + nested + b"\0\0")
            if depth == 32:
                self.assertEqual(Inventory(swf(nested)).tags[39], 32)
            if depth == 33:
                with self.assertRaises(SwfTagError) as error:
                    Inventory(swf(nested))
                self.assertEqual(error.exception.code, "sprite_nesting")

    def test_fonts(self):
        for wide in (False, True):
            face = Inventory(swf(tag(75, make_font(wide)))).fonts[7]
            self.assertEqual(face.recorded, {ord("甲")})

    def test_duplicate_face(self):
        with self.assertRaises(ValueError):
            Inventory(swf(tag(48, make_font()) + tag(75, make_font())))

    def test_order(self):
        with self.assertRaises(ValueError):
            Inventory(swf(tag(75, make_font(False, 8))))

    def test_declared_size(self):
        data = swf(b"", True)
        for blob in (data[:-1], data + data, data[:4] + pack("<I", 0x7fffffff) + data[8:]):
            with self.assertRaises(ValueError):
                Inventory(blob)

    def test_pool_scope_and_unbounded_string(self):
        for raw in [b"\x08\0", b"\x09\0\0", b"\0a", b"\x01\0\0"]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                Inventory(swf(tag(12, record(150, raw) + b"\0")))
