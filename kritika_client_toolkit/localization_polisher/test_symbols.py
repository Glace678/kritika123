# 【模块职责】验证静态作者符号的分组规则，不验证字体、缺字替换或语言翻译。
# 【上游入口与下游输出】合成词条和原件摘要作为 unittest 夹具；不依赖或输出游戏资源。
# 【线程模型与不变量】每行纳入一个理由；符号重复和前后位置不能被集合化。
# 【安全修改指南（供人类与轻量 AI 阅读）】保留已修改、缺键、排序、重复和修订不匹配的独立反例。

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .flash import Dictionary
from .symbols import groups, source_rows


class SymbolTests(unittest.TestCase):
    def test_exact_same_key_and_order_only(self):
        values = {
            "match": "甲□○□",
            "order": "甲□○□",
            "repeat": "甲□□",
            "changed": "甲□",
            "missingKo": "甲□",
            "missingCn": "甲□",
        }
        cn = dict(values)
        cn["changed"] = "乙□"
        del cn["missingCn"]
        ko = {
            "match": "가□○□",
            "order": "가○□□",
            "repeat": "가□",
            "changed": "가□",
            "similarSibling": "가□",
            "missingCn": "가□",
        }
        self.assertEqual(groups(values, cn, ko), {
            "sameKeySameSymbols": {"match"},
            "orderedSymbolsDiffer": {"order", "repeat"},
            "candidateChineseValueChanged": {"changed"},
            "missingOriginalChineseKey": {"missingCn"},
            "missingOriginalKoreanKey": {"missingKo"},
        })

    def test_revision_is_pinned(self):
        raw = 'tr "A" = "甲□"\r\ntr "B" = "乙□"\r\n'.encode()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "original.txt"
            path.write_bytes(raw)
            digest = sha256(raw).hexdigest()
            self.assertEqual(source_rows(path, digest, {"A"}), {"A": "甲□"})
            path.write_bytes(raw.replace(b"A", b"C"))
            with self.assertRaisesRegex(ValueError, "revision mismatch"):
                source_rows(path, digest, {"A"})

    def test_no_change_to_original_box_count(self):
        for enabled in (False, True):
            candidate = Dictionary(enabled)
            candidate.row('tr "A" = "甲○"\r\n'.encode())
            candidate.row('tr "B" = "乙□□"\r\n'.encode())
            self.assertEqual(candidate.summary()["explicitBoxRows"], 1)
            if enabled:
                self.assertEqual(candidate.box_values, {"B": "乙□□"})
            else:
                self.assertIsNone(candidate.box_values)


if __name__ == "__main__":
    unittest.main()
