# 【模块职责】验证 L198 独立发版铁闸的 Scaleform 富文本标签栈、动态色码白名单、转义与跨语种一致性校验。
# 【上游入口与下游输出】通过 unittest 驱动 ui_localization_zero_missing_gate，不修改任何存量业务或词库文件。
# 【线程模型与不变量】无状态纯内存与 /tmp 临时只读文件测试；坏标签与非法色码 100% 检出，合法动态色码与 791 条语料 0 误报。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅在本唯一专属测试文件中增补 L198 正反例，不触碰其他测试或旧模块。

from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.release_gates.ui_localization_zero_missing_gate import (
    RULE_EXTRA_CLOSE_FONT_TAG,
    RULE_EXTRA_CLOSE_INLINE_TAG,
    RULE_FONT_TAG_COUNT_MISMATCH,
    RULE_INVALID_COLOR_HEX,
    RULE_INVALID_ESCAPE_SEQUENCE,
    RULE_MISMATCHED_TAG_NESTING,
    RULE_UNCLOSED_ANGLE_BRACKET,
    RULE_UNCLOSED_FONT_TAG,
    RULE_UNCLOSED_INLINE_TAG,
    audit_cross_locale_tables,
    audit_locale_entries,
    load_kritika123_static_corpus,
    main,
    validate_color_value,
    validate_richtext_entry,
)


