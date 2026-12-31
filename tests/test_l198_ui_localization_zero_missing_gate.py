# 【模块职责】验证 L198 独立发版铁闸的 16 语种清单校验、跨语种键差分、空值/占位符拦截与 791 条静态语料零误报基线。
# 【上游入口与下游输出】通过 unittest 调用 tools.release_gates.ui_localization_zero_missing_gate 的核心函数与 CLI，不修改任何存量资产。
# 【线程模型与不变量】纯内存与临时目录测试；合成缺陷注入要求 100% 检出并精确报告 locale 与 key，仓内静态基线要求 0 误报 PASS。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增校验规则时须同时补齐合成破坏性用例、合法对照用例及 CLI 退出码断言。

from __future__ import annotations

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.release_gates import ui_localization_zero_missing_gate as gate


def _make_valid_catalog() -> dict:
    locales = {}
    for locale in gate.EXPECTED_LOCALES:
        locales[locale] = {
            "archive": {"name": f"kritika_l10n_{locale}.zip", "bytes": 1024, "sha256": "a" * 64},
            "font": {"name": f"FontConfig_{locale}.txt", "bytes": 2048, "sha256": "b" * 64},
            "items": {"name": f"ItemName_{locale.lower()}", "bytes": 512, "sha256": "c" * 64},
        }
    return {"version": 1, "locales": locales}


class LanguageCatalogValidatorTests(unittest.TestCase):
    def test_real_catalog_passes_16_locale_validation(self) -> None:
        violations, meta = gate.validate_language_catalog()
        self.assertEqual(violations, [])
        self.assertEqual(meta["catalog_locales_checked"], 16)
        self.assertEqual(meta["expected_locales"], 16)

    def test_catalog_defects_detected_with_locale_and_key(self) -> None:
        broken = _make_valid_catalog()
        del broken["locales"]["vi-VN"]
        broken["locales"]["xx-XX"] = copy.deepcopy(broken["locales"]["en-EN"])
        broken["locales"]["de-DE"]["font"]["sha256"] = "ABCDEF"
        broken["locales"]["fr-FR"]["items"]["bytes"] = 0
        del broken["locales"]["ja-JP"]["archive"]

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "p18_language_catalog.json"
            path.write_text(json.dumps(broken), encoding="utf-8")
            violations, _ = gate.validate_language_catalog(path)

        found = {(v["rule"], v["locale"], v["key"]) for v in violations}
        self.assertIn(("catalog_missing_locale", "vi-VN", "locales"), found)
        self.assertIn(("catalog_extra_locale", "xx-XX", "locales"), found)
        self.assertIn(("catalog_invalid_sha256", "de-DE", "font.sha256"), found)
        self.assertIn(("catalog_invalid_bytes", "fr-FR", "items.bytes"), found)
        self.assertIn(("catalog_missing_section", "ja-JP", "archive"), found)


class PlaceholderSignatureTests(unittest.TestCase):
    def test_double_percent_and_named_suffix_not_misread_as_printf(self) -> None:
        sig = gate.extract_placeholder_signature("手续费 %rate%%（最低 %min% 金币，100%% 返还，80% 概率）")
        self.assertEqual(sig.syntax_errors, ())
        self.assertEqual(sig.printf_ordered, ())
        self.assertEqual(sig.printf_positional, ())
        self.assertEqual(dict(sig.named_counts), {"%min%": 1, "%rate%": 1})

    def test_printf_brace_and_named_extraction(self) -> None:
        sig = gate.extract_placeholder_signature("目标 %s 受到 %d 点伤害，槽位 {0} / {1:N0}，道具 %itemName%")
        self.assertEqual(sig.syntax_errors, ())
        self.assertEqual(sig.printf_ordered, ("%str", "%int"))
        self.assertEqual(dict(sig.brace_counts), {"{0}": 1, "{1:N0}": 1})
        self.assertEqual(dict(sig.named_counts), {"%itemName%": 1})

    def test_balanced_non_indexed_braces_and_escaped_braces_pass(self) -> None:
        sig = gate.extract_placeholder_signature("{{字面}} {已有技能精华} {0}")
        self.assertEqual(sig.syntax_errors, ())
        self.assertEqual(dict(sig.brace_counts), {"{0}": 1})


def _make_multilocale_defect_fixture() -> dict[str, dict[str, str]]:
    baseline = {
        "ui.ok": "欢迎 %s，等级 %d",
        "ui.brace": "获得 {0} 个 {1}",
        "ui.named": "手续费 %rate%%（最低 %min% 金币）",
        "ui.missing_in_en": "任务完成",
        "ui.blank_in_ja": "确认",
        "ui.todo_in_de": "退出",
        "ui.tbd_in_fr": "取消",
        "ui.missing_tag_in_es": "确定",
        "ui.debug_key_in_it": "设置",
        "ui.qmark_in_pt": "神秘人",
    }
    return {
        "zh-Hans": dict(baseline),
        "ko-KR": {
            "ui.ok": "환영합니다 %s, 레벨 %d",
            "ui.brace": "{1} {0}개 획득",
            "ui.named": "수수료 %rate%% (최소 %min% 골드)",
            "ui.missing_in_en": "퀘스트 완료",
            "ui.blank_in_ja": "확인",
            "ui.todo_in_de": "종료",
            "ui.tbd_in_fr": "취소",
            "ui.missing_tag_in_es": "확인",
            "ui.debug_key_in_it": "설정",
            "ui.qmark_in_pt": "수수께끼",
        },
        "en-EN": {
            "ui.ok": "Welcome %s, level %s",
            "ui.brace": "Got {0} items",
            "ui.named": "Fee %rate%%",
            "ui.blank_in_ja": "Confirm",
            "ui.todo_in_de": "Exit",
            "ui.tbd_in_fr": "Cancel",
            "ui.missing_tag_in_es": "OK",
            "ui.debug_key_in_it": "Settings",
            "ui.qmark_in_pt": "Mystery",
            "ui.extra_in_en": "Orphan key",
        },
        "ja-JP": {**baseline, "ui.blank_in_ja": "   \t  "},
        "de-DE": {**baseline, "ui.todo_in_de": "TODO translate exit"},
        "fr-FR": {**baseline, "ui.tbd_in_fr": "TBD"},
        "es-ES": {**baseline, "ui.missing_tag_in_es": "[MISSING]"},
        "it-IT": {**baseline, "ui.debug_key_in_it": "UI_STRING_KEY_SETTINGS"},
        "pt-BR": {**baseline, "ui.qmark_in_pt": "???"},
    }


