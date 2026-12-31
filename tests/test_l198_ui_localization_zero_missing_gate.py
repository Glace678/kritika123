# 【模块职责】验证 L198 独立本地化铁闸的 16 语种清单校验、跨语种键差分、空值/占位符拦截与 791 条静态语料零误报。
# 【上游入口与下游输出】通过 unittest 调用 tools/release_gates/ui_localization_zero_missing_gate.py，构造合成夹具并断言检出率与精确 locale/key。
# 【线程模型与不变量】纯只读与临时目录测试，不修改仓库任何存量文件或语言包。
# 【安全修改指南】新增检测类别或占位符规则时须同步补充破坏性注入用例与合法对照用例。

from __future__ import annotations

import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout

from tools.release_gates import ui_localization_zero_missing_gate as gate


REPO_ROOT = Path(__file__).resolve().parents[1]
CATALOG_PATH = REPO_ROOT / "config" / "p18_language_catalog.json"


def _clean_multilocale_fixture() -> dict[str, dict[str, str]]:
    return {
        "zh-Hans": {
            "Combat.Damage": "%s 造成了 %d 点伤害（暴击 %.1f%%）",
            "Combat.Positional": "对 %2$d 点伤害的 %1$s",
            "Ui.Brace": "玩家 {0} 获得了 {1} 金币（再次确认 {0}）",
            "Ui.Market.Fee": "手续费 %rate%%（最低 %min% 金币）",
            "Ui.Plain": "全部完成",
        },
        "ko-KR": {
            "Combat.Damage": "%s 이(가) %d 피해를 입혔습니다 (치명타 %.1f%%)",
            "Combat.Positional": "%1$s 의 피해 %2$d",
            "Ui.Brace": "{0} 님이 {1} 골드를 획득 ({0})",
            "Ui.Market.Fee": "수수료 %rate%% (최소 %min% 골드)",
            "Ui.Plain": "모두 완료",
        },
        "es-ES": {
            "Combat.Damage": "%s infligió %d de daño (crítico %.1f%%)",
            "Combat.Positional": "%1$s causó %2$d de daño",
            "Ui.Brace": "{0} recibió {1} oro ({0})",
            "Ui.Market.Fee": "Comisión %rate%% (mínimo %min% oro)",
            "Ui.Plain": "Completar todo",
        },
    }


def _find_violations(report: dict, category: str, locale: str, key: str) -> list[dict]:
    return [
        v for v in report["violations"]
        if v["category"] == category and v["locale"] == locale and v["key"] == key
    ]


class L198CatalogValidationTests(unittest.TestCase):
    def test_real_16_locale_catalog_passes(self):
        result = gate.validate_language_catalog(CATALOG_PATH)
        self.assertEqual(result["checked_locales"], 16)
        self.assertEqual(result["violations"], [])

    def test_catalog_defects_detected_with_exact_locale_and_key(self):
        raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        tampered = copy.deepcopy(raw)
        del tampered["locales"]["tr-TR"]
        tampered["locales"]["ja-JP"]["font"]["sha256"] = "ABCDEF"
        tampered["locales"]["de-DE"]["items"]["bytes"] = 0
        tampered["locales"]["fr-FR"]["archive"] = "not-a-dict"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad_catalog.json"
            path.write_text(json.dumps(tampered), encoding="utf-8")
            result = gate.validate_language_catalog(path)
        self.assertEqual(result["checked_locales"], 15)
        self.assertTrue(_find_violations(result, "catalog_metadata", "tr-TR", "locales.tr-TR"))
        self.assertTrue(_find_violations(result, "catalog_metadata", "ja-JP", "locales.ja-JP.font.sha256"))
        self.assertTrue(_find_violations(result, "catalog_metadata", "de-DE", "locales.de-DE.items.bytes"))
        self.assertTrue(_find_violations(result, "catalog_metadata", "fr-FR", "locales.fr-FR.archive"))


