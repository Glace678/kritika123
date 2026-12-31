# 【模块职责】验证 UI 本地化发布铁闸的静态基线零误报及 14 类高危本地化缺陷 100% 阻断能力。
# 【上游入口与下游输出】通过 unittest 与临时夹具调用 ui_localization_zero_missing_gate 的 API 与 CLI，校验退出码与 JSON 裁决。
# 【线程模型与不变量】所有注入用例均在独立 TemporaryDirectory 中构造，绝不修改仓库存量词库或配置文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增门禁规则须同步补充对应注入用例与正例回归，保持基线 791 词条 0 误报。

from __future__ import annotations

from collections import namedtuple
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

GATE_DIR = Path(__file__).resolve().parent
REPO_ROOT = GATE_DIR.parent.parent
if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

import ui_localization_zero_missing_gate as gate  # noqa: E402

FakeEdit = namedtuple("FakeEdit", ["line_sha256", "start", "stop", "replacement", "kind"])


class UiLocalizationZeroMissingGateTest(unittest.TestCase):
    def _write_temp_repo_with_catalog(self, tmp: Path, catalog_obj: dict) -> Path:
        cfg_dir = tmp / "config"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "p18_language_catalog.json").write_text(
            json.dumps(catalog_obj, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        link_src = REPO_ROOT / "kritika_client_toolkit"
        (tmp / "kritika_client_toolkit").symlink_to(link_src, target_is_directory=True)
        return tmp

    def _run_cli_with_server_snapshot(self, payload: dict) -> tuple[int, dict]:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            snap = tmp / "server_locales.json"
            out = tmp / "verdict.json"
            snap.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            code = gate.main([
                "--repo-root", str(REPO_ROOT),
                "--server-locale-json", str(snap),
                "--json-out", str(out),
            ])
            return code, json.loads(out.read_text(encoding="utf-8"))

    def _assert_rule_hit(self, violations: list[dict], *, locale: str, key: str, rule: str) -> None:
        matched = [
            v for v in violations
            if v["locale"] == locale and v["key"] == key and v["rule"] == rule
        ]
        self.assertTrue(
            matched,
            f"Expected violation ({locale}, {key}, {rule}) not found in {violations}",
        )

    def test_baseline_repo_passes_with_zero_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            out_path = Path(tmp_str) / "l198_verdict.json"
            code = gate.main(["--repo-root", str(REPO_ROOT), "--json-out", str(out_path)])
            self.assertEqual(code, 0)
            report = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(report["verdict"], "PASS")
            self.assertEqual(len(report["locales_checked"]), 16)
            self.assertEqual(report["static_corpus_counts"]["words"], 688)
            self.assertEqual(report["static_corpus_counts"]["labels_names"], 48)
            self.assertEqual(report["static_corpus_counts"]["labels_direct"], 37)
            self.assertEqual(report["static_corpus_counts"]["catalog_edits"], 18)
            self.assertEqual(report["static_corpus_counts"]["total"], 791)
            self.assertEqual(report["total_violations"], 0)
            self.assertEqual(report["violations"], [])

    def test_clean_locale_dir_snapshot_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            loc_dir = tmp / "locales"
            loc_dir.mkdir()
            (loc_dir / "zh-Hans.json").write_text(
                json.dumps({
                    "UiAs.Shop.ConfirmBtn": "<color=#00FF00>确认购买</color>",
                    "UiAs.Shop.Cost": "消耗 %cost% 金币获得 {count} 个道具<br/>",
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            (loc_dir / "ko-KR.json").write_text(
                json.dumps({
                    "UiAs.Shop.ConfirmBtn": "<color=#00FF00>구매 확인</color>",
                    "UiAs.Shop.Cost": "%cost% 골드로 {count}개 획득<br/>",
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            out = tmp / "verdict.json"
            code = gate.main([
                "--repo-root", str(REPO_ROOT),
                "--locale-dir", str(loc_dir),
                "--json-out", str(out),
            ])
            self.assertEqual(code, 0)
            report = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(report["verdict"], "PASS")
            self.assertEqual(report["total_violations"], 0)

    def test_01_catalog_missing_locale_blocked(self) -> None:
        orig = json.loads((REPO_ROOT / "config" / "p18_language_catalog.json").read_text(encoding="utf-8"))
        mutated = copy.deepcopy(orig)
        del mutated["locales"]["th-TH"]
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = self._write_temp_repo_with_catalog(Path(tmp_str), mutated)
            out = tmp / "verdict.json"
            code = gate.main(["--repo-root", str(tmp), "--json-out", str(out)])
            self.assertEqual(code, 1)
            report = json.loads(out.read_text(encoding="utf-8"))
            self._assert_rule_hit(
                report["violations"],
                locale="th-TH",
                key="catalog.locales.th-TH",
                rule="catalog_missing_locale",
            )

    def test_02_catalog_invalid_artifact_meta_blocked(self) -> None:
        orig = json.loads((REPO_ROOT / "config" / "p18_language_catalog.json").read_text(encoding="utf-8"))
        mutated = copy.deepcopy(orig)
        mutated["locales"]["de-DE"]["archive"]["sha256"] = "bad-sha256"
        mutated["locales"]["de-DE"]["font"]["bytes"] = 0
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = self._write_temp_repo_with_catalog(Path(tmp_str), mutated)
            out = tmp / "verdict.json"
            code = gate.main(["--repo-root", str(tmp), "--json-out", str(out)])
            self.assertEqual(code, 1)
            report = json.loads(out.read_text(encoding="utf-8"))
            self._assert_rule_hit(
                report["violations"],
                locale="de-DE",
                key="catalog.locales.de-DE.archive",
                rule="catalog_invalid_artifact_meta",
            )
            self._assert_rule_hit(
                report["violations"],
                locale="de-DE",
                key="catalog.locales.de-DE.font",
                rule="catalog_invalid_artifact_meta",
            )

    def test_03_missing_translation_key_blocked(self) -> None:
        code, report = self._run_cli_with_server_snapshot({
            "zh-Hans": {"UiAs.Shop.Buy": "立即购买", "UiAs.Shop.Sell": "出售"},
            "ja-JP": {"UiAs.Shop.Buy": "今すぐ購入"},
        })
        self.assertEqual(code, 1)
        self._assert_rule_hit(
            report["violations"],
            locale="ja-JP",
            key="UiAs.Shop.Sell",
            rule="missing_translation_key",
        )

    def test_04_blank_or_empty_value_blocked(self) -> None:
        code, report = self._run_cli_with_server_snapshot({
            "zh-Hans": {"UiAs.Shop.Cancel": "取消"},
            "en-EN": {"UiAs.Shop.Cancel": "   "},
        })
        self.assertEqual(code, 1)
        self._assert_rule_hit(
            report["violations"],
            locale="en-EN",
            key="UiAs.Shop.Cancel",
            rule="blank_or_empty_value",
        )

    def test_05_untranslated_placeholder_token_blocked(self) -> None:
        code, report = self._run_cli_with_server_snapshot({
            "zh-Hans": {"UiAs.Quest.Headline": "???"},
            "fr-FR": {"UiAs.Quest.Headline": "UI_STRING_KEY_QUEST_01"},
        })
        self.assertEqual(code, 1)
        self._assert_rule_hit(
            report["violations"],
            locale="zh-Hans",
            key="UiAs.Quest.Headline",
            rule="untranslated_placeholder_token",
        )
        self._assert_rule_hit(
            report["violations"],
            locale="fr-FR",
            key="UiAs.Quest.Headline",
            rule="untranslated_placeholder_token",
        )

    def test_06_residual_hangul_in_target_blocked(self) -> None:
        code, report = self._run_cli_with_server_snapshot({
            "zh-Hans": {"UiAs.Skill.Burst": "剑气斩 스킬"},
            "ko-KR": {"UiAs.Skill.Burst": "검기참 스킬"},
        })
        self.assertEqual(code, 1)
        self._assert_rule_hit(
            report["violations"],
            locale="zh-Hans",
            key="UiAs.Skill.Burst",
            rule="residual_hangul_in_target",
        )
        ko_hits = [v for v in report["violations"] if v["locale"] == "ko-KR"]
        self.assertEqual(ko_hits, [])

    def test_07_rich_text_tag_unclosed_or_mismatched_blocked(self) -> None:
        code, report = self._run_cli_with_server_snapshot({
            "zh-Hans": {
                "UiAs.Tooltip.Unclosed": "<color=#FF0000>暴击伤害提升",
                "UiAs.Tooltip.Mismatched": "<b><i>武器强化</b></i>",
            },
        })
        self.assertEqual(code, 1)
        self._assert_rule_hit(
            report["violations"],
            locale="zh-Hans",
            key="UiAs.Tooltip.Unclosed",
            rule="rich_text_tag_unclosed_or_mismatched",
        )
        self._assert_rule_hit(
            report["violations"],
            locale="zh-Hans",
            key="UiAs.Tooltip.Mismatched",
            rule="rich_text_tag_unclosed_or_mismatched",
        )

    def test_08_placeholder_parity_mismatch_blocked(self) -> None:
        code, report = self._run_cli_with_server_snapshot({
            "zh-Hans": {"UiAs.Market.Fee": "消耗 %cost% 金币获得 {count} 个道具"},
            "en-EN": {"UiAs.Market.Fee": "Spend %cost% gold"},
        })
        self.assertEqual(code, 1)
        self._assert_rule_hit(
            report["violations"],
            locale="en-EN",
            key="UiAs.Market.Fee",
            rule="placeholder_parity_mismatch",
        )

    def test_09_malformed_placeholder_syntax_blocked(self) -> None:
        code, report = self._run_cli_with_server_snapshot({
            "zh-Hans": {"UiAs.Craft.Cost": "强化费用 %costGold"},
            "ru-RU": {"UiAs.Craft.Cost": "Урон {damage"},
        })
        self.assertEqual(code, 1)
        self._assert_rule_hit(
            report["violations"],
            locale="zh-Hans",
            key="UiAs.Craft.Cost",
            rule="malformed_placeholder_syntax",
        )
        self._assert_rule_hit(
            report["violations"],
            locale="ru-RU",
            key="UiAs.Craft.Cost",
            rule="malformed_placeholder_syntax",
        )

    def test_10_mojibake_or_replacement_char_blocked(self) -> None:
        code, report = self._run_cli_with_server_snapshot({
            "zh-Hant": {"UiAs.Enhance.Fail": "裝備強化\ufffd失敗"},
            "vi-VN": {"UiAs.Enhance.Fail": "Cường hóa \u25a1 thất bại"},
        })
        self.assertEqual(code, 1)
        self._assert_rule_hit(
            report["violations"],
            locale="zh-Hant",
            key="UiAs.Enhance.Fail",
            rule="mojibake_or_replacement_char",
        )
        self._assert_rule_hit(
            report["violations"],
            locale="vi-VN",
            key="UiAs.Enhance.Fail",
            rule="mojibake_or_replacement_char",
        )

    def test_11_forbidden_control_or_bad_escape_blocked(self) -> None:
        code, report = self._run_cli_with_server_snapshot({
            "es-ES": {"UiAs.Combat.Crit": "Daño\x07crítico"},
            "pt-BR": {"UiAs.Combat.Crit": "Ataque\\\\nforte"},
        })
        self.assertEqual(code, 1)
        self._assert_rule_hit(
            report["violations"],
            locale="es-ES",
            key="UiAs.Combat.Crit",
            rule="forbidden_control_or_bad_escape",
        )
        self._assert_rule_hit(
            report["violations"],
            locale="pt-BR",
            key="UiAs.Combat.Crit",
            rule="forbidden_control_or_bad_escape",
        )

    def test_12_fullwidth_mixed_anomaly_blocked(self) -> None:
        code, report = self._run_cli_with_server_snapshot({
            "zh-Hans": {
                "UiAs.Stat.Attack": "攻击力＋１０％",
                "UiAs.Stat.Paren": "魔剑士（强化)",
            },
        })
        self.assertEqual(code, 1)
        self._assert_rule_hit(
            report["violations"],
            locale="zh-Hans",
            key="UiAs.Stat.Attack",
            rule="fullwidth_mixed_anomaly",
        )
        self._assert_rule_hit(
            report["violations"],
            locale="zh-Hans",
            key="UiAs.Stat.Paren",
            rule="fullwidth_mixed_anomaly",
        )

    def test_13_button_text_overflow_blocked(self) -> None:
        code, report = self._run_cli_with_server_snapshot({
            "zh-Hans": {"UiAs.Market.ConfirmButton": "确认购买"},
            "de-DE": {
                "UiAs.Market.ConfirmButton": "Auktionshaus-Kaufbestätigung jetzt unwiderruflich ausführen",
            },
        })
        self.assertEqual(code, 1)
        self._assert_rule_hit(
            report["violations"],
            locale="de-DE",
            key="UiAs.Market.ConfirmButton",
            rule="button_text_overflow",
        )

    def test_14_invalid_static_entry_integrity_blocked(self) -> None:
        hashed_violations = gate._audit_hashed_table(
            {"not-a-sha256": '含"双引号'},
            "direct.words",
            is_button=False,
            button_width_limit=36,
        )
        self._assert_rule_hit(
            hashed_violations,
            locale="zh-Hans",
            key="direct.words.not-a-sha256",
            rule="invalid_static_entry_integrity",
        )
        bad_edits = {
            "UiAs.Broken.Edit": FakeEdit("bad_digest", 10, 5, "正常文本", "unknown_kind"),
        }
        edit_violations = gate._audit_catalog_edits_readonly(bad_edits, button_width_limit=36)
        self._assert_rule_hit(
            edit_violations,
            locale="zh-Hans",
            key="catalog.EDITS.UiAs.Broken.Edit",
            rule="invalid_static_entry_integrity",
        )


if __name__ == "__main__":
    unittest.main()
