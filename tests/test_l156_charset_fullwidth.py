# 【模块职责】门禁单测：验证分语种字符覆盖率统计与全角/半角错位检测的检出率及零误报。
# 【上游入口与下游输出】直接调用 l156_ui_overflow_glyph_audit 公共函数，以内存合成夹具验证，不依赖外部资产。
# 【线程模型与不变量】无副作用独立用例；覆盖空语种桶防除零、基线探针双样本与规范文本 0 误报。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增规则时同步补充正例与反例，不得放宽既有零误报断言。

import unittest

from kritika_client_toolkit.localization_polisher.l156_ui_overflow_glyph_audit import (
    audit_entries,
    compute_charset_coverage,
    detect_fullwidth_anomalies,
    parse_dictionary_rows,
    strip_rich_text,
)


class L156CharsetCoverageTests(unittest.TestCase):
    def test_four_bucket_mixed_language_coverage_and_key_pinpointing(self):
        entries = {
            "UiAs.Mixed.Cn": "<font color='#FFD700'>攻击力</font>\\n",
            "UiAs.Mixed.Kr": "한글ㄱ",
            "UiAs.Mixed.En": "HP100",
            "UiAs.Mixed.Punct": "+%，。",
        }
        # 故意缺失：中文 '力'、韩文 'ㄱ'、英文 '0'、标点 '。'
        available = set("攻击한글HP1+%") | {"，"}
        report = compute_charset_coverage(entries, available)
        buckets = report["buckets"]

        self.assertEqual(buckets["chinese"]["total_unique_codepoints"], 3)
        self.assertEqual(buckets["chinese"]["covered_glyph_count"], 2)
        self.assertEqual(buckets["chinese"]["missing_chars"], ["力"])
        self.assertEqual(buckets["chinese"]["coverage_percent"], 66.67)

        self.assertEqual(buckets["korean"]["total_unique_codepoints"], 3)
        self.assertEqual(buckets["korean"]["covered_glyph_count"], 2)
        self.assertEqual(buckets["korean"]["missing_chars"], ["ㄱ"])
        self.assertEqual(buckets["korean"]["coverage_percent"], 66.67)

        self.assertEqual(buckets["english_ascii"]["total_unique_codepoints"], 4)
        self.assertEqual(buckets["english_ascii"]["covered_glyph_count"], 3)
        self.assertEqual(buckets["english_ascii"]["missing_chars"], ["0"])
        self.assertEqual(buckets["english_ascii"]["coverage_percent"], 75.0)

        self.assertEqual(buckets["punctuation"]["total_unique_codepoints"], 4)
        self.assertEqual(buckets["punctuation"]["covered_glyph_count"], 3)
        self.assertEqual(buckets["punctuation"]["missing_chars"], ["。"])
        self.assertEqual(buckets["punctuation"]["coverage_percent"], 75.0)

        self.assertEqual(
            report["missing_by_key"],
            {
                "UiAs.Mixed.Cn": [f"U+{ord('力'):04X}"],
                "UiAs.Mixed.Kr": [f"U+{ord('ㄱ'):04X}"],
                "UiAs.Mixed.En": [f"U+{ord('0'):04X}"],
                "UiAs.Mixed.Punct": [f"U+{ord('。'):04X}"],
            },
        )

    def test_empty_language_bucket_avoids_zero_division(self):
        entries = {"UiAs.OnlyCn": "强化成功"}
        report = compute_charset_coverage(entries, {ord(ch) for ch in "强化成功"})
        buckets = report["buckets"]

        self.assertEqual(buckets["chinese"]["coverage_percent"], 100.0)
        for empty_bucket in ("korean", "english_ascii", "punctuation"):
            self.assertEqual(buckets[empty_bucket]["total_unique_codepoints"], 0)
            self.assertEqual(buckets[empty_bucket]["covered_glyph_count"], 0)
            self.assertEqual(buckets[empty_bucket]["missing_codepoints"], [])
            self.assertEqual(buckets[empty_bucket]["coverage_percent"], 100.0)

    def test_rich_text_tags_are_stripped_before_counting(self):
        self.assertEqual(strip_rich_text("<b>强化</b><font color='#fff'>+10</font>"), "强化+10")
        self.assertEqual(
            strip_rich_text('<FONT COLOR="#FF0000">暴击</FONT><br/><b>+50</b>'),
            "暴击+50",
        )
        self.assertEqual(strip_rich_text("<font color='#FFD700'>攻击力</font>"), "攻击力")
        report = compute_charset_coverage({"UiAs.Rich": "<font color='#fff'>强化</font>"}, set("强化"))
        self.assertEqual(report["buckets"]["english_ascii"]["total_unique_codepoints"], 0)
        self.assertEqual(report["buckets"]["punctuation"]["total_unique_codepoints"], 0)
        self.assertEqual(report["buckets"]["chinese"]["total_unique_codepoints"], 2)

    def test_unescaped_angle_brackets_preserve_body_for_coverage_and_anomalies(self):
        fw_text = "HP < ３０% & MP > １０"
        hw_text = "HP < 30% & MP > 10"
        self.assertEqual(strip_rich_text(fw_text), fw_text)
        self.assertEqual(strip_rich_text(hw_text), hw_text)
        self.assertEqual(strip_rich_text("《技能》 ATK < 500 & DEF > 200"), "《技能》 ATK < 500 & DEF > 200")

        # 确认下游 fullwidth 检测同时检出未转义尖括号区间内外的全角数字
        fw_findings = detect_fullwidth_anomalies({"UiAs.Cmp.Fullwidth": fw_text})
        fw_snippets = [item["snippet"] for item in fw_findings]
        self.assertEqual(len(fw_findings), 2)
        self.assertTrue(any("３０" in snippet for snippet in fw_snippets))
        self.assertTrue(any("１０" in snippet for snippet in fw_snippets))

        # 确认合法半角比较表达式零误报
        self.assertEqual(detect_fullwidth_anomalies({"UiAs.Cmp.Halfwidth": hw_text}), [])
        self.assertEqual(
            detect_fullwidth_anomalies({"UiAs.Cmp.Math": "《技能》 ATK < 500 & DEF > 200"}),
            [],
        )

        # 确认区间内字符参与覆盖率统计且缺字被精准检出（故意缺失 M、0、&）
        coverage = compute_charset_coverage(
            {
                "UiAs.Cmp.Halfwidth": hw_text,
                "UiAs.Cmp.Fullwidth": fw_text,
                "UiAs.Cmp.Rich": "<font color='#FFD700'>攻击力</font>",
            },
            set("HP31%<>攻击力"),
        )
        self.assertEqual(coverage["buckets"]["english_ascii"]["missing_chars"], ["0", "M"])
        self.assertEqual(coverage["buckets"]["punctuation"]["missing_chars"], ["&"])
        self.assertIn(f"U+{ord('M'):04X}", coverage["missing_by_key"]["UiAs.Cmp.Fullwidth"])
        self.assertIn(f"U+{ord('&'):04X}", coverage["missing_by_key"]["UiAs.Cmp.Fullwidth"])
        self.assertIn(f"U+{ord('0'):04X}", coverage["missing_by_key"]["UiAs.Cmp.Halfwidth"])
        self.assertNotIn("UiAs.Cmp.Rich", coverage["missing_by_key"])