class L198CrossLocaleDiffAndPlaceholderTests(unittest.TestCase):
    def test_clean_multilocale_fixture_has_zero_false_positives(self):
        report = gate.audit_locale_dictionaries(_clean_multilocale_fixture(), baseline_locale="zh-Hans")
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["violations"], [])
        self.assertEqual(report["locales_checked"], ["es-ES", "ko-KR", "zh-Hans"])

    def test_injected_key_and_value_defects_100_percent_detected(self):
        data = _clean_multilocale_fixture()
        data["en-EN"] = dict(data["zh-Hans"])
        del data["en-EN"]["Ui.Plain"]
        data["en-EN"]["Ui.ExtraDrift"] = "Extra key"
        data["en-EN"]["Ui.Market.Fee"] = ""
        data["de-DE"] = dict(data["zh-Hans"])
        data["de-DE"]["Ui.Plain"] = "   \t\n  "
        data["fr-FR"] = dict(data["zh-Hans"])
        data["fr-FR"]["Ui.Plain"] = "TODO translate later"
        data["ja-JP"] = dict(data["zh-Hans"])
        data["ja-JP"]["Ui.Plain"] = "TBD"
        data["it-IT"] = dict(data["zh-Hans"])
        data["it-IT"]["Ui.Plain"] = "[MISSING]"
        data["pl-PL"] = dict(data["zh-Hans"])
        data["pl-PL"]["Ui.Plain"] = "UI_STRING_KEY_42"
        data["ru-RU"] = dict(data["zh-Hans"])
        data["ru-RU"]["Ui.Plain"] = "???"
        data["vi-VN"] = dict(data["zh-Hans"])
        data["vi-VN"]["Ui.Plain"] = "残余 한글 텍스트"

        report = gate.audit_locale_dictionaries(data, baseline_locale="zh-Hans", strict_qmark=True)
        self.assertEqual(report["verdict"], "FAIL")
        expected = [
            ("missing_key", "en-EN", "Ui.Plain"),
            ("extra_key", "en-EN", "Ui.ExtraDrift"),
            ("empty_value", "en-EN", "Ui.Market.Fee"),
            ("empty_value", "de-DE", "Ui.Plain"),
            ("untranslated_placeholder", "fr-FR", "Ui.Plain"),
            ("untranslated_placeholder", "ja-JP", "Ui.Plain"),
            ("untranslated_placeholder", "it-IT", "Ui.Plain"),
            ("untranslated_placeholder", "pl-PL", "Ui.Plain"),
            ("suspicious_qmark_stub", "ru-RU", "Ui.Plain"),
            ("hangul_residual", "vi-VN", "Ui.Plain"),
        ]
        for category, locale, key in expected:
            with self.subTest(category=category, locale=locale, key=key):
                self.assertTrue(_find_violations(report, category, locale, key))

    def test_injected_placeholder_mismatches_100_percent_detected(self):
        data = _clean_multilocale_fixture()
        data["en-EN"] = {
            "Combat.Damage": "%s dealt %s damage (crit %.1f%%)",
            "Combat.Positional": "%1$d dealt %2$s damage",
            "Ui.Brace": "Player {0} got gold ({0})",
            "Ui.Market.Fee": "Fee %rate%% (min gold)",
            "Ui.Plain": "All done",
        }
        data["fr-FR"] = {
            "Combat.Damage": "%d infligé par %s (crit %.1f%%)",
            "Combat.Positional": "%1$s a infligé %2$d",
            "Ui.Brace": "Joueur {0} a reçu {1} or",
            "Ui.Market.Fee": "Frais %rate%% (min %min% %min%)",
            "Ui.Plain": "Terminé",
        }
        report = gate.audit_locale_dictionaries(data, baseline_locale="zh-Hans")
        self.assertEqual(report["verdict"], "FAIL")
        expected = [
            ("placeholder_mismatch", "en-EN", "Combat.Damage"),
            ("placeholder_mismatch", "en-EN", "Combat.Positional"),
            ("placeholder_mismatch", "en-EN", "Ui.Brace"),
            ("placeholder_mismatch", "en-EN", "Ui.Market.Fee"),
            ("placeholder_mismatch", "fr-FR", "Combat.Damage"),
            ("placeholder_mismatch", "fr-FR", "Ui.Brace"),
            ("placeholder_mismatch", "fr-FR", "Ui.Market.Fee"),
        ]
        for category, locale, key in expected:
            with self.subTest(category=category, locale=locale, key=key):
                self.assertTrue(_find_violations(report, category, locale, key))

    def test_rate_double_percent_escape_signature(self):
        sig = gate.extract_placeholder_signature("手续费 %rate%%（最低 %min% 金币）")
        self.assertEqual(sig.named_specs, ["%rate%", "%min%"])
        self.assertEqual(sig.printf_specs, [])
        self.assertEqual(sig.brace_specs, [])
        self.assertEqual(sig.errors, [])

    def test_fontconfig_loader_and_locale_dir_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zh_txt = '\ufeff[FontConfig "zh-Hans"]\ntr "K.A" = "伤害 %d"\ntr "K.B" = "道具 %itemName%"\n'
            en_txt = '[FontConfig "en-EN"]\ntr "K.A" = "Damage %s"\ntr "K.C" = "Extra"\n'
            (root / "FontConfig_zh-Hans.txt").write_text(zh_txt, encoding="utf-8")
            (root / "FontConfig_en-EN.txt").write_text(en_txt, encoding="utf-8")
            loaded = gate.load_locale_dir(root)
            report = gate.audit_locale_dictionaries(loaded, baseline_locale="zh-Hans")
        self.assertEqual(report["verdict"], "FAIL")
        self.assertTrue(_find_violations(report, "missing_key", "en-EN", "K.B"))
        self.assertTrue(_find_violations(report, "extra_key", "en-EN", "K.C"))
        self.assertTrue(_find_violations(report, "placeholder_mismatch", "en-EN", "K.A"))


