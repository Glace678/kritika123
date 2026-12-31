# 【模块职责】验证 UI 本地化零缺词发布铁闸的基线零误报与 14 类高危缺陷全检出能力。
# 【上游入口与下游输出】通过 unittest 驱动 ui_localization_zero_missing_gate CLI 与 API，使用临时目录构造注入夹具。
# 【线程模型与不变量】所有注入夹具仅写入 TemporaryDirectory，严禁修改仓库内任何存量资源或词库文件。
# 【安全修改指南】新增缺陷规则须在此同步补充注入用例并断言退出码、locale、key 与 rule 精确匹配。

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

GATE_DIR = Path(__file__).resolve().parent
REPO_ROOT = GATE_DIR.parents[1]
if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

import ui_localization_zero_missing_gate as gate  # noqa: E402


def _clean_locale_entries() -> dict[str, dict[str, str]]:
    base = {
        "UiAs.Common.Confirm": "Confirm",
        "UiAs.Shop.ConfirmButton": "Buy Now",
        "UiAs.Market.Fee": "Fee %rate%% (min %min%)",
        "UiAs.Alert.Body": "<color=#ffcc00>Ready</color><br/>Go!",
    }
    maps = {locale: dict(base) for locale in gate.EXPECTED_LOCALES}
    maps["zh-Hans"]["UiAs.Common.Confirm"] = "确认"
    maps["zh-Hans"]["UiAs.Shop.ConfirmButton"] = "立即购买"
    maps["zh-Hans"]["UiAs.Market.Fee"] = "手续费 %rate%%（最低 %min% 金币）"
    maps["ko-KR"]["UiAs.Common.Confirm"] = "확인"
    return maps


def _write_locale_dir(root: Path, locale_maps: dict[str, dict[str, object]]) -> Path:
    locale_dir = root / "locales"
    locale_dir.mkdir(parents=True, exist_ok=True)
    for locale, entries in locale_maps.items():
        path = locale_dir / f"{locale}.json"
        path.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
    return locale_dir


def _run_cli(args: list[str]) -> tuple[int, dict[str, object]]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = gate.main(args)
    raw = stdout.getvalue().strip() or stderr.getvalue().strip()
    return code, json.loads(raw)


