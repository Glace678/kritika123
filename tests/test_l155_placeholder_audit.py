# 【模块职责】验证 L155 占位符签名解析器、direct.pair、catalog.validate_edits 与三语审计的拦截率与零误报。
# 【上游入口与下游输出】通过 unittest 调用 l155_encoding_audit、direct 与 catalog，覆盖 35+ 类破坏性注入及 688+18 静态词库。
# 【线程模型与不变量】纯内存测试，不改写原始游戏文件或写锁外模块。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增占位符规则时需同时补充破坏性逆向用例与合法对照用例。

from hashlib import sha256
import json
import unittest

from kritika_client_toolkit.localization_polisher import catalog, direct
from kritika_client_toolkit.localization_polisher.l155_encoding_audit import (
    assert_placeholder_parity,
    audit_catalog_edit,
    audit_fontconfig_line,
    audit_static_corpus,
    audit_trilingual_placeholders,
    collect_placeholder_parity_issues,
    extract_placeholder_signature,
)


def _pair_check(source: str, target: str) -> str:
    return direct.pair(source, {sha256(source.encode("utf-8")).hexdigest(): target})


DESTRUCTIVE_CASES = [
    ("printf_d_to_s", "데미지 %d", "伤害 %s"),
    ("printf_s_to_d", "대상 %s", "目标 %d"),
    ("printf_u_to_s", "수량 %u", "数量 %s"),
    ("printf_u_to_d", "수량 %u", "数量 %d"),
    ("printf_f_to_s", "배율 %f", "倍率 %s"),
    ("printf_prec_f_to_s", "배율 %.1f", "倍率 %s"),
    ("printf_lld_to_d", "점수 %lld", "分数 %d"),
    ("printf_x_to_s", "코드 %x", "代码 %s"),
    ("printf_X_to_d", "코드 %X", "代码 %d"),
    ("printf_c_to_s", "등급 %c", "等级 %s"),
    ("printf_p_to_s", "주소 %p", "地址 %s"),
    ("printf_ls_to_s", "이름 %ls", "名称 %s"),
    ("printf_dynamic_width_drop", "값 %*d", "数值 %d"),
    ("printf_dynamic_prec_drop", "값 %.*f", "数值 %f"),
    ("printf_seq_swap", "%s 의 피해 %d", "%d 的伤害 %s"),
    ("printf_pos_type_swap", "%1$s 의 피해 %2$d", "%1$d 的伤害 %2$s"),
    ("printf_pos_gap", "%1$s 의 피해 %2$d", "%1$s 的伤害 %3$d"),
    ("printf_mixed_pos_seq", "%1$s 의 피해 %2$d", "%1$s 的伤害 %d"),
    ("printf_pos_conflict", "%1$s %1$s", "%1$s %1$d"),
    ("printf_extra_arg", "피해 %d", "伤害 %d %s"),
    ("printf_missing_arg", "%s 피해 %d", "%s 伤害"),
    ("printf_injected_on_plain", "공격력 증가", "攻击力增加 %s"),
    ("escaped_percent_dropped_num", "100%% 완료", "100% 完成"),
    ("escaped_percent_dropped_after_d", "%d%% 증가", "增加 %d%"),
    ("csharp_index_oob", "대상 {0}", "目标 {1}"),
    ("csharp_missing_index", "{0} 피해 {1}", "{0} 伤害"),
    ("csharp_extra_index", "대상 {0}", "目标 {0} {1}"),
    ("csharp_fmt_tamper", "골드 {0:N0}", "金币 {0:F0}"),
    ("csharp_fmt_dropped", "골드 {0:N0}", "金币 {0}"),
    ("csharp_align_tamper", "값 {0,5}", "数值 {0,-5}"),
    ("csharp_unclosed_brace", "대상 {0}", "目标 {0"),
    ("csharp_stray_close_brace", "대상 {0}", "目标 {0}}"),
    ("named_renamed", "아이템 %itemName% 교환", "兑换道具 %item%"),
    ("named_percent_suffix_dropped", "수수료 %rate%% (최소 %min%)", "手续费 %rate%（最低 %min%）"),
    ("named_duplicate", "최소 %min%", "最低 %min% %min%"),
    ("malformed_printf_q", "피해 %d", "伤害 %q"),
    ("malformed_printf_prec_q", "피해 %.1f", "伤害 %.1q"),
    ("malformed_trailing_percent", "피해 %d", "伤害 %"),
    ("msvc_I64d_to_d", "경험치 %I64d", "经验值 %d"),
    ("msvc_I64d_to_lld", "경험치 %I64d", "经验值 %lld"),
    ("msvc_I64u_to_s", "골드 %I64u", "金币 %s"),
    ("msvc_I32d_to_I64d", "수치 %I32d", "数值 %I64d"),
    ("msvc_Id_to_d", "오프셋 %Id", "偏移 %d"),
    ("msvc_S_to_s", "이름 %S", "名称 %s"),
    ("msvc_C_to_c", "등급 %C", "等级 %c"),
    ("forbidden_percent_n_both", "로그 %n", "日志 %n"),
    ("forbidden_percent_n_target_only", "로그 출력", "日志 %n"),
    ("forbidden_percent_n_source_only", "로그 %n", "日志输出"),
    ("forbidden_percent_hn_both", "로그 %hn", "日志 %hn"),
    ("forbidden_percent_ln_both", "로그 %ln", "日志 %ln"),
    ("forbidden_percent_lln_both", "로그 %lln", "日志 %lln"),
    ("forbidden_percent_I64n_both", "로그 %I64n", "日志 %I64n"),
    ("forbidden_percent_pos_n_both", "로그 %1$n", "日志 %1$n"),
]


