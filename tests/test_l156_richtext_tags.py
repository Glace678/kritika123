# 【模块职责】验证 rich_text.py 的严格栈式富文本安全解析器与纯文本提取逻辑。
# 【上游入口与下游输出】通过 unittest 驱动纯内存富文本样本，核对缺陷定位、色码校验、实体转义与纯文本还原。
# 【线程模型与不变量】无外部文件依赖；四类破坏性样本 100% 检出，合法富文本与自定义色码 0 误报。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅新增或完善 tests/test_l156_*.py，不修改既有 51 条单测或业务旧文件。

import unittest

from kritika_client_toolkit.localization_polisher.l156_ui_overflow_glyph_audit import audit_dictionary_rows, audit_richtext_entries
from kritika_client_toolkit.localization_polisher.rich_text import (
    ERROR_INVALID_COLOR_HEX,
    ERROR_MALFORMED_TAG,
    ERROR_MISMATCHED_CLOSING_TAG,
    ERROR_UNCLOSED_TAG,
    ERROR_UNESCAPED_ENTITY,
    ERROR_UNEXPECTED_CLOSING_TAG,
    parse_richtext,
)


class StrictRichTextParserTests(unittest.TestCase):
    def assert_snippet_alignment(self, text, defects):
        for defect in defects:
            end = defect.offset + len(defect.snippet)
            self.assertEqual(text[defect.offset : end], defect.snippet)

    def test_greater_than_inside_quoted_font_attribute(self):
        from kritika_client_toolkit.localization_polisher.asset_audit import audit_rich_text
        from kritika_client_toolkit.localization_polisher.rich_text_markup import strip_tags
        source = '<font face="HP > MP" color="#11AAEE">Ready</font>'
        self.assertTrue(parse_richtext(source).is_valid)
        self.assertEqual(parse_richtext(source).plain_text, "Ready")
        self.assertEqual(strip_tags(source), "Ready")
        invalid = source.replace("#11AAEE", "#QQ")
        report = audit_rich_text({"ui": invalid}, [])
        self.assertEqual(report["defects"], [{"kind": "invalid_color_code", "key": "ui", "color": "#QQ"}])

    def test_four_destructive_samples_100_percent_detected(self):
        samples = [
            ("UiAs.Skill.Unclosed", '<font color="#FF0000">暴击率+10%', "SkillTooltip_MC", ERROR_UNCLOSED_TAG),
            ("UiAs.Skill.Crossed", "<b><i>暴击率</b></i>", "SkillTooltip_MC", ERROR_MISMATCHED_CLOSING_TAG),
            ("UiAs.Skill.BadHex", '<font color="#GG0000">伤害</font>', "ItemDesc_MC", ERROR_INVALID_COLOR_HEX),
            ("UiAs.Skill.RawOps", "HP < 30% & MP > 10", "CombatFormula_MC", ERROR_UNESCAPED_ENTITY),
        ]
        report = audit_richtext_entries([(key, text, symbol) for key, text, symbol, _ in samples])
        self.assertEqual(report.total_entries, 4)
        self.assertEqual(report.valid_entries, 0)
        self.assertEqual(report.invalid_entries, 4)

        by_key = {item.key: item for item in report.results}
        for key, text, symbol, expected_error in samples:
            result = by_key[key]
            self.assertFalse(result.is_valid)
            self.assertEqual(result.swf_symbol, symbol)
            self.assertIn(expected_error, [d.error_type for d in result.defects])
            self.assert_snippet_alignment(text, result.defects)

        raw_ops = by_key["UiAs.Skill.RawOps"]
        self.assertEqual(
            [(d.error_type, d.snippet, d.offset) for d in raw_ops.defects],
            [
                (ERROR_UNESCAPED_ENTITY, "<", 3),
                (ERROR_UNESCAPED_ENTITY, "&", 9),
                (ERROR_UNESCAPED_ENTITY, ">", 14),
            ],
        )

    def test_valid_nested_richtext_zero_false_positives_and_plain_text(self):
        text = '<font color="#FFD700"><b>+15</b><br/>攻击 &amp; 暴击</font>'
        result = parse_richtext(text, key="UiAs.Enhance.Bonus", swf_symbol="EnhancePanel_MC")
        self.assertTrue(result.is_valid)
        self.assertEqual(result.defects, ())
        self.assertEqual(result.plain_text, "+15\n攻击 & 暴击")
        self.assertEqual(result.lines, ("+15", "攻击 & 暴击"))
        self.assertEqual(result.swf_symbol, "EnhancePanel_MC")

    def test_all_supported_tags_and_xml_entities_valid(self):
        text = (
            "<FONT color='#a1B2c3' size=\"14\" face=\"$NormalFont\">"
            "<b><i><u>&lt;测试&gt; &quot;A&quot; &apos;B&apos; &#65; &#x4E2D;</u></i></b>"
            "<br><br />结束</FONT>"
        )
        result = parse_richtext(text, key="UiAs.AllValid")
        self.assertTrue(result.is_valid)
        self.assertEqual(result.plain_text, '<测试> "A" \'B\' A 中\n\n结束')
        self.assertEqual(result.lines, ('<测试> "A" \'B\' A 中', "", "结束"))

    def test_tag_stack_edge_cases(self):
        unexpected = parse_richtext("伤害</b>", key="K.Unexpected")
        self.assertEqual(len(unexpected.defects), 1)
        self.assertEqual(unexpected.defects[0].error_type, ERROR_UNEXPECTED_CLOSING_TAG)
        self.assertEqual(unexpected.defects[0].offset, 2)

        closing_br = parse_richtext("第一行<br/>第二行</br>", key="K.CloseBr")
        self.assertEqual([d.error_type for d in closing_br.defects], [ERROR_UNEXPECTED_CLOSING_TAG])

        crossed = parse_richtext("<b><font color=\"#112233\">文字</b></font>", key="K.CrossFont")
        self.assertEqual([d.error_type for d in crossed.defects], [ERROR_MISMATCHED_CLOSING_TAG])
        self.assertEqual(crossed.defects[0].snippet, "</b>")

        multi_unclosed = parse_richtext("<b><i><u>未闭合", key="K.MultiUnclosed")
        self.assertEqual([d.error_type for d in multi_unclosed.defects], [ERROR_UNCLOSED_TAG] * 3)
        self.assertEqual([d.offset for d in multi_unclosed.defects], [0, 3, 6])

    def test_font_color_and_malformed_tag_cases(self):
        bad_colors = [
            '<font color="#GG0000">a</font>',
            '<font color="#FFF">a</font>',
            '<font color="#12345">a</font>',
            '<font color="#1234567">a</font>',
            '<font color="FF0000">a</font>',
            '<font color="">a</font>',
        ]
        for idx, sample in enumerate(bad_colors):
            with self.subTest(sample=sample):
                result = parse_richtext(sample, key=f"K.Color.{idx}")
                self.assertEqual([d.error_type for d in result.defects], [ERROR_INVALID_COLOR_HEX])
                self.assert_snippet_alignment(sample, result.defects)

        malformed_samples = [
            '<font color="#FF0000>缺失引号</font>',
            '<font color=#FF0000>无引号</font>',
            '<font color="#FF0000"size="12">缺空格</font>',
            '<font color="#FF0000"',
            '<span color="#FF0000">不支持</span>',
            '<b color="#FF0000">非法属性</b>',
            '<font color="#FF0000"/>',
            '</font color="#FF0000">',
        ]
        for idx, sample in enumerate(malformed_samples):
            with self.subTest(sample=sample):
                result = parse_richtext(sample, key=f"K.Malformed.{idx}")
                self.assertIn(ERROR_MALFORMED_TAG, [d.error_type for d in result.defects])
                self.assert_snippet_alignment(sample, result.defects)

    def test_custom_game_color_codes_validated_without_mutation(self):
        valid_caret = parse_richtext("^FFD700暴击伤害+20% ^00aaff冷却-5%", key="K.CaretValid")
        self.assertTrue(valid_caret.is_valid)
        self.assertEqual(valid_caret.raw_text, "^FFD700暴击伤害+20% ^00aaff冷却-5%")
        self.assertEqual(valid_caret.plain_text, "暴击伤害+20% 冷却-5%")

        valid_brace = parse_richtext("{#00FF88}攻击力+150 {#abcdef}防御+50", key="K.BraceValid")
        self.assertTrue(valid_brace.is_valid)
        self.assertEqual(valid_brace.plain_text, "攻击力+150 防御+50")

        non_color_text = parse_richtext("表情 ^_^ 幂运算 2^3 占位符 {0}", key="K.NormalChars")
        self.assertTrue(non_color_text.is_valid)
        self.assertEqual(non_color_text.plain_text, "表情 ^_^ 幂运算 2^3 占位符 {0}")

        invalid_customs = [
            "^GG0000暴击",
            "^12345暴击",
            "{#GG0000}攻击",
            "{#FFF}攻击",
            "{#12345}攻击",
            "{#1234567}攻击",
            "{#FF0000 未闭合",
        ]
        for idx, sample in enumerate(invalid_customs):
            with self.subTest(sample=sample):
                result = parse_richtext(sample, key=f"K.CustomBad.{idx}")
                self.assertEqual([d.error_type for d in result.defects], [ERROR_INVALID_COLOR_HEX])
                self.assert_snippet_alignment(sample, result.defects)

    def test_unescaped_entities_and_non_ascii_after_lt(self):
        cases = [
            ("伤害<暴击", [(ERROR_UNESCAPED_ENTITY, "<", 2)]),
            ("伤害>防御", [(ERROR_UNESCAPED_ENTITY, ">", 2)]),
            ("A & B", [(ERROR_UNESCAPED_ENTITY, "&", 2)]),
            ("&unknown;", [(ERROR_UNESCAPED_ENTITY, "&", 0)]),
            ("&#0; &#xD800; &#x110000;", [
                (ERROR_UNESCAPED_ENTITY, "&", 0),
                (ERROR_UNESCAPED_ENTITY, "&", 5),
                (ERROR_UNESCAPED_ENTITY, "&", 14),
            ]),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                result = parse_richtext(text, key="K.Entity")
                self.assertEqual([(d.error_type, d.snippet, d.offset) for d in result.defects], expected)

    def test_audit_dictionary_rows_and_serialization(self):
        clean_rows = [
            'tr "UiAs.Good" = "<font color="#FFD700"><b>+15</b><br/>攻击 &amp; 暴击</font>"\r\n'.encode(),
            b'tr "UiAs.Bad" = "HP < 30% & MP > 10"\r\n',
        ]
        report = audit_dictionary_rows(clean_rows, symbol_map={"UiAs.Bad": "HudBar_MC"})
        self.assertEqual(report.total_entries, 2)
        self.assertEqual(report.valid_entries, 1)
        self.assertEqual(report.invalid_entries, 1)
        self.assertEqual(report.defect_counts, {ERROR_UNESCAPED_ENTITY: 3})
        payload = report.to_dict()
        self.assertEqual(payload["defects"][0]["key"], "UiAs.Bad")
        self.assertEqual(payload["defects"][0]["swf_symbol"], "HudBar_MC")
        self.assertEqual(payload["results"][0]["plain_text"], "+15\n攻击 & 暴击")


if __name__ == "__main__":
    unittest.main()
