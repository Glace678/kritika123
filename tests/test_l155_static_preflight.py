# 【模块职责】离线静态预检回归测试，校验 catalog.EDITS 与 direct.dictionary() 词表契约。
# 【上游入口与下游输出】通过 unittest 直接调用 catalog.validate_edits 与 direct.dictionary，不依赖原版游戏资产。
# 【线程模型与不变量】无状态单进程测试；所有临时注入变更通过 patch.dict 隔离，不污染静态词库。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增静态预检规则须同时覆盖正向白名单（含合法空删除与 \\n 转义）与逆向 ValueError 阻断。

import unittest
from unittest.mock import patch

from kritika_client_toolkit.localization_polisher import catalog, direct, words_world

VALID_HASH = "a" * 64


class StaticPreflightTests(unittest.TestCase):
    def test_current_catalog_edits_pass_preflight(self):
        validated = catalog.validate_edits()
        self.assertEqual(len(validated), 18)
        self.assertEqual(
            validated["Guide.Quest_Guide.Quest_Guide_026.BeginDesc"].replacement,
            "",
        )
        self.assertEqual(
            validated["Guide.Quest_Guide.Quest_Guide_CN_032.BeginDesc"].replacement,
            "\\n",
        )

    def test_current_direct_dictionary_passes_preflight(self):
        table = direct.dictionary()
        self.assertEqual(len(table), 688)

    def test_catalog_rejects_invalid_source_sha256(self):
        for bad_hash in ["A" * 64, "a" * 63, "a" * 65, "g" * 64, "", 123]:
            with self.subTest(bad_hash=bad_hash), self.assertRaises(ValueError):
                catalog.validate_edits(source_sha256=bad_hash)

    def test_catalog_rejects_invalid_line_sha256(self):
        for bad_hash in ["A" * 64, "0" * 63, "0" * 65, "z" * 64, ""]:
            edits = {"Sample.Key": catalog.Edit(bad_hash, 0, 1, "甲", "translation")}
            with self.subTest(bad_hash=bad_hash), self.assertRaises(ValueError):
                catalog.validate_edits(edits)

    def test_catalog_rejects_invalid_slice_bounds(self):
        bad_bounds = [(-1, 1), (0, 0), (5, 5), (6, 2), (False, 1), (0, True)]
        for start, stop in bad_bounds:
            edits = {"Sample.Key": catalog.Edit(VALID_HASH, start, stop, "甲", "translation")}
            with self.subTest(start=start, stop=stop), self.assertRaises(ValueError):
                catalog.validate_edits(edits)

    def test_catalog_rejects_unknown_kind(self):
        for bad_kind in ["", "unknown", "Translation", "delete"]:
            edits = {"Sample.Key": catalog.Edit(VALID_HASH, 0, 1, "甲", bad_kind)}
            with self.subTest(bad_kind=bad_kind), self.assertRaises(ValueError):
                catalog.validate_edits(edits)

    def test_catalog_rejects_hangul_and_encoding_pollution(self):
        polluted = [
            "残留한글",
            "换行\n污染",
            "回车\r污染",
            "制表\t污染",
            "空字节\x00污染",
            "零宽\u200b污染",
            "字节序\ufeff污染",
            "孤立代理\ud800污染",
            "替换符\ufffd污染",
            "方块\u25a1污染",
        ]
        for text in polluted:
            edits = {"Sample.Key": catalog.Edit(VALID_HASH, 0, 2, text, "translation")}
            with self.subTest(text=repr(text)), self.assertRaises(ValueError):
                catalog.validate_edits(edits)

    def test_catalog_rejects_malformed_placeholders(self):
        malformed = [
            "缺少闭合 %itemName 吗？",
            "空占位符 %% 异常",
            "未闭合标签 <b 文本",
            "多余闭标签 b> 文本",
            "未闭合花括号 {0 文本",
            "多余闭花括号 0} 文本",
            "双重转义 \\\\n 残留",
            "非法转义 \\x 残留",
        ]
        for text in malformed:
            edits = {"Sample.Key": catalog.Edit(VALID_HASH, 0, 2, text, "translation")}
            with self.subTest(text=repr(text)), self.assertRaises(ValueError):
                catalog.validate_edits(edits)

    def test_direct_dictionary_rejects_invalid_sha256_key(self):
        sample_key = next(iter(words_world.WORDS))
        base = dict(words_world.WORDS)
        sample_val = base.pop(sample_key)
        for bad_key in [sample_key.upper(), sample_key[:-1], sample_key + "0", "z" * 64]:
            mutated = dict(base)
            mutated[bad_key] = sample_val
            with (
                self.subTest(bad_key=bad_key),
                patch.dict(words_world.WORDS, mutated, clear=True),
                self.assertRaises(ValueError),
            ):
                direct.dictionary()

    def test_direct_dictionary_rejects_blank_hangul_and_pollution(self):
        sample_key = next(iter(words_world.WORDS))
        bad_values = [
            "",
            "   ",
            "包含한글",
            '含双引号"文本',
            "含换行\n文本",
            "含制表\t文本",
            "含空字节\x00文本",
            "含零宽\u200b文本",
            "含BOM\ufeff文本",
            "含孤立代理\ud800文本",
            "含替换符\ufffd文本",
        ]
        for bad_val in bad_values:
            with (
                self.subTest(bad_val=repr(bad_val)),
                patch.dict(words_world.WORDS, {sample_key: bad_val}),
                self.assertRaises(ValueError),
            ):
                direct.dictionary()

    def test_direct_dictionary_rejects_mojibake_degenerate_and_malformed_placeholders(self):
        sample_key = next(iter(words_world.WORDS))
        dirty_values = [
            "锟斤拷",
            "°ø°Ý·Â",
            "Ã©",
            "???",
            "未知???技能",
            "...",
            "伤害 %q",
            "目标 {0",
            "目标 0}",
        ]
        for bad_val in dirty_values:
            with (
                self.subTest(bad_val=repr(bad_val)),
                patch.dict(words_world.WORDS, {sample_key: bad_val}),
                self.assertRaises(ValueError),
            ):
                direct.dictionary()

    def test_direct_dictionary_allows_legitimate_symbols_and_valid_placeholders(self):
        sample_key = next(iter(words_world.WORDS))
        valid_values = [
            "Lv.1 技能（强化）",
            "伤害提升 100%",
            "暴击率 +100%%",
            "造成 %d 点伤害",
            "目标 {0} 受到效果",
            "消耗 %itemName% 道具",
        ]
        for good_val in valid_values:
            with (
                self.subTest(good_val=repr(good_val)),
                patch.dict(words_world.WORDS, {sample_key: good_val}),
            ):
                table = direct.dictionary()
                self.assertEqual(table[sample_key], good_val)


if __name__ == "__main__":
    unittest.main()
