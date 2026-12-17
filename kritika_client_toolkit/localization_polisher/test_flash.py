# 【模块职责】独立验证字表、常量和字形候选分别计数，不把文字和运行时字形混为一谈。
# 【上游入口与下游输出】用自写字节夹具测试文本映射、前缀和字体重复输入，不依赖游戏文件。
# 【线程模型与不变量】同名词条不可追加，同份字体不可累加，命令候选单列。
# 【安全修改指南（供人类与轻量 AI 阅读）】每新增一种字形来源须保留无字形、代码缺口及非 BMP 控制。

from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .flash import Dictionary, coverage, fingerprint, fonts, literals
from .test_movie import make_font, swf, tag


class FlashTests(unittest.TestCase):
    def test_prefix_is_not_a_match(self):
        usage = Counter({"UiAs.Window.": 2, "UiAs.Text": 4, "UiAs.Misc": 5, "/\u3131": 7})
        result = literals(usage, {"UiAs.Window.N", "UiAs.Text"})
        self.assertEqual(result["keyPushSites"], 11)
        self.assertEqual(result["exactKeys"], 1)
        self.assertEqual(result["missingExact"]["count"], 2)
        self.assertEqual(result["prefixWithChildren"]["count"], 1)
        self.assertEqual(result["slashControlCandidates"]["count"], 1)

    def test_fingerprint_boundaries(self):
        self.assertNotEqual(fingerprint(["ab", "c"]), fingerprint(["a", "bc"]))
        self.assertEqual(fingerprint({3, 5}), fingerprint([5, 3]))

    def test_dictionary_repeated_key(self):
        item = Dictionary()
        raw = 'tr "K" = "甲□□"\r\n'.encode()
        item.row(raw)
        self.assertEqual(item.explicit_boxes, 1)
        self.assertEqual(item.points[0x25a1], 2)
        with self.assertRaises(ValueError):
            item.row(raw)

    def test_supplementary_code_point(self):
        data = coverage(Counter([ord("甲"), 0x20000, 0x20000]), {ord("甲")})
        self.assertEqual(data["outsideBmp"], 1)
        self.assertEqual(data["missingCjkRanges"]["count"], 1)
        self.assertEqual(data["missingOccurrences"], 2)

    def test_empty_is_not_a_fallback(self):
        result = fonts([], Counter())
        self.assertEqual(result["staticNameMatches"], [])

    def test_face_and_duplicate(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test.swf"
            path.write_bytes(swf(tag(75, make_font())))
            points = Counter([ord("甲"), ord("乙")])
            result = fonts([path], points)
            self.assertEqual(result["staticNameMatches"], [])
            face = result["files"][0]["perFace"][0]
            self.assertEqual(face["codes"]["missing"]["count"], 1)
            self.assertEqual(face["shapeCandidates"]["missing"]["count"], 1)
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                fonts([path, path], points)


if __name__ == "__main__":
    unittest.main()