class ScaleformRichTextColorValidatorTests(unittest.TestCase):
    def test_detects_unclosed_font_extra_close_and_invalid_colors_100_percent(self) -> None:
        injected = {
            "Skill.Blader.UnclosedFont": '<font color="#FFCC00">斩击伤害 +20%',
            "Skill.Blader.ExtraClose": "普通攻击伤害提升</font>",
            "Item.Weapon.MissingHash": "<font color='ff9999'>暴击率 +5%</font>",
            "Item.Weapon.DoubleHash": "<font color='##FF0000'>攻击力 +100</font>",
            "Item.Weapon.HexPrefix": "<font color='#0xFFFFFF'>防御力 +50</font>",
            "Skill.Blader.CrossedNest": '<font color="#FFCC00"><b>破防</font></b>',
        }
        report = audit_locale_entries(injected, locale="zh_CN")
        self.assertFalse(report.passed)
        self.assertEqual(report.total_entries, 6)
        self.assertEqual(report.violation_count, 6)

        by_key = {v.key: v for v in report.violations}
        expected_rules = {
            "Skill.Blader.UnclosedFont": RULE_UNCLOSED_FONT_TAG,
            "Skill.Blader.ExtraClose": RULE_EXTRA_CLOSE_FONT_TAG,
            "Item.Weapon.MissingHash": RULE_INVALID_COLOR_HEX,
            "Item.Weapon.DoubleHash": RULE_INVALID_COLOR_HEX,
            "Item.Weapon.HexPrefix": RULE_INVALID_COLOR_HEX,
            "Skill.Blader.CrossedNest": RULE_MISMATCHED_TAG_NESTING,
        }
        for key, expected_rule in expected_rules.items():
            self.assertIn(key, by_key)
            self.assertEqual(by_key[key].locale, "zh_CN")
            self.assertEqual(by_key[key].rule, expected_rule)
            self.assertTrue(by_key[key].snippet)

    def test_valid_dynamic_color_placeholders_static_hex_and_br_zero_false_positives(self) -> None:
        valid_samples = {
            "Ui.Dynamic.HashPercent": "<font color='#%color%'>伤害加成</font>",
            "Ui.Dynamic.FontColor": "<font color='%fontColor%'>暴击伤害</font>",
            "Ui.Static.UpperHex": "<font color='#FFCC00'>传说装备</font>",
            "Ui.Static.LowerHex": '<FONT color="#a1b2c3" size="14"><b><i><u>说明</u></i></b></FONT>',
            "Ui.LineBreak.SelfClose": "第一行<br/>第二行<br />第三行<br>第四行<BR/>",
            "Ui.Catalog.PercentBaseline": "手续费 %rate%%（最低 %min% 金币）\\n说明",
            "Ui.Plain.NonTagAngle": "HP < 30% 时触发 <觉醒状态> 且 Lv > 60",
        }
        for idx in range(42):
            var_name = f"color_var_{idx}" if idx % 2 == 0 else f"fontColor{idx}"
            prefix = "#" if idx % 2 == 0 else ""
            valid_samples[f"Ui.Dynamic.Sample_{idx:02d}"] = (
                f'<font color="{prefix}%{var_name}%">动态色码样本 {idx}</font>'
            )

        report = audit_locale_entries(valid_samples, locale="zh_CN")
        self.assertTrue(report.passed, msg=f"Unexpected violations: {report.violations}")
        self.assertEqual(report.violation_count, 0)

    def test_color_whitelist_edge_cases(self) -> None:
        for ok in ("#FFCC00", "#000000", "#a1B2c3", "#%color%", "%fontColor%", "#%_c1%"):
            with self.subTest(valid_color=ok):
                self.assertTrue(validate_color_value(ok))
        bad_colors = (
            "ff9999",
            "##FF0000",
            "#0xFFFFFF",
            "#FFF",
            "#12345",
            "#1234567",
            "#GG0000",
            "",
            "red",
            "#%123bad%",
            "%unclosed",
            "#%%",
        )
        for bad in bad_colors:
            with self.subTest(invalid_color=bad):
                self.assertFalse(validate_color_value(bad))

    def test_inline_tags_unclosed_angle_bracket_and_bad_escapes(self) -> None:
        cases = [
            ("K.UnclosedBold", "<b>加粗文本", RULE_UNCLOSED_INLINE_TAG),
            ("K.ExtraItalic", "斜体文本</i>", RULE_EXTRA_CLOSE_INLINE_TAG),
            ("K.ClosingBr", "换行</br>", RULE_EXTRA_CLOSE_INLINE_TAG),
            ("K.CrossedInline", "<b><i>文本</b></i>", RULE_MISMATCHED_TAG_NESTING),
            ("K.UnclosedAngleEOF", '伤害 <font color="#FF0000"', RULE_UNCLOSED_ANGLE_BRACKET),
            ("K.UnclosedAngleNested", '<font color="#FF0000" <b>文字</b>', RULE_UNCLOSED_ANGLE_BRACKET),
            ("K.DoubleSlashNewline", "第一行\\\\n第二行", RULE_INVALID_ESCAPE_SEQUENCE),
            ("K.TrailingSlash", "行尾截断\\", RULE_INVALID_ESCAPE_SEQUENCE),
            ("K.UnknownEscape", "非法转义\\x字符", RULE_INVALID_ESCAPE_SEQUENCE),
        ]
        for key, text, expected_rule in cases:
            with self.subTest(key=key):
                violations, _ = validate_richtext_entry(text, locale="en_US", key=key)
                rules = [v.rule for v in violations]
                self.assertIn(expected_rule, rules)
                self.assertTrue(all(v.locale == "en_US" and v.key == key for v in violations))

    def test_cross_locale_16_language_font_tag_parity(self) -> None:
        locales = [
            "ko_KR", "zh_CN", "zh_TW", "en_US", "ja_JP", "th_TH", "vi_VN", "id_ID",
            "de_DE", "fr_FR", "es_ES", "pt_BR", "ru_RU", "tr_TR", "pl_PL", "it_IT",
        ]
        tables = {}
        for loc in locales:
            tables[loc] = {
                "Skill.Common.Crit": '<font color="#FFCC00">暴击 +10%</font>\\n<font color="#00FF00">命中 +5%</font>',
            }
        # Inject missing highlight block in two locales.
        tables["en_US"]["Skill.Common.Crit"] = '<font color="#FFCC00">Crit +10%</font>\\nHit +5%'
        tables["fr_FR"]["Skill.Common.Crit"] = "Crit +10%\\nHit +5%"

        report = audit_cross_locale_tables(tables, baseline_locale="ko_KR")
        self.assertFalse(report.passed)
        self.assertEqual(report.counts_by_rule.get(RULE_FONT_TAG_COUNT_MISMATCH), 2)
        flagged = {(v.locale, v.key) for v in report.violations}
        self.assertEqual(flagged, {("en_US", "Skill.Common.Crit"), ("fr_FR", "Skill.Common.Crit")})

    def test_kritika123_791_static_corpus_has_zero_violations(self) -> None:
        corpus = load_kritika123_static_corpus()
        self.assertEqual(len(corpus), 791)
        report = audit_locale_entries(corpus, locale="kritika123_zh_CN")
        self.assertTrue(report.passed, msg=f"Unexpected violations: {report.violations}")
        self.assertEqual(report.total_entries, 791)
        self.assertEqual(report.violation_count, 0)

    def test_external_locale_json_readonly_and_exact_violation_counts(self) -> None:
        payload: dict[str, str] = {}
        for i in range(5):
            payload[f"Bad.Unclosed.{i}"] = '<font color="#FF0000">未闭合'
        for i in range(3):
            payload[f"Bad.Extra.{i}"] = "多余闭合</font>"
        for i in range(2):
            payload[f"Bad.Color.{i}"] = '<font color="ff9999">缺井号</font>'
        for i in range(4):
            payload[f"Ok.Dynamic.{i}"] = '<font color="#%color%">动态色码</font>'

        with tempfile.TemporaryDirectory() as tmpdir:
            json_path = Path(tmpdir) / "locale_zh.json"
            original_raw = json.dumps(payload, ensure_ascii=False, indent=2)
            json_path.write_text(original_raw, encoding="utf-8")

            stdout = io.StringIO()
            with patch("sys.stdout", stdout):
                exit_code = main(["--locale-json", f"zh_CN={json_path}", "--json"])

            self.assertEqual(exit_code, 1)
            result = json.loads(stdout.getvalue())
            self.assertFalse(result["passed"])
            self.assertEqual(result["total_entries"], 14)
            self.assertEqual(result["counts_by_rule"][RULE_UNCLOSED_FONT_TAG], 5)
            self.assertEqual(result["counts_by_rule"][RULE_EXTRA_CLOSE_FONT_TAG], 3)
            self.assertEqual(result["counts_by_rule"][RULE_INVALID_COLOR_HEX], 2)
            # Confirm read-only behavior: source JSON is byte-for-byte unchanged.
            self.assertEqual(json_path.read_text(encoding="utf-8"), original_raw)

    def test_cli_kritika123_static_exits_zero(self) -> None:
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            exit_code = main(["--kritika123-static", "--json"])
        self.assertEqual(exit_code, 0)
        result = json.loads(stdout.getvalue())
        self.assertTrue(result["passed"])
        self.assertEqual(result["total_entries"], 791)
        self.assertEqual(result["violation_count"], 0)


if __name__ == "__main__":
    unittest.main()