class MultilocaleDefectInjectionTests(unittest.TestCase):
    def test_injected_multilocale_defects_100_percent_detected(self) -> None:
        report = gate.audit_multilocale_dictionaries(_make_multilocale_defect_fixture(), baseline_locale="zh-Hans")
        self.assertEqual(report["verdict"], "FAIL")
        found = {(v["rule"], v["locale"], v["key"]) for v in report["violations"]}
        expected = {
            ("missing_key", "en-EN", "ui.missing_in_en"),
            ("extra_key", "en-EN", "ui.extra_in_en"),
            ("placeholder_mismatch", "en-EN", "ui.ok"),
            ("placeholder_mismatch", "en-EN", "ui.brace"),
            ("placeholder_mismatch", "en-EN", "ui.named"),
            ("empty_or_blank_value", "ja-JP", "ui.blank_in_ja"),
            ("untranslated_placeholder", "de-DE", "ui.todo_in_de"),
            ("untranslated_placeholder", "fr-FR", "ui.tbd_in_fr"),
            ("untranslated_placeholder", "es-ES", "ui.missing_tag_in_es"),
            ("untranslated_placeholder", "it-IT", "ui.debug_key_in_it"),
            ("suspicious_qmark_stub", "pt-BR", "ui.qmark_in_pt"),
        }
        for item in expected:
            self.assertIn(item, found)
        self.assertFalse(any(v["locale"] == "ko-KR" for v in report["violations"]))

    def test_fontconfig_and_json_directory_loader_with_cli(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "FontConfig_zh-Hans.txt").write_text(
                '[FontConfig "zh-Hans"]\ntr "k.fmt" = "伤害 %d，道具 %itemName%"\ntr "k.pct" = "手续费 %rate%%"\n',
                encoding="utf-8",
            )
            (root / "en-EN.json").write_text(
                json.dumps({"k.fmt": "Damage %d, item %itemName%", "k.pct": "Fee %rate%%"}),
                encoding="utf-8",
            )
            out_path = root / "report.json"
            exit_code = gate.main(["--locales-dir", str(root), "--output", str(out_path)])
            self.assertEqual(exit_code, 0)
            report = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(report["verdict"], "PASS")
            self.assertEqual(report["violations"], [])


class StaticBaselineAndServerModeTests(unittest.TestCase):
    def test_static_baseline_791_entries_zero_false_positives(self) -> None:
        corpus, count = gate._load_static_polisher_corpus()
        self.assertEqual(count, 791)
        self.assertIn("catalog.EDITS:Guide.Quest_Guide.Quest_Guide_026.BeginDesc", corpus)
        self.assertIn("catalog.EDITS:UiAs.Market_Register.setKredCurrencyType.Gold", corpus)

        report = gate.run_static_baseline_gate()
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["violations"], [])
        self.assertEqual(report["catalog_locales_checked"], 16)
        self.assertEqual(report["static_entries_checked"], 791)

    def test_cli_default_mode_exits_zero(self) -> None:
        with TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "static_report.json"
            exit_code = gate.main(["--output", str(out_path)])
            self.assertEqual(exit_code, 0)
            report = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(report["verdict"], "PASS")
            self.assertEqual(report["static_entries_checked"], 791)

    def test_server_locale_json_mode_strict_vs_allow_qmark(self) -> None:
        sample = {
            "k.empty": "",
            "k.hangul": "掉落率上升 %x%%증가",
            "k.qmark": "???",
            "k.ok": "手续费 %rate%%（最低 %min% 金币）",
        }
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "locale_zh.json"
            path.write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")

            strict = gate.audit_server_locale_json(path)
            self.assertEqual(strict["verdict"], "FAIL")
            self.assertEqual(strict["violations_by_rule"], {
                "empty_or_blank_value": 1,
                "residual_hangul": 1,
                "suspicious_qmark_stub": 1,
            })

            relaxed = gate.audit_server_locale_json(path, allow_qmark_stub=True)
            self.assertEqual(relaxed["verdict"], "FAIL")
            self.assertEqual(relaxed["violations_by_rule"], {
                "empty_or_blank_value": 1,
                "residual_hangul": 1,
            })
            self.assertEqual(relaxed["warnings_by_rule"], {"suspicious_qmark_stub": 1})


if __name__ == "__main__":
    unittest.main()
