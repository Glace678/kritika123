"""【模块职责】以独立合成的字形与积分恒等式验证轮廓测量。
【上游入口与下游输出】unittest 构造位流，核对三角形、曲边、零面积、缺码、空白和拒绝路径。
【线程模型与不变量】不读取字体文件，不依赖图形驱动。所有坐标均为测试整数。
【安全修改指南（供人类与轻量 AI 阅读）】位流由独立转换器生成；不能按输入长度直接认定可见。
"""
from collections import Counter
import unittest

from .flash import visible_coverage
from .outlines import Bits, edge, measure, observe

STYLE = "00010000" + "000100" + "1"
CLOSE = "000000"
LINE = "1100001"


def encoded(bits):
    size = (len(bits) + 7) // 8
    return int(bits.ljust(8 * size, "0"), 2).to_bytes(size, "big")


def small(x, y):
    return f"{x % 4:02b}{y % 4:02b}"


def straight(x, y):
    return LINE + small(x, y)


class Outlines(unittest.TestCase):
    def test_interior(self):
        shape = straight(1, 0) + straight(0, 1) + straight(-1, -1)
        self.assertEqual(observe(encoded(STYLE + shape + CLOSE)), ("ink", 3))

    def test_retraced_line(self):
        shape = straight(1, 0) + straight(-1, 0)
        blank = encoded(STYLE + shape + CLOSE)
        self.assertGreater(len(blank), 2)
        self.assertEqual(observe(blank), ("zero", 2))

    def test_open_path(self):
        self.assertEqual(observe(encoded(STYLE + straight(1, 1) + CLOSE)), ("uncertain", 1))

    def test_curve(self):
        curve = "100000" + small(1, 1) + small(1, -1)
        point, area6 = edge(Bits(encoded(curve[1:])), (0, 0))
        self.assertEqual(point, (2, 0))
        self.assertEqual(area6, -4)
        self.assertEqual(observe(encoded(STYLE + curve + straight(-2, 0) + CLOSE)), ("ink", 2))

    def test_spacing(self):
        points = Counter({32: 1, 0x200B: 3, 0x3000: 4, 0x25A1: 2, 0x2661: 5})
        report = visible_coverage(points, ({0x25A1}, {}))
        self.assertEqual(report["spacing"], 3)
        self.assertEqual(report["nonempty"], 1)
        self.assertEqual(report["examples"], [{"unicode": "U+2661", "occurrences": 5}])
        self.assertIsNone(report["visibleLabelProof"])

    def test_empty_record_and_bad_bits(self):
        self.assertEqual(observe(b""), ("absent", 0))
        self.assertEqual(observe(b"\x10\0"), ("zero", 0))
        for raw in (b"\x10", b"\x10\1", b"\x10\0\0", encoded(STYLE + "1101")):
            with self.assertRaises(ValueError):
                observe(raw)

    def test_duplicate_code(self):
        with self.assertRaises(ValueError):
            measure(b"", 0, [0, 0, 0], [11, 11], {11})


if __name__ == "__main__":
    unittest.main()