class L198StaticRegressionAndCliTests(unittest.TestCase):
    def test_static_corpus_791_entries_zero_false_positives(self):
        report = gate.audit_static_corpus(repo_root=REPO_ROOT, catalog_path=CATALOG_PATH)
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["violations"], [])
        self.assertEqual(report["catalog_locales_checked"], 16)
        self.assertEqual(report["static_entries_checked"], 791)

    def test_cli_default_mode_and_server_locale_json_mode(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = gate.main([])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["verdict"], "PASS")
        self.assertEqual(parsed["static_entries_checked"], 791)

        with tempfile.TemporaryDirectory() as tmp:
            srv_json = Path(tmp) / "locale_zh.json"
            srv_json.write_text(
                json.dumps({
                    "K.Ok": "正常文本 %rate%%",
                    "K.Empty": "",
                    "K.Hangul": "残余 한글",
                    "K.Qmark": "???",
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            strict_buf = io.StringIO()
            with redirect_stdout(strict_buf):
                rc_strict = gate.main(["--server-locale-json", str(srv_json)])
            self.assertEqual(rc_strict, 1)
            strict_rep = json.loads(strict_buf.getvalue())
            self.assertEqual(strict_rep["summary"]["empty_value"], 1)
            self.assertEqual(strict_rep["summary"]["hangul_residual"], 1)
            self.assertEqual(strict_rep["summary"]["suspicious_qmark_stub"], 1)

            relaxed_buf = io.StringIO()
            with redirect_stdout(relaxed_buf):
                rc_relaxed = gate.main(["--server-locale-json", str(srv_json), "--allow-qmark-stub"])
            self.assertEqual(rc_relaxed, 1)
            relaxed_rep = json.loads(relaxed_buf.getvalue())
            self.assertNotIn("suspicious_qmark_stub", relaxed_rep["summary"])
            self.assertEqual(relaxed_rep["warning_summary"]["suspicious_qmark_stub"], 1)


if __name__ == "__main__":
    unittest.main()
