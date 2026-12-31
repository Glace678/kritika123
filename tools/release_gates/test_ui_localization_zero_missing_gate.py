# 【模块职责】L198 独立铁闸回归测试集，验证 791 静态语料零误报与 14 类注入缺陷 100% 检出。
# 【上游入口与下游输出】只读调用 ui_localization_zero_missing_gate 并验证内存夹具与临时 JSON 文件的 CLI 退出码。
# 【线程模型与不变量】所有测试使用只读语料或独立 TemporaryDirectory，绝不修改仓内任何存量文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】保持唯一专属测试文件，新增规则须同步补充正反例并确保全绿。

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

_GATE_DIR = str(Path(__file__).resolve().parent)
if _GATE_DIR not in sys.path:
    sys.path.insert(0, _GATE_DIR)

import ui_localization_zero_missing_gate as gate  # noqa: E402


class TestL198ReleaseGate(unittest.TestCase):
    def test_kritika123_791_static_corpus_zero_false_positives(self) -> None:
        corpus = gate.load_kritika123_static_corpus()
        self.assertEqual(len(corpus), 791)
        report = gate.audit_entries(corpus)
        self.assertTrue(report["passed"], msg=f"Unexpected violations: {report['violations']}")
        self.assertEqual(report["scanned_count"], 791)
        self.assertEqual(report["violation_count"], 0)
        self.assertEqual(report["by_rule"], {})

    def test_labels_85_baseline_width_18_and_zero_false_positives(self) -> None:
        corpus = gate.load_kritika123_static_corpus()
        label_entries = [e for e in corpus if e.category == "labels"]
        self.assertEqual(len(label_entries), 85)
        max_entry = max(label_entries, key=lambda e: gate.display_width(e.text))
        self.assertEqual(max_entry.key, "UiAs.Protocol_Validate.ValidateUse.INVALID_REQUIRE_ITEM")
        self.assertEqual(gate.display_width(max_entry.text), 18.0)
        report = gate.audit_entries(label_entries)
        self.assertTrue(report["passed"])
        self.assertEqual(report["violation_count"], 0)

    def test_catalog_deletion_patch_and_middle_dot_not_flagged(self) -> None:
        entries = [
            gate.LocaleEntry(
                key="Guide.Quest_Guide.Quest_Guide_026.BeginDesc",
                text="",
                category="patch",
                source="catalog.EDITS",
                is_deletion_patch=True,
            ),
            gate.LocaleEntry(key="UiAs.Title.MiddleDot", text="魔剑士·魔剑解放", category="labels", is_button=True),
            gate.LocaleEntry(key="Quest.Desc.Whitespace", text="第一行\t缩进\r\n第二行", category="description"),
        ]
        report = gate.audit_entries(entries)
        self.assertTrue(report["passed"], msg=str(report["violations"]))

    def test_western_european_and_diacritic_locales_zero_false_positives(self) -> None:
        samples = {
            "de-DE": "Ausrüstung verstärken: Größe, Übung, Straße, Ölpumpe",
            "fr-FR": "Épée légendaire : âme, cœur, façade, naïve, où, déjà",
            "es-ES": "¡Misión completada! Año nuevo, acción, pingüino, ¿listo?",
            "pt-BR": "Atenção: não há poções disponíveis, ações, coração, órgão",
            "pl-PL": "Zażółć gęślą jaźń: umiejętność, źródło, łucznik",
            "tr-TR": "Güçlendirme başarısız: öğe, ışınlanma, çağrı, şövalye",
            "vi-VN": "Cường hóa trang bị thành công: Kỹ năng đặc biệt, phần thưởng",
        }
        report = gate.audit_mapping(samples, config=gate.GateConfig(check_hangul=True))
        self.assertTrue(report["passed"], msg=f"False positive on diacritics: {report['violations']}")

    def test_encoding_and_invisible_character_defects_detected(self) -> None:
        cases = [
            ("k_fffd", "强化失败\ufffd请重试", "replacement_char"),
            ("k_ctrl_bell", "提示音\x07触发", "illegal_control_char"),
            ("k_ctrl_esc", "颜色\x1b[31m异常", "illegal_control_char"),
            ("k_ctrl_c1", "控制符\x85残留", "illegal_control_char"),
            ("k_zwsp", "任务描述\u200b零宽污染", "zero_width_or_bidi_char"),
            ("k_bidi", "双向控制\u202e反转", "zero_width_or_bidi_char"),
            ("k_wj", "词连接符\u2060隐藏", "zero_width_or_bidi_char"),
            ("k_bom", "\ufeff带有内嵌BOM的词条", "embedded_bom"),
        ]
        for key, text, expected_rule in cases:
            report = gate.audit_entries([gate.LocaleEntry(key=key, text=text)])
            self.assertFalse(report["passed"], msg=f"Expected failure for {key}")
            self.assertIn(expected_rule, report["by_rule"], msg=f"Missing {expected_rule} for {key}")

    def test_server_locale_zh_three_zwsp_samples_blocked(self) -> None:
        simulated_locale_zh = {
            "quest.101.desc": "前往港口击败\u200b海盗首领。",
            "quest.102.desc": "收集 5 份\u200b秘银矿石并交付铁匠。",
            "quest.103.desc": "与公会成员共同完成\u200b攻坚副本。",
            "quest.104.desc": "正常的简体中文任务描述。",
        }
        report = gate.audit_mapping(simulated_locale_zh, source="locale_zh.json")
        self.assertFalse(report["passed"])
        self.assertEqual(report["by_rule"].get("zero_width_or_bidi_char"), 3)
        self.assertEqual(report["violation_count"], 3)

    def test_gbk_and_latin1_mojibake_defects_detected(self) -> None:
        gbk_samples = [
            "手持锟斤拷测试武器",
            "内存溢出烫烫烫提示",
            "浠诲姟瀹屾垚濂栧姳",
            "涓\ue15f枃娴嬭瘯",
        ]
        for idx, text in enumerate(gbk_samples):
            report = gate.audit_entries([gate.LocaleEntry(key=f"gbk_{idx}", text=text)])
            self.assertIn("mojibake_gbk_utf8", report["by_rule"], msg=f"Missed GBK mojibake: {text!r}")

        latin1_samples = [
            "CafÃ© au lait",
            "Item Â· Enchant",
            "Heroâ€™s Sword",
            "ä¸­æ–‡测试",
            "ï»¿Header",
        ]
        for idx, text in enumerate(latin1_samples):
            report = gate.audit_entries([gate.LocaleEntry(key=f"lat1_{idx}", text=text)])
            self.assertIn("mojibake_latin1_utf8", report["by_rule"], msg=f"Missed Latin-1 mojibake: {text!r}")

    def test_button_width_overflow_richtext_stripping_and_multiline_exemption(self) -> None:
        rich_ok = '<font color="#ffcc00">所需道具不符合条件</font>'
        self.assertEqual(gate.display_width(rich_ok), 18.0)

        entries = [
            gate.LocaleEntry(key="UiAs.Btn.OkRich", text=rich_ok, category="labels", is_button=True),
            gate.LocaleEntry(
                key="UiAs.Btn.Overflow",
                text='<font color="#ff0000">这是一个明显超过二十四个展示单位上限的超长按钮文本</font>',
                category="labels",
                is_button=True,
            ),
            gate.LocaleEntry(
                key="Item.Skill.LongDescription",
                text="这是一个非常长的多行技能描述文本，用于说明冷却时间、攻击倍率与附加减益效果。\n第二行继续说明触发条件。",
                category="description",
            ),
        ]
        report = gate.audit_entries(entries)
        self.assertFalse(report["passed"])
        self.assertEqual(report["by_rule"], {"button_text_overflow": 1})
        self.assertEqual(report["violations"][0]["key"], "UiAs.Btn.Overflow")

        strict_cfg = gate.GateConfig(button_max_width=16.0)
        strict_report = gate.audit_entries([entries[0]], config=strict_cfg)
        self.assertEqual(strict_report["by_rule"], {"button_text_overflow": 1})

    def test_all_14_injected_defect_classes_100_percent_detection(self) -> None:
        injected = [
            gate.LocaleEntry(key="d01", text="包含\ufffd替换符"),
            gate.LocaleEntry(key="d02", text="包含\x07铃声控制符"),
            gate.LocaleEntry(key="d03", text="包含\u200b零宽字符"),
            gate.LocaleEntry(key="d04", text="\ufeff包含内嵌BOM"),
            gate.LocaleEntry(key="d05", text="包含锟斤拷乱码"),
            gate.LocaleEntry(key="d06", text="包含Ã©拉丁乱码"),
            gate.LocaleEntry(key="UiAs.Btn.TooLong", text="超长按钮文本一二三四五六七八九十", is_button=True),
            gate.LocaleEntry(key="d08", text="   "),
            gate.LocaleEntry(key="d09", text="残留한글未翻译"),
            gate.LocaleEntry(key="d10", text="待翻译 ??? 占位"),
            gate.LocaleEntry(key="d11", text="获得金币", reference_text="获得 %amount% 金币"),
            gate.LocaleEntry(key="d12", text='<font color="#fff">未闭合标签'),
            gate.LocaleEntry(key="d13", text="缺字豆腐块\u25a1"),
        ]
        reference_keys = [e.key for e in injected] + ["d14_missing_key"]
        report = gate.audit_entries(injected, reference_keys=reference_keys)
        self.assertFalse(report["passed"])
        detected_rules = set(report["by_rule"].keys())
        self.assertEqual(detected_rules, set(gate.ALL_RULE_IDS))
        self.assertEqual(len(detected_rules), 14)

    def test_cli_json_output_and_exit_codes(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gate.main(["--static-corpus"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["passed"])
        self.assertEqual(payload["scanned_count"], 791)

        with tempfile.TemporaryDirectory() as tmp:
            bad_path = Path(tmp) / "bad_locale.json"
            bad_path.write_text(json.dumps({"ui.btn.save": "保存\u200b设置"}), encoding="utf-8")
            err_out = io.StringIO()
            with contextlib.redirect_stdout(err_out):
                fail_code = gate.main(["--input", str(bad_path)])
            self.assertEqual(fail_code, 1)
            fail_payload = json.loads(err_out.getvalue())
            self.assertFalse(fail_payload["passed"])
            self.assertEqual(fail_payload["by_rule"], {"zero_width_or_bidi_char": 1})


if __name__ == "__main__":
    unittest.main()
