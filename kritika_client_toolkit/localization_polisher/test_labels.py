# 【模块职责】检查界面名补全不替换占位符、不改影片，也不把未调用的候选词条计入结果。
# 【上游入口与下游输出】普通 unittest，自制指令和界面片段，不用运行游戏或播放影片。
# 【线程模型与不变量】影片必须匹配版本且触发词条真实存在。不同来源不可覆盖同一键。
# 【安全修改指南（供人类与轻量 AI 阅读）】未拿到运行时可见性证据前不要宣称显示已修复。

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import labels
from .movie import Inventory
from .test_movie import record, swf, tag


class LabelTest(unittest.TestCase):
    def test_without_ui(self):
        prior = {"Test": "测例"}
        result, receipt = labels.include(None, prior)
        self.assertEqual((result, receipt), (prior, {}))

    def test_reject_untrusted_new_movie(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "Input.swf"
            data = swf(b"")
            path.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "length"):
                labels.original(path)
            self.assertEqual(path.read_bytes(), data)

    def test_unused_pool_does_not_count(self):
        data = record(136, b"\x01\0UiAs.Common.Unknown\0") + b"\0"
        action = Inventory(swf(tag(12, data))).actions
        self.assertIn("UiAs.Common.Unknown", action.words)
        self.assertEqual(action.uses, {})
        with self.assertRaisesRegex(ValueError, "Unreferenced"):
            labels.checked_names(action.uses)

    def test_no_direct_candidates(self):
        references = dict.fromkeys(labels.NAMES, 1)
        with self.assertRaisesRegex(ValueError, "Missing direct"):
            labels.checked_names(references)

    def test_names_have_no_dynamic_suffix(self):
        self.assertEqual(len(labels.NAMES), 48)
        self.assertEqual(len(labels.DIRECT), 37)
        self.assertFalse(any(key.endswith(".") for key in labels.NAMES))


if __name__ == "__main__":
    unittest.main()
