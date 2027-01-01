# 【模块职责】回归验证 direct.pair() 空白与占位拦截、Direct.diff_report() 以及三语词表双向对账引擎。
# 【上游入口与下游输出】通过 unittest 驱动 direct 与 l155_encoding_audit，校验 JSON 机读证据表与零缺陷基线。
# 【线程模型与不变量】纯内存与临时目录测试，不读写原始游戏资产；对已知注入缺陷要求 100% 检出且零误报。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增校验规则时须同时补齐正例与反例，保持 688 静态词表基线断言。

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from kritika_client_toolkit.localization_polisher import direct
from kritika_client_toolkit.localization_polisher.catalog import Edit
from kritika_client_toolkit.localization_polisher.direct import Direct, pair
from kritika_client_toolkit.localization_polisher.l155_encoding_audit import (
    audit_static_words_corpus,
    find_encoding_violations,
    reconcile_dictionaries,
    reconcile_trilingual,
)


def _pair_single(key, value):
    digest = sha256(key.encode("utf-8")).hexdigest()
    return pair(key, {digest: value})


class DirectBlankGuardTests(unittest.TestCase):
    def test_six_blank_and_placeholder_cases_are_blocked(self):
        cases = [
            ("empty_key", "", "合法译文"),
            ("ascii_space_value", "학생", "   "),
            ("fullwidth_space_value", "학생", "\u3000\u3000"),
            ("empty_value", "학생", ""),
            ("ellipsis_degenerate", "학생", "..."),
            ("question_mark_placeholder", "학생", "???"),
        ]
        blocked = 0
        for label, key, value in cases:
            with self.subTest(case=label):
                with self.assertRaises(ValueError):
                    _pair_single(key, value)
                blocked += 1
        self.assertEqual(blocked, 6)

    def test_additional_degenerate_variants_and_valid_cases(self):
        with self.assertRaisesRegex(ValueError, "Blank or empty"):
            _pair_single("   ", "合法译文")
        with self.assertRaisesRegex(ValueError, "Untranslated placeholder"):
            _pair_single("퀘스트 설명", "任务???说明")
        with self.assertRaisesRegex(ValueError, "Punctuation-only"):
            _pair_single("퀘스트 설명", "……")

        self.assertEqual(_pair_single("학생", "学生"), "学生")
        self.assertEqual(_pair_single("...", "..."), "...")


class DirectDiffReportTests(unittest.TestCase):
    def test_diff_report_reports_missing_and_orphan_hashes_read_only(self):
        instance = Direct()
        key_present = "기존 키"
        key_missing = "없는 키"
        digest_present = sha256(key_present.encode("utf-8")).hexdigest()
        digest_orphan = sha256("고아 키".encode("utf-8")).hexdigest()
        digest_missing = sha256(key_missing.encode("utf-8")).hexdigest()

        instance.values = {digest_present: "已有译文", digest_orphan: "孤儿译文"}
        instance.translations = {key_present: "已有译文", key_missing: "缺失译文"}
        instance.counts["B.xml"] = 2
        instance.counts["A.xml"] = 1

        before_values = dict(instance.values)
        before_translations = dict(instance.translations)
        report = instance.diff_report()

        self.assertEqual(instance.values, before_values)
        self.assertEqual(instance.translations, before_translations)
        self.assertEqual(report["dictionary_total"], 2)
        self.assertEqual(report["translated_unique"], 2)
        self.assertEqual(report["xml_fields_total"], 3)
        self.assertEqual(report["xml_files_count"], 2)
        self.assertEqual(report["missing_count"], 1)
        self.assertEqual(report["orphan_count"], 1)
        self.assertEqual(report["missing_hashes"], [digest_missing])
        self.assertEqual(report["orphan_hashes"], [digest_orphan])
        self.assertEqual(list(report["by_source"].keys()), ["A.xml", "B.xml"])
        json.dumps(report, ensure_ascii=False)

    def test_load_coverage_error_includes_missing_and_orphan_counts(self):
        xml_bytes = b'<Root><Item type="locale" value="\xed\x95\x99\xec\x83\x9d" /></Root>'
        xml_sha = sha256(xml_bytes).hexdigest()
        key_digest = sha256("학생".encode("utf-8")).hexdigest()
        orphan_digest = sha256("미사용".encode("utf-8")).hexdigest()

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "Sample.xml").write_bytes(xml_bytes)
            with patch.object(direct, "FILES", {"Sample.xml": xml_sha}):
                instance = Direct()
                instance.values = {key_digest: "学生", orphan_digest: "未使用"}
                with self.assertRaisesRegex(ValueError, r"missing=0, orphan=1"):
                    instance.load(root)