class L156FullwidthAnomalyTests(unittest.TestCase):
    def test_baseline_probe_mixed_width_row_100_percent_detected(self):
        raw_rows = [
            'tr "UiAs.Test.MixedWidth" = "攻击力＋１００%（测试)"\r\n'.encode("utf-8"),
        ]
        entries = parse_dictionary_rows(raw_rows)
        findings = detect_fullwidth_anomalies(entries)

        defect_types = {item["defect_type"] for item in findings}
        self.assertIn("fullwidth_alnum_or_operator", defect_types)
        self.assertIn("mixed_width_bracket_or_quote", defect_types)
        self.assertTrue(all(item["key"] == "UiAs.Test.MixedWidth" for item in findings))
        snippets = {item["snippet"] for item in findings}
        self.assertIn("＋１００%", snippets)
        self.assertIn("（测试)", snippets)

    def test_all_three_anomaly_classes_detected(self):
        entries = {
            "UiAs.Fullwidth.Num": "暴击率＋１５％ ＬＶ１０",
            "UiAs.Bracket.Paren": "普通(测试）与【装备]",
            "UiAs.Quote.Mixed": '装备“传说"属性',
            "UiAs.Punct.Jitter": "强化成功,请继续挑战。",
        }
        findings = detect_fullwidth_anomalies(entries)
        by_key = {}
        for item in findings:
            by_key.setdefault(item["key"], []).append(item)

        self.assertEqual(
            {i["defect_type"] for i in by_key["UiAs.Fullwidth.Num"]},
            {"fullwidth_alnum_or_operator"},
        )
        self.assertEqual(len(by_key["UiAs.Bracket.Paren"]), 2)
        self.assertEqual(
            {i["snippet"] for i in by_key["UiAs.Bracket.Paren"]},
            {"(测试）", "【装备]"},
        )
        self.assertEqual(
            by_key["UiAs.Quote.Mixed"][0]["defect_type"],
            "mixed_width_bracket_or_quote",
        )
        self.assertEqual(
            by_key["UiAs.Punct.Jitter"][0]["defect_type"],
            "mixed_cjk_halfwidth_punctuation",
        )

    def test_standard_chinese_and_ascii_numeric_zero_false_positives(self):
        clean_entries = {
            "UiAs.Clean.CnPunct": "强化成功，获得传说装备、宝石与金币！详情请见说明。",
            "UiAs.Clean.CnBracket": "（强化成功）",
            "UiAs.Clean.Numeric": "攻击力+100%，暴击率+15.5%，LV10（强化成功）",
            "UiAs.Clean.Nested": "（攻击力(+100%)）",
            "UiAs.Clean.Quotes": "“传说装备”与'Hero'",
            "UiAs.Clean.Rich": "<font color='#00FF00'>攻击力+100%</font>（强化成功）",
        }
        findings = detect_fullwidth_anomalies(clean_entries)
        self.assertEqual(findings, [])

    def test_unified_audit_entries_combines_coverage_and_anomalies(self):
        entries = {
            "UiAs.Combined.Bad": "攻击力＋１００%（测试)",
            "UiAs.Combined.Good": "强化成功+100%",
        }
        result = audit_entries(entries, set("攻击力测试强化成10+%（）"))
        self.assertEqual(result["entry_count"], 2)
        self.assertGreaterEqual(result["anomaly_count"], 2)
        self.assertEqual(
            result["charset_coverage"]["buckets"]["chinese"]["missing_chars"],
            ["功"],
        )


if __name__ == "__main__":
    unittest.main()