class PlaceholderSignatureParserTests(unittest.TestCase):
    def test_destructive_cases_100_percent_blocked(self):
        self.assertGreaterEqual(len(DESTRUCTIVE_CASES), 25)
        for case_name, source, target in DESTRUCTIVE_CASES:
            with self.subTest(case=case_name):
                with self.assertRaises(ValueError):
                    assert_placeholder_parity(source, target)
                with self.assertRaises(ValueError):
                    _pair_check(source, target)
                fc_report = audit_fontconfig_line(source, target, key=case_name)
                self.assertEqual(fc_report["status"], "CRITICAL")
                self.assertTrue(fc_report["issues"])

    def test_legitimate_controls_zero_false_positives(self):
        valid_pairs = [
            ("8초 10%", "增加 10%，持续 8 秒"),
            ("1.5% 2.5초", "持续 2.5 秒，提升 1.5%"),
            ("80프로보상", "80% 奖励"),
            ("7-9% 5초", "7～9% 持续 5 秒"),
            ("10% damage boost", "伤害提升 10%"),
            ("50% chance and 20% speed", "50% 概率与 20% 速度"),
            ("10 % 보상", "10 % 奖励"),
            ("수수료 %rate%% (최소 %min% 골드)", "手续费 %rate%%（最低 %min% 金币）"),
            ("100%% 완료", "100%% 完成"),
            ("%d%% 증가", "增加 %d%%"),
            ("%1$s 의 피해 %2$d", "对 %2$d 点伤害的 %1$s"),
            ("{0} 에게 {1:N0} 피해", "造成 {1:N0} 点伤害给 {0}"),
            ("{{literal}} {0}", "{{字面量}} {0}"),
            ("배율 %.1f 및 %lld", "倍率 %.1f 与 %lld"),
            ("경험치 %I64d 획득", "获得 %I64d 点经验"),
            ("골드 %I64u 보유", "持有 %I64u 金币"),
            ("수치 %I32d 적용", "应用数值 %I32d"),
            ("오프셋 %Id 크기 %Iu", "偏移 %Id 大小 %Iu"),
            ("이름 %S 및 등급 %C", "名称 %S 与等级 %C"),
            ("%1$I64d 피해 대상 %2$S", "对 %2$S 造成 %1$I64d 点伤害"),
        ]
        for source, target in valid_pairs:
            with self.subTest(source=source, target=target):
                assert_placeholder_parity(source, target)
                self.assertEqual(_pair_check(source, target), target)
                fc_report = audit_fontconfig_line(source, target)
                self.assertEqual(fc_report["status"], "OK")

    def test_disallow_positional_reorder_when_strict(self):
        assert_placeholder_parity("%1$s %2$d", "%2$d %1$s", allow_positional_reorder=True)
        with self.assertRaises(ValueError):
            assert_placeholder_parity("%1$s %2$d", "%2$d %1$s", allow_positional_reorder=False)
        assert_placeholder_parity("{0} {1:N0}", "{1:N0} {0}", allow_positional_reorder=True)
        with self.assertRaises(ValueError):
            assert_placeholder_parity("{0} {1:N0}", "{1:N0} {0}", allow_positional_reorder=False)

    def test_trilingual_audit_and_json_output(self):
        ok_report = audit_trilingual_placeholders(
            "%1$s 이(가) %2$d 피해를 입혔습니다.",
            "%1$s dealt %2$d damage.",
            "造成 %2$d 点伤害的是 %1$s。",
            entry_id="Combat.Damage",
        )
        self.assertEqual(ok_report["status"], "OK")
        self.assertEqual(ok_report["issues"], [])
        self.assertIsInstance(json.dumps(ok_report, ensure_ascii=False), str)

        bad_report = audit_trilingual_placeholders(
            "%1$s 이(가) %2$d 피해를 입혔습니다.",
            "%1$s dealt %2$d damage.",
            "造成 %2$s 点伤害的是 %1$d。",
            entry_id="Combat.Damage.Broken",
        )
        self.assertEqual(bad_report["status"], "CRITICAL")
        self.assertTrue(bad_report["ko_vs_zh"])
        self.assertTrue(bad_report["en_vs_zh"])
        self.assertEqual(bad_report["ko_vs_en"], [])
        parsed = json.loads(json.dumps(bad_report, ensure_ascii=False))
        self.assertEqual(parsed["entry_id"], "Combat.Damage.Broken")

    def test_fontconfig_escape_and_markup_audit(self):
        ok_escape = audit_fontconfig_line(r"<b>甲\\n%itemName%</b>", r"<b>乙\n%itemName%</b>", kind="escape")
        self.assertEqual(ok_escape["status"], "OK")
        bad_markup = audit_fontconfig_line(r"<b>%itemName%</b>", r"%itemName%")
        self.assertEqual(bad_markup["status"], "CRITICAL")
        bad_hangul = audit_fontconfig_line("원문 %d", "한글 %d")
        self.assertEqual(bad_hangul["status"], "CRITICAL")

    def test_catalog_validate_edits_and_static_corpus_zero_false_positives(self):
        validated = catalog.validate_edits()
        self.assertEqual(len(validated), 18)
        reports = [audit_catalog_edit(key, edit) for key, edit in validated.items()]
        self.assertTrue(all(report["status"] == "OK" for report in reports))

        corpus_report = audit_static_corpus()
        self.assertEqual(corpus_report["status"], "OK")
        self.assertEqual(corpus_report["catalog_checked"], 18)
        self.assertEqual(corpus_report["catalog_failures"], [])
        self.assertEqual(corpus_report["direct_checked"], 688)
        self.assertEqual(corpus_report["direct_failures"], [])

    def test_msvc_swprintf_specifiers_signatures_and_strict_distinction(self):
        expected = [
            ("%I64d", ("int", "I64", False, False)),
            ("%I64u", ("uint", "I64", False, False)),
            ("%I32d", ("int", "I32", False, False)),
            ("%Id", ("int", "I", False, False)),
            ("%S", ("wstr", "", False, False)),
            ("%C", ("wchar", "", False, False)),
        ]
        for token, canonical in expected:
            with self.subTest(token=token):
                sig = extract_placeholder_signature(f"值 {token}")
                self.assertEqual(sig.errors, [])
                self.assertEqual(len(sig.printf_specs), 1)
                self.assertEqual(sig.printf_specs[0].canonical_type(), canonical)

    def test_percent_n_variants_unconditionally_hard_blocked(self):
        variants = ["%n", "%hn", "%hhn", "%ln", "%lln", "%I64n", "%I32n", "%In", "%1$n", "%1$lln"]
        for token in variants:
            with self.subTest(token=token):
                sig = extract_placeholder_signature(f"日志 {token}")
                self.assertEqual(sig.printf_specs, [])
                self.assertTrue(
                    any("Forbidden printf '%n' memory-write specifier" in err for err in sig.errors),
                    sig.errors,
                )
                issues, _, _ = collect_placeholder_parity_issues(f"日志 {token}", f"日志 {token}")
                self.assertTrue(
                    any("Forbidden printf '%n' memory-write specifier" in msg for msg in issues),
                    issues,
                )
                bad_edit = catalog.Edit("a" * 64, 0, 5, f"日志 {token}", "translation")
                report = audit_catalog_edit("Sample.PercentN", bad_edit)
                self.assertEqual(report["status"], "CRITICAL")
                self.assertTrue(
                    any("Forbidden printf '%n' memory-write specifier" in msg for msg in report["issues"]),
                    report["issues"],
                )
                with self.assertRaises(ValueError):
                    catalog.validate_edits({"Sample.PercentN": bad_edit})

    def test_catalog_validate_edits_rejects_broken_placeholder(self):
        bad_edit = catalog.Edit("a" * 64, 0, 5, "错误占位符 %q 或 {0", "translation")
        report = audit_catalog_edit("Sample.Broken", bad_edit)
        self.assertEqual(report["status"], "CRITICAL")
        with self.assertRaises(ValueError):
            catalog.validate_edits({"Sample.Broken": bad_edit})

    def test_named_percent_suffix_signature_extraction(self):
        sig = extract_placeholder_signature("手续费 %rate%%（最低 %min% 金币）")
        self.assertEqual(sig.errors, [])
        self.assertEqual(sig.named, ["%rate%", "%min%"])
        self.assertEqual(sig.named_percent_suffixes, ["%rate%%"])
        self.assertEqual(sig.printf_specs, [])
        self.assertEqual(sig.csharp_specs, [])


if __name__ == "__main__":
    unittest.main()
