# 【模块职责】验证编码与隐形字符清剿器对 18 类污染样本 100% 检出且对既有词库 0 误报。
# 【上游入口与下游输出】通过 unittest 覆盖 l155_encoding_audit、direct.pair/checked 与 catalog.validate_edits。
# 【线程模型与不变量】全部测试使用内存夹具与临时目录，不改写原始游戏资源或静态词库。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增污染类别须同步验证零误报集合与 direct/catalog 门禁。

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from kritika_client_toolkit.localization_polisher import catalog, direct
from kritika_client_toolkit.localization_polisher.l155_encoding_audit import (
    EncodingPollutionError,
    audit_raw_bytes,
    check_text_cleanliness,
    find_encoding_violations,
)


def _pair_with_text(key, value):
    digest = sha256(key.encode("utf-8", errors="surrogatepass")).hexdigest()
    return direct.pair(key, {digest: value})


TEXT_POLLUTION_CASES = [
    ("lone_high_surrogate", "技能\ud800说明", "lone_surrogate"),
    ("lone_low_surrogate", "技能\udfff说明", "lone_surrogate"),
    ("replacement_char", "未知\ufffd道具", "replacement_char"),
    ("inline_bom", "装备\ufeff强化", "inline_bom"),
    ("zwsp", "暴击\u200b伤害", "zero_width_format"),
    ("zwnj", "暴击\u200c伤害", "zero_width_format"),
    ("zwj", "暴击\u200d伤害", "zero_width_format"),
    ("lrm_rlm", "暴击\u200e伤害\u200f", "zero_width_format"),
    ("bidi_rlo", "伤害\u202e逆序", "bidi_override"),
    ("bidi_isolate", "伤害\u2066隔离", "invisible_format"),
    ("word_joiner", "词\u2060连接", "invisible_format"),
    ("c0_nul", "攻击\x00力", "c0_control"),
    ("c0_esc", "攻击\x1b力", "c0_control"),
    ("c0_newline_default", "第一行\n第二行", "c0_control"),
    ("c0_del", "删除\x7f符", "c0_control"),
    ("c1_nel", "控制\x85符", "c1_control"),
    ("pua_char", "私用\ue000图标", "private_use_area"),
    ("mojibake_gbk_utf8", "道具说明锟斤拷异常", "mojibake_signature"),
    ("mojibake_stack_fill", "缓冲区烫烫烫溢出", "mojibake_signature"),
    ("mojibake_cp949_latin1", "攻击力°ø°Ý·Â提升", "mojibake_latin1_run"),
    ("mojibake_utf8_latin1_bom", "ï»¿中文标题", "mojibake_latin1_run"),
    ("mojibake_utf8_latin1_pair", "标题Ã©错误", "mojibake_utf8_latin1"),
]

RAW_BYTES_POLLUTION_CASES = [
    ("utf16_le_bom", b"\xff\xfe" + "测试".encode("utf-16-le"), "utf16_le_bom"),
    ("utf16_be_bom", b"\xfe\xff" + "测试".encode("utf-16-be"), "utf16_be_bom"),
    ("utf32_le_bom", b"\xff\xfe\x00\x00" + "A".encode("utf-32-le"), "utf32_le_bom"),
    ("utf32_be_bom", b"\x00\x00\xfe\xff" + "A".encode("utf-32-be"), "utf32_be_bom"),
    ("double_utf8_bom", b"\xef\xbb\xbf\xef\xbb\xbf" + "中文".encode("utf-8"), "double_bom"),
    ("mixed_double_bom", b"\xef\xbb\xbf\xff\xfe" + b"A\x00", "double_bom"),
    ("inline_utf8_bom", "前缀".encode("utf-8") + b"\xef\xbb\xbf" + "后缀".encode("utf-8"), "inline_bom"),
    ("cp949_pure", "공격력 증가".encode("cp949"), "suspected_cp949_or_gbk"),
    ("gbk_pure", "简体中文道具说明".encode("gbk"), "suspected_cp949_or_gbk"),
    ("utf8_cp949_mixed", "中文前缀 ".encode("utf-8") + "공격력".encode("cp949"), "suspected_cp949_or_gbk"),
    ("utf8_gbk_mixed", "UTF8头 ".encode("utf-8") + "乱码片段".encode("gbk"), "suspected_cp949_or_gbk"),
    ("invalid_utf8_truncated", b"valid\xe4\xb8", "invalid_utf8_bytes"),
    ("bomless_utf16_le", "Attack".encode("utf-16-le"), "null_byte_in_utf8"),
]


