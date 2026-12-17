"""【模块职责】合成字宽与字体映射演练，验证显示覆盖不改原始键值。
【上游入口与下游输出】unittest 调用纯函数及仅限私有目录的候选导出。
【线程模型与不变量】严格区分替换宽度与实际排版；不打开任何真实游戏文件。
【安全修改指南（供人类与轻量 AI 阅读）】增加语言或字体时保留未知宽度与路径冲突的负对照。
"""
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from . import typography as t


class Layout(unittest.TestCase):
    def test_width_metrics(self):
        values = ["T", "B", "Z", "", "%x%", "T<T>", "absent"]
        left = {ord("T"): 10, ord("B"): 10, ord("Z"): 20}
        right = {ord("T"): 11, ord("B"): 13, ord("Z"): 5}
        report = t.classify(values, left, right)
        self.assertEqual(report["counts"]["plainMeasured"], 3)
        self.assertEqual(report["counts"]["incompleteMetrics"], 1)
        self.assertEqual(report["counts"]["formattedOrBlank"], 3)
        self.assertEqual(report["counts"]["over10percent"], 1)
        self.assertEqual(report["counts"]["over25percent"], 1)
        self.assertEqual(report["deltaBasisPointsFloor"]["50"], 1000)
        self.assertEqual(report["deltaBasisPointsFloor"]["5"], -7500)

    def test_blank(self):
        self.assertEqual(t.classify([], {}, {})["deltaBasisPointsFloor"], {})
        with self.assertRaises(ValueError):
            t.payload(b"")

    def test_overlay(self):
        with tempfile.TemporaryDirectory() as location:
            source = Path(location) / "source" / "sample"
            source.parent.mkdir()
            tail = 'tr "Key" = "真实文字"\r\n\r\n'.encode()
            original = t.HEADER[0] + t.HEADER[1] + t.EXPECTED_MAP + tail
            source.write_bytes(original)
            self.assertEqual(t.payload(original), tail)
            self.assertEqual(list(t.labels(tail)), ["真实文字"])
            expected = t.HEADER[0] + t.BINDING + tail
            pin = sha256(expected).hexdigest()
            with self.assertRaises(ValueError):
                t.publish(source.parent / "output", [source], pin, tail)
            folder = Path(location) / "candidate"
            t.publish(folder, [source], pin, tail)
            line = folder / "Resource/Common/Database/FontConfig_zh-Hans.txt"
            self.assertEqual(line.read_bytes(), expected)
            self.assertEqual(source.read_bytes(), original)
            with self.assertRaises(FileExistsError):
                t.publish(folder, [source], pin, tail)

    def test_wrong_font(self):
        with tempfile.TemporaryDirectory() as location:
            font = Path(location) / "sample"
            font.write_bytes(b"not a typeface")
            with self.assertRaises(ValueError):
                t.read_face(font, t.ALTERNATE, t.FAMILY, None)


if __name__ == "__main__":
    unittest.main()