class ReconciliationAuditTests(unittest.TestCase):
    def test_reconcile_dictionaries_clean_has_zero_false_positives(self):
        source = {
            "k1": "공격력 %rate%% 증가 (최소 %min% 골드)",
            "k2": "체력 {0} 회복",
            "k3": "<font color='#fff'>알림</font>",
        }
        target = {
            "k1": "最低 %min% 金币，攻击力提升 %rate%%",
            "k2": "恢复 {0} 点生命值",
            "k3": "<font color='#fff'>提示</font>",
        }
        report = reconcile_dictionaries(source, target)
        self.assertEqual(report["issue_count"], 0)
        self.assertEqual(report["summary"]["issue_count"], 0)
        self.assertEqual(report["missing_in_target"], [])
        self.assertEqual(report["orphan_in_target"], [])
        self.assertEqual(report["empty_or_whitespace"], [])
        self.assertEqual(report["hangul_residual"], [])
        self.assertEqual(report["placeholder_mismatch"], [])
        self.assertEqual(report["encoding_issues"], [])
        json.dumps(report, ensure_ascii=False)

    def test_reconcile_dictionaries_detects_all_injected_faults(self):
        source = {
            "a_missing": "원문 누락",
            "b_blank": "공백 테스트",
            "c_fullwidth": "전각 공백",
            "d_hangul": "한글 잔류",
            "e_placeholder": "아이템 %itemName% 사용 (%d회)",
            "f_encoding": "인코딩 오염",
            "g_question": "미번역 물음표",
            "h_clean": "정상 항목",
        }
        target = {
            "b_blank": "   ",
            "c_fullwidth": "\u3000\u3000",
            "d_hangul": "残留 한글 文本",
            "e_placeholder": "使用道具 %otherName% (%s次)",
            "f_encoding": "编码异常\ufffd文本",
            "g_question": "???",
            "h_clean": "正常条目",
            "z_orphan": "孤儿键译文",
        }
        report = reconcile_dictionaries(source, target)
        self.assertEqual(report["missing_in_target"], ["a_missing"])
        self.assertEqual(report["orphan_in_target"], ["z_orphan"])
        self.assertEqual(report["empty_or_whitespace"], ["b_blank", "c_fullwidth"])
        self.assertEqual(report["hangul_residual"], ["d_hangul"])
        self.assertEqual([item["key"] for item in report["placeholder_mismatch"]], ["e_placeholder"])
        self.assertEqual([item["key"] for item in report["encoding_issues"]], ["f_encoding"])
        self.assertEqual(report["untranslated_placeholders"], ["g_question"])
        self.assertEqual(report["issue_count"], 8)
        json.dumps(report, ensure_ascii=False)

    def test_reconcile_trilingual_clean_has_zero_false_positives(self):
        clean_ko = {"k1": "아이템 %itemName%", "k2": "체력 {0}"}
        clean_en = {"k1": "Item %itemName%", "k2": "HP {0}"}
        clean_zh = {"k1": "道具 %itemName%", "k2": "生命值 {0}"}
        clean_report = reconcile_trilingual(clean_ko, clean_en, clean_zh)
        self.assertEqual(clean_report["issue_count"], 0)
        json.dumps(clean_report, ensure_ascii=False)

    def test_reconcile_trilingual_detects_injected_drift(self):
        ko_map = {
            "k_missing_zh": "한국어 원문",
            "k_drift_ko_only": "한글 전용 키",
            "k_blank": "공백",
            "k_hangul": "잔류 테스트",
            "k_ph": "보상 %rate%%",
            "k_enc": "인코딩",
            "k_clean": "정상",
        }
        en_map = {
            "k_missing_zh": "English source",
            "k_drift_en_only": "English only key",
            "k_blank": "   ",
            "k_hangul": "Residual test",
            "k_ph": "Reward %rate%%",
            "k_enc": "Encoding\ufefftest",
            "k_clean": "Normal",
        }
        zh_map = {
            "k_drift_ko_only": "仅韩文键",
            "k_drift_en_only": "仅英文键",
            "k_blank": "\u3000",
            "k_hangul": "未译 잔류",
            "k_ph": "奖励 %wrong%%",
            "k_enc": "坏字\u25a1符号",
            "k_clean": "正常",
            "k_orphan_zh": "仅中文孤儿键",
        }
        report = reconcile_trilingual(ko_map, en_map, zh_map)
        self.assertEqual(report["missing_keys"]["zh_missing_from_reference"], ["k_missing_zh"])
        self.assertEqual(report["missing_keys"]["en_missing_from_ko"], ["k_drift_ko_only"])
        self.assertEqual(report["missing_keys"]["ko_missing_from_en"], ["k_drift_en_only"])
        self.assertEqual(report["orphan_keys"], ["k_orphan_zh"])
        self.assertEqual(report["blank_values"]["en"], ["k_blank"])
        self.assertEqual(report["blank_values"]["zh"], ["k_blank"])
        self.assertEqual(report["hangul_residuals"], ["k_hangul"])
        self.assertEqual([item["key"] for item in report["placeholder_mismatches"]], ["k_ph"])
        self.assertEqual(
            [(item["key"], item["locale"]) for item in report["encoding_violations"]],
            [("k_enc", "en"), ("k_enc", "zh")],
        )
        self.assertEqual(report["issue_count"], 10)
        serialized = json.dumps(report, ensure_ascii=False, sort_keys=True)
        self.assertEqual(
            serialized,
            json.dumps(reconcile_trilingual(ko_map, en_map, zh_map), ensure_ascii=False, sort_keys=True),
        )

    def test_reconciliation_catches_all_nine_destructive_placeholder_mutations(self):
        mutations = [
            ("printf_type_change", "데미지 %d", "Damage %d", "伤害 %s"),
            ("named_renamed", "아이템 %itemName%", "Item %itemName%", "道具 %otherName%"),
            ("printf_missing_arg", "%s 피해 %d", "%s deals %d", "%s 伤害"),
            ("printf_seq_swap", "%s 의 피해 %d", "%s deals %d", "%d 的伤害 %s"),
            ("escaped_percent_drop", "100%% 완료", "100%% done", "100% 完成"),
            ("named_percent_suffix_drop", "수수료 %rate%%", "Fee %rate%%", "手续费 %rate%"),
            ("csharp_fmt_tamper", "골드 {0:N0}", "Gold {0:N0}", "金币 {0:F0}"),
            ("csharp_align_tamper", "값 {0,5}", "Val {0,5}", "数值 {0,-5}"),
            ("malformed_printf_q", "피해 %d", "Damage %d", "伤害 %q"),
        ]
        ko_map = {k: ko for k, ko, _, _ in mutations}
        en_map = {k: en for k, _, en, _ in mutations}
        zh_map = {k: zh for k, _, _, zh in mutations}

        bi_report = reconcile_dictionaries(ko_map, zh_map)
        bi_keys = [item["key"] for item in bi_report["placeholder_mismatch"]]
        self.assertEqual(len(bi_keys), 9)
        self.assertEqual(set(bi_keys), {k for k, _, _, _ in mutations})

        tri_report = reconcile_trilingual(ko_map, en_map, zh_map)
        tri_keys = [item["key"] for item in tri_report["placeholder_mismatches"]]
        self.assertEqual(len(tri_keys), 9)
        self.assertEqual(set(tri_keys), {k for k, _, _, _ in mutations})

    def test_find_encoding_violations_catches_all_eleven_invisible_and_mojibake_classes(self):
        samples = [
            ("zwsp", "暴击\u200b伤害", "zero_width_format"),
            ("zwnj", "暴击\u200c伤害", "zero_width_format"),
            ("zwj", "暴击\u200d伤害", "zero_width_format"),
            ("lrm_rlm", "暴击\u200e伤害\u200f", "zero_width_format"),
            ("bidi_rlo", "伤害\u202e逆序", "bidi_override"),
            ("bidi_isolate", "伤害\u2066隔离", "invisible_format"),
            ("word_joiner", "词\u2060连接", "invisible_format"),
            ("pua_char", "私用\ue000图标", "private_use_area"),
            ("mojibake_gbk_utf8", "道具说明锟斤拷异常", "mojibake_signature"),
            ("mojibake_latin1_run", "攻击力°ø°Ý·Â提升", "mojibake_latin1_run"),
            ("mojibake_utf8_latin1_pair", "标题Ã©错误", "mojibake_utf8_latin1"),
        ]
        detected = 0
        for name, text, expected_reason in samples:
            with self.subTest(case=name):
                reasons = find_encoding_violations(text)
                self.assertIn(expected_reason, reasons)
                detected += 1
        self.assertEqual(detected, 11)

        src = {name: "정상" for name, _, _ in samples}
        tgt = {name: text for name, text, _ in samples}
        bi_report = reconcile_dictionaries(src, tgt)
        self.assertEqual(len(bi_report["encoding_issues"]), 11)
        tri_report = reconcile_trilingual(src, src, tgt)
        self.assertEqual(len(tri_report["encoding_violations"]), 11)