class L155EncodingAuditTests(unittest.TestCase):
    def test_text_cleanliness_blocks_all_pollution_categories(self):
        detected = 0
        for name, sample, expected_kind in TEXT_POLLUTION_CASES:
            with self.subTest(case=name):
                with self.assertRaisesRegex(ValueError, expected_kind):
                    check_text_cleanliness(sample)
                detected += 1
        self.assertEqual(detected, len(TEXT_POLLUTION_CASES))

    def test_allow_newline_option(self):
        self.assertEqual(check_text_cleanliness("第一行\n第二行", allow_newline=True), "第一行\n第二行")
        with self.assertRaisesRegex(ValueError, "c0_control"):
            check_text_cleanliness("第一行\r\n第二行", allow_newline=True)

    def test_raw_bytes_audit_blocks_all_corrupted_streams(self):
        detected = 0
        for name, payload, expected_kind in RAW_BYTES_POLLUTION_CASES:
            with self.subTest(case=name):
                result = audit_raw_bytes(payload, expected_encoding="utf-8")
                self.assertFalse(result["ok"])
                kinds = {item["kind"] for item in result["issues"]}
                self.assertIn(expected_kind, kinds)
                detected += 1
        self.assertEqual(detected, len(RAW_BYTES_POLLUTION_CASES))

    def test_raw_bytes_leading_utf8_bom_policy(self):
        clean_utf8 = "普通中文与·间隔号".encode("utf-8")
        bom_utf8 = b"\xef\xbb\xbf" + clean_utf8
        self.assertTrue(audit_raw_bytes(clean_utf8)["ok"])
        self.assertTrue(audit_raw_bytes(clean_utf8)["reversible"])
        allowed = audit_raw_bytes(bom_utf8, allow_leading_utf8_bom=True)
        self.assertTrue(allowed["ok"])
        self.assertEqual(allowed["bom"], "utf-8")
        self.assertEqual(allowed["detected_encoding"], "utf-8-sig")
        disallowed = audit_raw_bytes(bom_utf8, allow_leading_utf8_bom=False)
        self.assertFalse(disallowed["ok"])
        self.assertIn("unexpected_utf8_bom", {item["kind"] for item in disallowed["issues"]})

    def test_direct_pair_blocks_polluted_text_and_key(self):
        for name, sample, _ in TEXT_POLLUTION_CASES:
            with self.subTest(target="value", case=name):
                with self.assertRaises(ValueError):
                    _pair_with_text("테스트", sample)
            with self.subTest(target="key", case=name):
                with self.assertRaises(ValueError):
                    _pair_with_text(sample, "测试")

    def test_direct_checked_blocks_corrupted_xml_bytes(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            xml_name = "Sample_CN.xml"
            bad_bytes = b"\xff\xfe" + "<root/>".encode("utf-16-le")
            (root / xml_name).write_bytes(bad_bytes)
            with patch.dict(direct.FILES, {xml_name: sha256(bad_bytes).hexdigest()}):
                with self.assertRaisesRegex(ValueError, "Encoding audit failed"):
                    direct.checked(root, xml_name)
            good_bytes = b"\xef\xbb\xbf<root value='ok'/>\r\n"
            (root / xml_name).write_bytes(good_bytes)
            with patch.dict(direct.FILES, {xml_name: sha256(good_bytes).hexdigest()}):
                self.assertEqual(direct.checked(root, xml_name), good_bytes)

    def test_catalog_validate_edits_blocks_pollution_and_passes_existing(self):
        self.assertEqual(len(catalog.validate_edits()), 18)
        bad_edit = catalog.Edit("0" * 64, 0, 1, "异常\u200b文本", "translation")
        with self.assertRaisesRegex(ValueError, "zero_width_format"):
            catalog.validate_edits({"Sample.Key": bad_edit})
        bad_key_edit = catalog.Edit("0" * 64, 0, 1, "正常", "translation")
        with self.assertRaisesRegex(ValueError, "bidi_override"):
            catalog.validate_edits({"Bad\u202eKey": bad_key_edit})

    def test_zero_false_positives_on_corpus_and_legitimate_symbols(self):
        corpus = direct.dictionary()
        self.assertEqual(len(corpus), 688)
        for digest, text in corpus.items():
            with self.subTest(digest=digest):
                check_text_cleanliness(text)
        for key, edit in catalog.EDITS.items():
            with self.subTest(edit_key=key):
                check_text_cleanliness(key)
                check_text_cleanliness(edit.replacement)
        legit_samples = [
            "EX·丧乱惊魂·灭专属演出修正减益",
            "·术",
            "·",
            "伤害 ×2、暴击 ±5%、角度 90°",
            "第一行\\n第二行（购买后 7 天内可撤销！）",
            "한국어 원문 10% 2.5초",
        ]
        for sample in legit_samples:
            with self.subTest(sample=sample):
                check_text_cleanliness(sample)

    def test_raw_bytes_audit_links_post_decode_cleanliness_checks(self):
        polluted_utf8_cases = [
            ("utf8_zwsp", "暴击\u200b伤害".encode("utf-8"), "zero_width_format"),
            ("utf8_replacement_char", "未知\ufffd道具".encode("utf-8"), "replacement_char"),
            ("utf8_bidi_rlo", "伤害\u202e逆序".encode("utf-8"), "bidi_override"),
            ("utf8_mojibake", "道具说明锟斤拷异常".encode("utf-8"), "mojibake_signature"),
            ("utf8_bom_with_zwsp", b"\xef\xbb\xbf" + "暴击\u200b伤害".encode("utf-8"), "zero_width_format"),
        ]
        for name, payload, expected_kind in polluted_utf8_cases:
            with self.subTest(case=name):
                result = audit_raw_bytes(payload, expected_encoding="utf-8")
                self.assertFalse(result["ok"])
                kinds = {item["kind"] for item in result["issues"]}
                self.assertIn(expected_kind, kinds)

        clean_xml = b"\xef\xbb\xbf<Root>\r\n\t<Item value='EX\xc2\xb7\xe6\xb5\x8b\xe8\xaf\x95'/>\r\n</Root>\r\n"
        clean_result = audit_raw_bytes(clean_xml, expected_encoding="utf-8")
        self.assertTrue(clean_result["ok"])
        self.assertTrue(clean_result["reversible"])
        self.assertEqual(clean_result["issues"], [])

    def test_check_text_cleanliness_raises_encoding_pollution_error_and_violations_match(self):
        with self.assertRaises(EncodingPollutionError):
            check_text_cleanliness("暴击\u200b伤害")
        self.assertIn("zero_width_format", find_encoding_violations("暴击\u200b伤害"))
