# 【模块职责】检查新增中文映射的来源约束、小数及百分号，不包含原版游戏资源。
# 【上游入口与下游输出】通过 unittest 调用 pair、append 与区域优先排序。
# 【线程模型与不变量】键不允许覆盖原翻译，缺失字典不猜测。
# 【安全修改指南（供人类与轻量 AI 阅读）】测试拒绝与成功都必测，保持单位相同。

from hashlib import sha256
from io import BytesIO
import unittest

from .direct import Direct, pair, priority
from .polish import Polish, entry


def translated(key, value):
    return pair(key, {sha256(key.encode()).hexdigest(): value})


class DirectTests(unittest.TestCase):
    def test_numbers(self):
        valid = "增加 10%，持续 8 秒"
        self.assertEqual(translated("8초 10%", valid), valid)
        with self.assertRaises(ValueError):
            translated("8초 10%", "增加 8%，持续 10 秒")
        with self.assertRaises(ValueError):
            translated("等级 70.1", "等级 70.10")

    def test_decimal_percent_and_sign_stay_bound_to_the_same_effect(self):
        original = "1.5% 2.5초"
        valid = "持续 2.5 秒，提升 1.5%"
        self.assertEqual(translated(original, valid), valid)
        with self.assertRaisesRegex(ValueError, "Changed percentage"):
            translated(original, "持续 1.5 秒，提升 2.5%")
        with self.assertRaisesRegex(ValueError, "Changed percentage"):
            translated("-2.5% 8초", "持续 8 秒，提升 2.5%")
        self.assertEqual(translated("−2.5% 8초", "持续 8 秒，−2.5％"), "持续 8 秒，−2.5％")
        self.assertEqual(translated("7-9% 5초", "7～9% 持续 5 秒"), "7～9% 持续 5 秒")

    def test_lists_are_not_thousands(self):
        self.assertEqual(translated("1,2 세트", "套装 1、2"), "套装 1、2")
        with self.assertRaises(ValueError):
            translated("1,2 세트", "套装 12")
        self.assertEqual(translated("80프로보상", "80% 奖励"), "80% 奖励")
        with self.assertRaises(ValueError):
            translated("80프로보상", "80 点奖励")

    def test_absent_or_invalid(self):
        with self.assertRaises(ValueError):
            pair("unknown", {})
        for value in ['"乙', "乙\n", "미", ""]:
            with self.assertRaises(ValueError):
                translated("X", value)

    def test_cn_first(self):
        names = ["Quest.xml", "A.xml", "Quest_CN.xml"]
        self.assertEqual(sorted(names, key=priority)[0], names[2])

    def test_untouched_existing_key(self):
        scanner = Polish()
        scanner.translate(b'tr "first" = "original"\r\n')
        with self.assertRaises(ValueError):
            scanner.append({"first": "overwrite"}, BytesIO())

    def test_alias_is_a_translation_key(self):
        dest = BytesIO()
        scanner = Polish()
        scanner.append({"학생": "学生"}, dest)
        self.assertEqual(entry(dest.getvalue()), ("학생", "学生"))
        self.assertEqual(scanner.after.counts["hangul"], 0)

    def test_dictionary_is_complete(self):
        self.assertEqual(len(Direct().values), 688)