class StaticCorpusAuditTests(unittest.TestCase):
    def test_real_688_static_corpus_has_zero_issues(self):
        report = audit_static_words_corpus()
        self.assertEqual(report["total_entries"], 688)
        self.assertEqual(report["unique_keys"], 688)
        self.assertEqual(report["catalog_edits_count"], 18)
        self.assertTrue(report["catalog_source_sha256_valid"])
        self.assertEqual(report["issue_count"], 0)
        self.assertEqual(
            set(report["by_module"].keys()),
            {
                "words_world",
                "words_fixture_equipment",
                "words_fixture_teams",
                "words_fixture_events",
                "words_descriptions",
            },
        )
        json.dumps(report, ensure_ascii=False)

    def test_static_corpus_audit_catches_injected_defects(self):
        valid_hash = "a" * 64
        dup_hash = "b" * 64
        bad_modules = (
            (
                "mod_one",
                {
                    "not-a-sha256": "合法",
                    dup_hash: "重复一",
                    "c" * 64: "\u3000",
                    "d" * 64: "残留 한글",
                    "e" * 64: "坏字\ufffd",
                    "f" * 64: "???",
                    "1" * 64: "...",
                },
            ),
            ("mod_two", {dup_hash: "重复二", valid_hash: "正常"}),
        )
        bad_edits = {
            "bad.edit": Edit("short-sha", 5, 2, "한글", "unknown"),
        }
        report = audit_static_words_corpus(modules=bad_modules, edits=bad_edits, source_sha256="bad")
        self.assertEqual(len(report["invalid_sha256_keys"]), 1)
        self.assertEqual(len(report["duplicate_keys"]), 1)
        self.assertEqual(len(report["blank_values"]), 1)
        self.assertEqual(len(report["hangul_residuals"]), 1)
        self.assertEqual(len(report["encoding_violations"]), 1)
        self.assertEqual(len(report["untranslated_placeholders"]), 1)
        self.assertEqual(len(report["punctuation_only_values"]), 1)
        self.assertEqual(len(report["catalog_issues"]), 1)
        self.assertFalse(report["catalog_source_sha256_valid"])
        self.assertEqual(report["issue_count"], 9)


if __name__ == "__main__":
    unittest.main()