class TestUiLocalizationZeroMissingGate(unittest.TestCase):
    def test_baseline_repo_passes_with_zero_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            json_out = Path(tmp) / "verdict.json"
            code, report = _run_cli([
                "--repo-root", str(REPO_ROOT),
                "--json-out", str(json_out),
            ])
            self.assertEqual(code, 0)
            self.assertEqual(report["verdict"], "PASS")
            self.assertEqual(report["violation_count"], 0)
            self.assertEqual(report["violations"], [])
            baseline = report["baseline"]
            self.assertEqual(baseline["catalog_locales"], 16)
            self.assertEqual(baseline["direct_words"], 688)
            self.assertEqual(baseline["labels_names"], 48)
            self.assertEqual(baseline["labels_direct"], 37)
            self.assertEqual(baseline["catalog_edits"], 18)
            self.assertEqual(baseline["static_corpus_total"], 791)
            self.assertEqual(json.loads(json_out.read_text(encoding="utf-8")), report)

    def test_clean_16_locale_snapshot_passes_and_allows_korean(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            locale_dir = _write_locale_dir(Path(tmp), _clean_locale_entries())
            code, report = _run_cli([
                "--repo-root", str(REPO_ROOT),
                "--locale-dir", str(locale_dir),
            ])
            self.assertEqual(code, 0)
            self.assertEqual(report["verdict"], "PASS")
            self.assertEqual(report["violation_count"], 0)

    def _assert_injected_defect(
        self,
        mutate_fn,
        expected_rule: str,
        expected_locale: str,
        expected_key: str,
    ) -> None:
        maps = _clean_locale_entries()
        mutate_fn(maps)
        with tempfile.TemporaryDirectory() as tmp:
            locale_dir = _write_locale_dir(Path(tmp), maps)
            code, report = _run_cli([
                "--repo-root", str(REPO_ROOT),
                "--locale-dir", str(locale_dir),
            ])
            self.assertNotEqual(code, 0)
            self.assertEqual(report["verdict"], "FAIL")
            matched = [
                item for item in report["violations"]
                if item["rule"] == expected_rule
                and item["locale"] == expected_locale
                and item["key"] == expected_key
            ]
            self.assertTrue(
                matched,
                f"Expected ({expected_rule}, {expected_locale}, {expected_key}) in {report['violations']}",
            )

    def test_01_defect_missing_locale(self) -> None:
        def mutate(maps: dict[str, dict[str, object]]) -> None:
            del maps["tr-TR"]

        self._assert_injected_defect(mutate, "missing_locale", "tr-TR", "locale_map")
        bad_catalog = {"version": 1, "locales": {"zh-Hans": {}}}
        catalog_issues = gate.validate_language_catalog(bad_catalog)
        self.assertTrue(any(item["rule"] == "missing_locale" for item in catalog_issues))

    def test_02_defect_missing_key(self) -> None:
        def mutate(maps: dict[str, dict[str, object]]) -> None:
            del maps["ja-JP"]["UiAs.Common.Confirm"]

        self._assert_injected_defect(mutate, "missing_key", "ja-JP", "UiAs.Common.Confirm")

    def test_03_defect_empty_or_blank_value(self) -> None:
        def mutate(maps: dict[str, dict[str, object]]) -> None:
            maps["fr-FR"]["UiAs.Common.Confirm"] = "   "

        self._assert_injected_defect(
            mutate, "empty_or_blank_value", "fr-FR", "UiAs.Common.Confirm"
        )

    def test_04_defect_untranslated_key_echo(self) -> None:
        def mutate(maps: dict[str, dict[str, object]]) -> None:
            maps["de-DE"]["UiAs.Common.Confirm"] = "UI_STRING_KEY_SHOP_CONFIRM"

        self._assert_injected_defect(
            mutate, "untranslated_key_echo", "de-DE", "UiAs.Common.Confirm"
        )

    def test_05_defect_residual_hangul(self) -> None:
        def mutate(maps: dict[str, dict[str, object]]) -> None:
            maps["zh-Hans"]["UiAs.Common.Confirm"] = "确认 강화"

        self._assert_injected_defect(mutate, "residual_hangul", "zh-Hans", "UiAs.Common.Confirm")

    def test_06_defect_punctuation_only_value(self) -> None:
        def mutate(maps: dict[str, dict[str, object]]) -> None:
            maps["es-ES"]["UiAs.Common.Confirm"] = "..."

        self._assert_injected_defect(
            mutate, "punctuation_only_value", "es-ES", "UiAs.Common.Confirm"
        )

    def test_07_defect_unclosed_richtext_tag(self) -> None:
        def mutate(maps: dict[str, dict[str, object]]) -> None:
            maps["en-EN"]["UiAs.Alert.Body"] = "<font color='#ff0000'>Warning"

        self._assert_injected_defect(
            mutate, "unclosed_richtext_tag", "en-EN", "UiAs.Alert.Body"
        )

    def test_08_defect_invalid_escape_sequence(self) -> None:
        def mutate(maps: dict[str, dict[str, object]]) -> None:
            maps["ru-RU"]["UiAs.Alert.Body"] = "Line1\\qLine2"

        self._assert_injected_defect(
            mutate, "invalid_escape_sequence", "ru-RU", "UiAs.Alert.Body"
        )

    def test_09_defect_unbalanced_brackets(self) -> None:
        def mutate(maps: dict[str, dict[str, object]]) -> None:
            maps["pt-BR"]["UiAs.Common.Confirm"] = "Confirm (Now"

        self._assert_injected_defect(
            mutate, "unbalanced_brackets", "pt-BR", "UiAs.Common.Confirm"
        )

    def test_10_defect_broken_placeholder(self) -> None:
        def mutate(maps: dict[str, dict[str, object]]) -> None:
            maps["it-IT"]["UiAs.Market.Fee"] = "Tassa %rate (min %min%)"

        self._assert_injected_defect(mutate, "broken_placeholder", "it-IT", "UiAs.Market.Fee")

    def test_11_defect_placeholder_mismatch(self) -> None:
        def mutate(maps: dict[str, dict[str, object]]) -> None:
            maps["vi-VN"]["UiAs.Market.Fee"] = "Phi %rate%%"

        self._assert_injected_defect(mutate, "placeholder_mismatch", "vi-VN", "UiAs.Market.Fee")

    def test_12_defect_encoding_mojibake(self) -> None:
        def mutate(maps: dict[str, dict[str, object]]) -> None:
            maps["pl-PL"]["UiAs.Common.Confirm"] = "Potwierdz \ufffd"

        self._assert_injected_defect(mutate, "encoding_mojibake", "pl-PL", "UiAs.Common.Confirm")

    def test_13_defect_control_char_or_quote(self) -> None:
        def mutate(maps: dict[str, dict[str, object]]) -> None:
            maps["th-TH"]["UiAs.Common.Confirm"] = "Confirm\x00Now"

        self._assert_injected_defect(
            mutate, "control_char_or_quote", "th-TH", "UiAs.Common.Confirm"
        )

    def test_14_defect_button_text_overflow(self) -> None:
        def mutate(maps: dict[str, dict[str, object]]) -> None:
            maps["id-ID"]["UiAs.Shop.ConfirmButton"] = "Konfirmasi Pembelian Sekarang Juga"

        self._assert_injected_defect(
            mutate, "button_text_overflow", "id-ID", "UiAs.Shop.ConfirmButton"
        )

    def test_all_14_defect_rules_are_registered_and_covered(self) -> None:
        self.assertEqual(len(gate.DEFECT_RULES), 14)

    def test_server_locale_json_detects_defect_and_missing_repo_returns_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            srv_path = Path(tmp) / "server_locale.json"
            srv_path.write_text(
                json.dumps({"UiAs.Server.Mail": "Mail ???"}, ensure_ascii=False),
                encoding="utf-8",
            )
            code, report = _run_cli([
                "--repo-root", str(REPO_ROOT),
                "--server-locale-json", str(srv_path),
            ])
            self.assertEqual(code, 1)
            self.assertEqual(report["verdict"], "FAIL")
            self.assertEqual(report["summary_by_rule"], {"untranslated_key_echo": 1})
            err_code, err_report = _run_cli(["--repo-root", str(Path(tmp) / "nonexistent")])
            self.assertEqual(err_code, 2)
            self.assertEqual(err_report["verdict"], "ERROR")


if __name__ == "__main__":
    unittest.main()
