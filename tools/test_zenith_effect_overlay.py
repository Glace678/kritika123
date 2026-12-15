# 【模块职责】用纯合成场景独立描述 FE126 特效布局，检验可逆插入与失配拒绝。
# 【上游入口与下游输出】对规划器使用的同一成品路径调用内存编译器，复核后续区块、身份哈希、变换及回滚。
# 【线程模型与不变量】不依赖商业文件，不回写原件；现有特效与未知区块不能丢字节。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增一种属性或布局时补一对正反例；禁止用编译器自身生成预期翻译后的坐标。

from hashlib import sha256
from struct import pack, pack_into
import unittest

from p9_map_water_unlocker import Map
from p9_sb4 import Entry, Node, chunk_name_hash as key
from zenith_effect_map import emitters, one
from zenith_effect_overlay import Insert, audit, build, check_record_header, restore, text_end


def field(name, pos, child=0):
    return Entry(key(name), 1, (pos,), (child,))


def header(name, version=0):
    return pack("<III", key(name), version, 0)


def text(value):
    encoded = (value + "\0").encode("utf-16le")
    return pack("<I", len(encoded)) + encoded


def properties(buf, channel):
    buf.extend(pack("<III", 0x198CE8E, 0, 0))
    index = field("item", len(buf))
    buf.extend(header("pair"))
    tag = field("key", len(buf))
    buf.extend(text(channel))
    value = field("value", len(buf))
    buf.extend(text("Low"))
    return Node([index], [Node([tag, value], [])])


def emitter(buf, z, channel):
    buf.extend(header("Effect", 1))
    file = field("Filename", len(buf))
    buf.extend(text("/effect/lamp.effectinfo"))
    identity = Entry(0x6844D, 1, (len(buf),), (0,))
    buf.extend(text(""))
    pose = field("Orientation", len(buf))
    buf.extend(header("float4x4"))
    rows = [field(f"Row{i + 1}", len(buf) + 16 * i) for i in range(4)]
    buf.extend(pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 2, 1, z, 1))
    a = Entry(0x1F90C23, 1, (len(buf),), (1,))
    color = field("Color", len(buf) + 4, 1)
    b = Entry(0x2D8773A, 1, (len(buf) + 20,), (1,))
    c = Entry(0x26BECC3, 1, (len(buf) + 24,), (1,))
    buf.extend(pack("<7f", 0, 1, 1, 1, 1, 0, 1))
    flags = field("Properties", len(buf), 1)
    items = properties(buf, channel)
    return Node([file, identity, pose, a, color, b, c, flags], [Node(rows, []), items])


def fixture(channel="Performance", active=False):
    buf = bytearray(pack("<II", 0xFE126, 0) + header("ExportedMap"))
    effects = field("ExportedEffect", len(buf))
    buf.extend(header("ExportedEffect", 1))
    container = field("Effects", len(buf))
    buf.extend(header("array"))
    starts, children = [], []
    for pos in (0, 16):
        starts.append(len(buf))
        children.append(emitter(buf, pos, channel))
    vector = Entry(key("item"), 2, tuple(starts), (0, 1))
    items = Node([vector], children)
    env = field("ExportedEnvironment", len(buf), 1)
    buf.extend(header("ExportedEnvironment"))
    sibling = field("Effects", len(buf))
    buf.extend(header("array"))
    tail = field("Other", len(buf))
    buf.extend(b"retained sibling!")
    optional = [field("extra", tail.vec_a[0])] if active else []
    environment = Node([sibling, tail], [Node(optional, [])])
    root = Node([effects, env], [Node([container], [items]), environment])
    pack_into("<I", buf, 4, len(buf))
    return bytes(buf) + root.dump()


def digest(raw):
    return sha256(raw).hexdigest()


class OverlayCase(unittest.TestCase):
    def setUp(self):
        self.src = fixture()
        self.plan = [Insert(1, (4, 2, -11)), Insert(0, (-16, 5, 3))]

    def test_two_independent_offsets_and_exact_undo(self):
        packed = build(self.src, digest(self.src), self.plan)
        result = Map(packed)
        rows = list(emitters(result))
        self.assertEqual([r["xyz"] for r in rows], [(2, 1, 0), (2, 1, 16), (4, 2, -11), (-16, 5, 3)])
        old = one(Map(self.src).root, "ExportedEnvironment")
        step = old - 44
        self.assertEqual(one(result.root, "ExportedEnvironment"), old + step)
        pos = one(result.root.child("ExportedEnvironment"), "Other")
        self.assertEqual(result.body[pos:], b"retained sibling!")
        self.assertEqual(restore(packed, digest(packed), digest(self.src), 2), self.src)

    def test_high_level_reparse(self):
        additions = [{"support": {"template": 0}, "xyz": (4, 2, -12), "effect": "effect/lamp.effectinfo"}]
        self.assertEqual(audit(Map(self.src), additions)["restored"], digest(self.src))
        additions[0]["effect"] = "effect/other.effectinfo"
        with self.assertRaises(ValueError):
            audit(Map(self.src), additions)

    def test_sparse_boundary_and_nonfinite(self):
        bad = [Insert(0, (1, 3, 0)), Insert(0, (2, 1, -3)), Insert(1, (1, 99, float("nan")))]
        bad.extend([Insert(-1, (4, 3, 92)), Insert(0, (1.000000001, 2, 100))])
        for point in bad:
            with self.assertRaises(ValueError):
                build(self.src, digest(self.src), [point])
        with self.assertRaises(ValueError):
            build(self.src, digest(self.src), self.plan + self.plan)

    def test_provenance_and_extent(self):
        for malformed in [fixture("unknown"), fixture(active=True)]:
            with self.assertRaises(ValueError):
                build(malformed, digest(malformed), self.plan)
        view = Map(self.src)
        view.root.child("ExportedEnvironment").field("Other").vec_a = (70,)
        damaged = view.dump()
        with self.assertRaises(ValueError):
            build(damaged, digest(damaged), self.plan)
        with self.assertRaises(ValueError):
            build(self.src, digest(damaged), self.plan)

    def test_record_header_and_string_bounds(self):
        raw = header("pair")
        check_record_header(raw, 0, key("pair"))
        for source, start in ((raw, -12), (raw, 1), (raw[:-1], 0), (header("pair", 3), 0)):
            with self.assertRaises(ValueError):
                check_record_header(source, start, key("pair"))
        data = text("flame")
        self.assertEqual(text_end(data, 0, len(data)), ("flame", len(data)))
        for at, until in ((-1, 12), (0, 3), (0, len(data) + 1), (len(data), len(data))):
            with self.assertRaises(ValueError):
                text_end(data, at, until)

    def test_rollback_refuses_other_version_or_truncation(self):
        data = build(self.src, digest(self.src), self.plan)
        with self.assertRaises(ValueError):
            restore(data, digest(data), digest(self.src), 1)
        with self.assertRaises(ValueError):
            restore(data[:-1], digest(data), digest(self.src), 2)
        with self.assertRaises(ValueError):
            restore(data, digest(data), digest(self.src), 4)


if __name__ == "__main__":
    unittest.main()
