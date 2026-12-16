# 【模块职责】对旧骨骼读取器做独立正例、截断、错误层级和矩阵检查。
# 【上游入口与下游输出】unittest 合成结构数据，不携带游戏字节或用户路径。
# 【线程模型与不变量】纯内存单进程；每次试验使用新的输入，失败不能返回部分骨架。
# 【安全修改指南】保持固定数值标签和独立封套写法，不从被测解码器读取测试期望。

from struct import pack
import unittest

from zenith_legacy_bones import read_bone


def record(tag, data):
    return pack("<II", tag, len(data)) + data


def table(tag, rows):
    payload = b"".join(record(0x5CBD3, row) for row in rows)
    return record(tag, pack("<III", 0x42393C, 0, 0) + payload)


def transform(value=1.0, tail=1.0):
    basis = [(value, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (3.0, 2.0, 1.0, tail)]
    rows = b"".join(record(0x95E36 + i, pack("<4f", *v)) for i, v in enumerate(basis))
    return pack("<III", 0x589C90, 0, 0) + rows


def sample(labels=("A\0", "B\0"), parents=(-1, 0), transforms=None, subcode=3, extra=None):
    if transforms is None:
        transforms = [transform(), transform()]
    if extra is None:
        extra = [b"\x00\x01", b"\x77\x44"]
    body = pack("<III", 0x1F8FCEE, 0, subcode)
    body += table(0xE386AA, [v.encode("utf-16le") for v in labels])
    body += table(0xD3BE6D, transforms)
    body += table(0xE9A157, [pack("<i", i) for i in parents])
    body += table(0x357DAD6, extra)
    return pack("<I", 0xFE124) + record(0x1F8FCEE, body)


class LegacyTests(unittest.TestCase):
    def test_columns(self):
        rig = read_bone(sample())
        self.assertEqual(rig.labels, ("A", "B"))
        self.assertEqual(rig.parents, (-1, 0))
        self.assertEqual(rig.matrices[0][-4:], (3, 2, 1, 1))
        self.assertEqual(rig.extra_words[1], b"\x77\x44")
        self.assertEqual(rig.evidence()["runtime_visibility"], "unknown")
        self.assertFalse(rig.evidence()["formal_acceptance"])

    def test_multi_root(self):
        rig = read_bone(sample(parents=(-1, -1), subcode=2))
        self.assertEqual(rig.evidence()["roots"], 2)

    def test_all_truncations(self):
        body = sample()
        for i in range(len(body)):
            with self.subTest(size=i), self.assertRaises(ValueError):
                read_bone(body[:i])

    def test_lengths_and_tags(self):
        body = sample()
        for offset in (0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 44, 48):
            modified = body[:offset] + pack("<I", 0xFFFFFFFF) + body[offset + 4:]
            with self.subTest(at=offset), self.assertRaises(ValueError):
                read_bone(modified)
        for version in (0xFE125, 0xFE126):
            with self.assertRaises(ValueError):
                read_bone(pack("<I", version) + body[4:])
        with self.assertRaises(ValueError):
            read_bone(body + b"\x00")

    def test_ancestors(self):
        for values in ((0, 0), (1, 0), (-1, 1), (-1, -2), (-1,), ()):
            with self.subTest(values=values), self.assertRaises(ValueError):
                read_bone(sample(parents=values))

    def test_bad_names(self):
        cases = [("n", "x\0"), ("x\0", "x\0"), ("x\0", "z\0e\0"), ("a\0", "\0")]
        for values in cases:
            with self.assertRaises(ValueError):
                read_bone(sample(labels=values))

    def test_values(self):
        for invalid in (float("inf"), float("nan"), -float("inf")):
            with self.assertRaises(ValueError):
                read_bone(sample(transforms=[transform(invalid), transform()]))
        with self.assertRaises(ValueError):
            read_bone(sample(transforms=[transform(), transform(tail=0)]))
        with self.assertRaises(ValueError):
            read_bone(sample(extra=[b"", b"xx"]))


if __name__ == "__main__":
    unittest.main()
