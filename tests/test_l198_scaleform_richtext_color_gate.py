# 【模块职责】验证 L198 Scaleform 富文本标签栈、动态色码白名单、转义与跨语种一致性门禁。
# 【上游入口与下游输出】通过 unittest 驱动纯内存样本、791 条静态语料与临时 locale_zh.json CLI 测试。
# 【线程模型与不变量】只读无副作用；注入坏样本 100% 检出并精确报告 locale 与 key，合法样本严格 0 误报。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅维护本专属测试文件与 tools/release_gates/ui_localization_zero_missing_gate.py。

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools.release_gates.ui_localization_zero_missing_gate import (
    RULE_CROSS_LOCALE_FONT_MISMATCH,
    RULE_EXTRA_CLOSE_FONT_TAG,
    RULE_EXTRA_CLOSE_INLINE_TAG,
    RULE_INVALID_COLOR_HEX,
    RULE_INVALID_NEWLINE_ESCAPE,
    RULE_MISMATCHED_TAG_NESTING,
    RULE_TRUNCATED_ESCAPE,
    RULE_UNCLOSED_FONT_TAG,
    RULE_UNCLOSED_INLINE_TAG,
    RULE_UNCLOSED_TAG_BRACKET,
    audit_text,
    is_valid_color_value,
    load_kritika123_static_corpus,
    main,
    run_gate,
)


class ScaleformRichTextColorGateTests(unittest.TestCase):
    def test_destructive_font_and_color_samples_100_percent_detected(self):
        cases = [
            ("zh", "Skill.Unclosed", '<font color="#FF0000">暴击率 +10%', RULE_UNCLOSED_FONT_TAG),
            ("en", "Skill.ExtraClose", "Crit +10%</font>", RULE_EXTRA_CLOSE_FONT_TAG),
            ("ja", "Item.NoHash", "<font color='ff9999'>攻撃力</font>", RULE_INVALID_COLOR_HEX),
            ("ko", "Item.DoubleHash", "<font color='##FF0000'>공격력</font>", RULE_INVALID_COLOR_HEX),
            ("de", "Item.ZeroXHex", "<font color='#0xFFFFFF'>Schaden</font>", RULE_INVALID_COLOR_HEX),
            ("fr", "Item.ShortHex", '<font color="#FFF">Dégâts</font>', RULE_INVALID_COLOR_HEX),
            ("es", "Item.NonHex", '<font color="#GG0000">Daño</font>', RULE_INVALID_COLOR_HEX),
            ("pt", "Item.EmptyColor", '<font color="">Dano</font>', RULE_INVALID_COLOR_HEX),
            ("ru", "Item.UnquotedBad", "<font color=ff9999>Урон</font>", RULE_INVALID_COLOR_HEX),
            ("th", "Item.BadDynamic", '<font color="#%123%">ดาเมจ</font>', RULE_INVALID_COLOR_HEX),
        ]
        locales_map: dict[str, dict[str, str]] = {}
        for locale, key, text, _ in cases:
            locales_map.setdefault(locale, {})[key] = text

        report = run_gate(locales_map, check_cross_locale=False)
        self.assertFalse(report.passed)
        self.assertEqual(report.total_entries, len(cases))
        self.assertEqual(report.violation_count, len(cases))

        by_pair = {(v.locale, v.key): v for v in report.violations}
        for locale, key, _, expected_rule in cases:
            with self.subTest(locale=locale, key=key):
                self.assertIn((locale, key), by_pair)
                self.assertEqual(by_pair[(locale, key)].rule, expected_rule)

    def test_inline_tags_nesting_brackets_and_escapes(self):
        crossed = audit_text("zh", "K.Crossed", '<font color="#FFCC00"><b>伤害</font></b>')
        self.assertEqual([v.rule for v in crossed.violations], [RULE_MISMATCHED_TAG_NESTING])

        crossed_inline = audit_text("zh", "K.CrossInline", "<b><i>暴击</b></i>")
        self.assertEqual([v.rule for v in crossed_inline.violations], [RULE_MISMATCHED_TAG_NESTING])

        unclosed_b = audit_text("zh", "K.UnclosedB", "<b>未闭合加粗")
        self.assertEqual([v.rule for v in unclosed_b.violations], [RULE_UNCLOSED_INLINE_TAG])

        extra_br = audit_text("zh", "K.CloseBr", "第一行<br/>第二行</br>")
        self.assertEqual([v.rule for v in extra_br.violations], [RULE_EXTRA_CLOSE_INLINE_TAG])

        extra_font_inside_b = audit_text("zh", "K.ExtraInB", "<b>伤害</font></b>")
        self.assertEqual([v.rule for v in extra_font_inside_b.violations], [RULE_EXTRA_CLOSE_FONT_TAG])

        trunc_font = audit_text("zh", "K.TruncFont", '<font color="#FFCC00" 伤害')
        self.assertEqual([v.rule for v in trunc_font.violations], [RULE_UNCLOSED_TAG_BRACKET])

        trunc_eof = audit_text("zh", "K.TruncEof", "前置文本<font")
        self.assertEqual([v.rule for v in trunc_eof.violations], [RULE_UNCLOSED_TAG_BRACKET])

        trunc_before_br = audit_text("zh", "K.TruncBeforeBr", '<font color="#FFCC00"<br/>')
        self.assertEqual([v.rule for v in trunc_before_br.violations], [RULE_UNCLOSED_TAG_BRACKET])

        dbl_nl = audit_text("zh", "K.DoubleNl", r"第一行\\n第二行")
        self.assertEqual([v.rule for v in dbl_nl.violations], [RULE_INVALID_NEWLINE_ESCAPE])

        dangling_bs = audit_text("zh", "K.DanglingBs", "第一行\\")
        self.assertEqual([v.rule for v in dangling_bs.violations], [RULE_TRUNCATED_ESCAPE])

    def test_valid_dynamic_colors_br_nested_and_placeholders_zero_fp(self):
        samples = {
            "Dyn.HashVar": "<font color='#%color%'>伤害提升</font>",
            "Dyn.PlainVar": "<font color='%fontColor%'>暴击率提升</font>",
            "Static.UpperHex": "<font color='#FFCC00'>金币</font>",
            "Static.MixedHex": '<FONT COLOR="#a1B2c3" size="14"><b><i><u>嵌套</u></i></b></FONT>',
            "Void.BrForms": "第一行<br/>第二行<br>第三行<BR />第四行",
            "Placeholder.Market": "手续费 %rate%%（最低 %min% 金币）",
            "NonHtml.Brackets": "HP < 30% 且 Lv > 10 时触发 <技能名> 与 <button>",
            "Valid.Escapes": r"第一行\n第二行\t\"引号\"\\'单引号'\\",
        }
        report = run_gate({"zh": samples}, check_cross_locale=False)
        self.assertTrue(report.passed, msg=f"Unexpected violations: {report.violations}")
        self.assertEqual(report.violation_count, 0)
        self.assertEqual(report.dynamic_color_count, 2)

        self.assertEqual(is_valid_color_value("#FFCC00"), (True, False))
        self.assertEqual(is_valid_color_value("#%color%"), (True, True))
        self.assertEqual(is_valid_color_value("%fontColor%"), (True, True))
        self.assertEqual(is_valid_color_value("ff9999"), (False, False))

    def test_42_dynamic_color_placeholders_zero_false_positives(self):
        entries: dict[str, str] = {}
        for idx in range(42):
            color_expr = f"#%color_{idx}%" if idx % 2 == 0 else f"%fontColor_{idx}%"
            entries[f"UiAs.DynamicColor.{idx:02d}"] = (
                f'<font color="{color_expr}">动态染色词条 {idx}</font>'
            )
        report = run_gate({"zh": entries}, check_cross_locale=False)
        self.assertTrue(report.passed)
        self.assertEqual(report.violation_count, 0)
        self.assertEqual(report.dynamic_color_count, 42)

    def test_cross_locale_16_languages_font_mismatch_detected(self):
        locales = [
            "zh", "en", "ko", "ja", "de", "fr", "es", "pt",
            "ru", "th", "vi", "id", "tr", "pl", "it", "tw",
        ]
        locales_map: dict[str, dict[str, str]] = {}
        for loc in locales:
            locales_map[loc] = {
                "Skill.Crit": '<font color="#FFCC00">Crit</font> +10%\nNext',
                "Skill.Plain": "Plain description",
            }
        locales_map["zh"]["Skill.Crit"] = '<font color="#FFCC00">暴击</font> +10%\n下一行'
        locales_map["de"]["Skill.Crit"] = "Crit +10%\nNext"

        report = run_gate(locales_map, reference_locale="zh", check_cross_locale=True)
        self.assertFalse(report.passed)
        self.assertEqual(report.violation_count, 1)
        violation = report.violations[0]
        self.assertEqual(violation.locale, "de")
        self.assertEqual(violation.key, "Skill.Crit")
        self.assertEqual(violation.rule, RULE_CROSS_LOCALE_FONT_MISMATCH)

    def test_read_only_audit_never_mutates_input_strings(self):
        raw_text = "<font color='ff9999'>未闭合文本"
        entries = {"UiAs.Immutable": raw_text}
        report = run_gate({"zh": entries}, check_cross_locale=False)
        self.assertFalse(report.passed)
        self.assertEqual(entries["UiAs.Immutable"], raw_text)
        rules = {v.rule for v in report.violations}
        self.assertEqual(rules, {RULE_INVALID_COLOR_HEX, RULE_UNCLOSED_FONT_TAG})

    def test_kritika123_791_static_corpus_zero_violations(self):
        corpus = load_kritika123_static_corpus()
        self.assertEqual(len(corpus), 791)
        report = run_gate({"zh-CN": corpus}, check_cross_locale=False)
        self.assertTrue(report.passed, msg=f"Violations: {report.violations}")
        self.assertEqual(report.total_entries, 791)
        self.assertEqual(report.violation_count, 0)

    def test_external_locale_zh_json_cli_reproduces_baseline_counts(self):
        payload: dict[str, str] = {}
        for idx in range(357):
            payload[f"Unclosed.{idx:03d}"] = f'<font color="#FFCC00">未闭合条目 {idx}'
        for idx in range(40):
            payload[f"ExtraClose.{idx:02d}"] = f"多余闭标签 {idx}</font>"
        bad_colors = [
            "ff9999", "##FF0000", "#0xFFFFFF", "00ff00", "##112233",
            "#0x00FF00", "abcdef", "#FFF", "#12345", "#1234567",
            "#GG0000", "", "red",
        ]
        for idx, color in enumerate(bad_colors):
            payload[f"BadColor.{idx:02d}"] = f'<font color="{color}">坏色码 {idx}</font>'
        for idx in range(42):
            dyn = "#%color%" if idx % 2 == 0 else "%fontColor%"
            payload[f"DynColor.{idx:02d}"] = f'<font color="{dyn}">动态色码 {idx}</font>'

        with tempfile.TemporaryDirectory() as tmpdir:
            json_path = Path(tmpdir) / "locale_zh.json"
            json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                exit_code = main(["--locale-json", str(json_path), "--json"])
            self.assertEqual(exit_code, 1)
            data = json.loads(stdout.getvalue())
            self.assertFalse(data["passed"])
            self.assertEqual(data["total_entries"], 357 + 40 + 13 + 42)
            self.assertEqual(data["rule_counts"][RULE_UNCLOSED_FONT_TAG], 357)
            self.assertEqual(data["rule_counts"][RULE_EXTRA_CLOSE_FONT_TAG], 40)
            self.assertEqual(data["rule_counts"][RULE_INVALID_COLOR_HEX], 13)
            self.assertEqual(data["dynamic_color_count"], 42)
            self.assertTrue(all(v["locale"] == "zh" for v in data["violations"]))


if __name__ == "__main__":
    unittest.main()
