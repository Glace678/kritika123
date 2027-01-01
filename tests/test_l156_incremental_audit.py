"""【模块职责】端到端验证 L156 解耦资产加载与统一闭环门禁对增量词库与合成 SWF 的检出能力。
【上游入口与下游输出】unittest 构造任意新哈希候选词库与 FWS/CWS/ZWS 合成夹具，核对 12 类缺陷、合规通过及错误边界。
【线程模型与不变量】纯内存与临时目录只读测试，不触碰任何游戏资产或修改既有模块；每个破坏性用例须 100% 检出。
【安全修改指南（供人类与轻量 AI 阅读）】新增门禁规则时同步补充对应破坏性用例与合规对照用例。
"""
from hashlib import sha256
import io
import json
import lzma
from pathlib import Path
from struct import pack
import tempfile
import unittest
from unittest.mock import patch
import zlib

from kritika_client_toolkit.localization_polisher.l156_ui_overflow_glyph_audit_pr68 import (
    TextBoxSpec,
    load_dictionary,
    load_swf,
    main,
    run_l156_audit,
)

STYLE = "00010000" + "000100" + "1"
CLOSE = "000000"
LINE = "1100001"


def _bits_to_bytes(bits: str) -> bytes:
    size = (len(bits) + 7) // 8
    return int(bits.ljust(8 * size, "0"), 2).to_bytes(size, "big")


def _small(x: int, y: int) -> str:
    return f"{x % 4:02b}{y % 4:02b}"


def _ink_shape() -> bytes:
    tri = LINE + _small(1, 0) + LINE + _small(0, 1) + LINE + _small(-1, -1)
    return _bits_to_bytes(STYLE + tri + CLOSE)


def _zero_notdef_shape() -> bytes:
    retraced = LINE + _small(1, 0) + LINE + _small(-1, 0)
    return _bits_to_bytes(STYLE + retraced + CLOSE)


def _tag(kind: int, content: bytes) -> bytes:
    return pack("<HI", 64 * kind + 63, len(content)) + content


def _rect_bytes(xmin: int, xmax: int, ymin: int, ymax: int) -> bytes:
    values = (xmin, xmax, ymin, ymax)
    nbits = max(v.bit_length() + 1 for v in values)
    nbits = max(nbits, 2)
    mask = (1 << nbits) - 1
    bits = f"{nbits:05b}" + "".join(f"{v & mask:0{nbits}b}" for v in values)
    return _bits_to_bytes(bits)


def _build_swf(tags: bytes, fmt: str = "FWS") -> bytes:
    payload = _rect_bytes(0, 2000, 0, 2000) + pack("<HH", 24 << 8, 1) + tags + b"\0\0"
    total_len = len(payload) + 8
    if fmt == "FWS":
        return b"FWS" + pack("<BI", 10, total_len) + payload
    if fmt == "CWS":
        return b"CWS" + pack("<BI", 10, total_len) + zlib.compress(payload)
    if fmt == "ZWS":
        alone = lzma.compress(payload, format=lzma.FORMAT_ALONE)
        props, compressed = alone[:5], alone[13:]
        return b"ZWS" + pack("<BII", 13, total_len, len(compressed)) + props + compressed
    raise ValueError(f"Unsupported test format: {fmt}")


def _build_font3_tag(
    font_id: int, name: str, glyph_specs: list[tuple[int, bytes, int]]
) -> bytes:
    flags = 0x80 | 0x04  # HasLayout | WideCodes
    name_bytes = name.encode("utf-8")
    count = len(glyph_specs)
    offset_table_bytes = 2 * (count + 1)
    offsets = [offset_table_bytes]
    shapes = bytearray()
    for _, shape, _ in glyph_specs:
        shapes.extend(shape)
        offsets.append(offset_table_bytes + len(shapes))
    header = pack("<HBBB", font_id, flags, 0, len(name_bytes)) + name_bytes + pack("<H", count)
    offset_blob = b"".join(pack("<H", off) for off in offsets)
    code_blob = b"".join(pack("<H", code) for code, _, _ in glyph_specs)
    advances = b"".join(pack("<h", adv) for _, _, adv in glyph_specs)
    bounds = b"\x00" * count
    layout = pack("<hhh", 16000, 4000, 2000) + advances + bounds + pack("<H", 0)
    return _tag(75, header + offset_blob + shapes + code_blob + layout)


def _build_edit_text_tag(
    box_id: int, width_px: int, height_px: int, font_id: int, font_px: int,
    var_name: str, initial: str = "", multiline: bool = False, word_wrap: bool = False,
    html: bool = False, max_length: int = 0,
) -> bytes:
    f1 = 0x01
    if initial:
        f1 |= 0x80
    if word_wrap:
        f1 |= 0x40
    if multiline:
        f1 |= 0x20
    if max_length:
        f1 |= 0x02
    f2 = 0x02 if html else 0
    body = bytearray(pack("<H", box_id))
    body.extend(_rect_bytes(0, width_px * 20, 0, height_px * 20))
    body.extend(pack("<BBHH", f1, f2, font_id, font_px * 20))
    if max_length:
        body.extend(pack("<H", max_length))
    body.extend(var_name.encode("utf-8") + b"\0")
    if initial:
        body.extend(initial.encode("utf-8") + b"\0")
    return _tag(37, bytes(body))


def _build_dict_bytes(entries: dict[str, str]) -> bytes:
    lines = [
        b'\xef\xbb\xbf[FontConfig "zh-Hans"]\r\n',
        b'fontlib "fonts_incremental.swf"\r\n',
        b'map "$NormalFont" = "Noto Sans SC" Normal 0.9\r\n',
    ]
    for key, val in entries.items():
        lines.append(f'tr "{key}" = "{val}"\r\n'.encode("utf-8"))
    lines.append(b"\r\n")
    return b"".join(lines)


def _compliant_glyphs(text: str, notdef_chars: set[str] | None = None) -> bytes:
    notdef = notdef_chars or set()
    specs = []
    for code in sorted({ord(c) for c in text if not c.isspace()}):
        shape = _zero_notdef_shape() if chr(code) in notdef else _ink_shape()
        advance = 20480 if code > 0x7F else 10240
        specs.append((code, shape, advance))
    return _build_swf(_build_font3_tag(1, "IncrementalFont", specs))


class L156IncrementalAuditTests(unittest.TestCase):
    def _base_entries(self) -> dict[str, str]:
        return {
            "UiAs.Btn.Start": "开始战斗",
            "UiAs.Tip.Bonus": '<font color="#FFAA00">经验加成：100%！</font>',
            "UiAs.Desc.Skill": r"释放剑气\n造成伤害",
        }

    def _base_ui_swf(self, fmt: str = "FWS") -> bytes:
        tags = (
            _build_edit_text_tag(10, 120, 24, 1, 12, "UiAs.Btn.Start", max_length=12)
            + _build_edit_text_tag(11, 200, 40, 1, 12, "UiAs.Desc.Skill", multiline=True, word_wrap=True)
        )
        return _build_swf(tags, fmt=fmt)

    def test_compliant_incremental_assets_pass_across_fws_cws_zws(self):
        entries = self._base_entries()
        dict_bytes = _build_dict_bytes(entries)
        font_swf = _compliant_glyphs("".join(entries.values()))
        for fmt in ("FWS", "CWS", "ZWS"):
            with self.subTest(fmt=fmt):
                ui_swf = self._base_ui_swf(fmt=fmt)
                report = run_l156_audit(dict_bytes, ui_swf, [font_swf])
                self.assertTrue(report["passed"], report)
                self.assertEqual(report["summary"]["totalDefects"], 0)
                self.assertEqual(report["assets"]["dictionary"]["sha256"], sha256(dict_bytes).hexdigest())
                self.assertEqual(report["assets"]["uiSwf"]["format"], fmt)
                self.assertFalse(report["assets"]["dictionary"]["expectedSha256Verified"])

    def _destructive_cases(self) -> list[tuple[str, dict[str, str], bytes, bytes]]:
        base = self._base_entries()
        all_chars = "".join(base.values()) + "超长文本溢出测试一二三四五六七八九十缺字测试한국어％１２３，。（）"
        font_ok = _compliant_glyphs(all_chars)
        ui_ok = self._base_ui_swf()
        wide_max_ui = _build_swf(_build_edit_text_tag(10, 500, 24, 1, 12, "UiAs.Btn.Start", max_length=8))
        return [
            ("horizontal_pixel_overflow", {**base, "UiAs.Btn.Start": "超长文本溢出测试一二三四五六七八九十"}, ui_ok, font_ok),
            ("vertical_pixel_overflow", {**base, "UiAs.Desc.Skill": r"第一行\n第二行\n第三行\n第四行"}, ui_ok, font_ok),
            ("max_length_overflow", {**base, "UiAs.Btn.Start": "一二三四五六七八九十一二三"}, wide_max_ui, font_ok),
            ("unclosed_tag", {**base, "UiAs.Tip.Bonus": '<font color="#FFAA00">未闭合标签'}, ui_ok, font_ok),
            ("mismatched_closing_tag", {**base, "UiAs.Tip.Bonus": '<font color="#FFAA00">错配标签</b></font>'}, ui_ok, font_ok),
            ("invalid_color_code", {**base, "UiAs.Tip.Bonus": '<font color="#GGGGGG">坏色码</font>'}, ui_ok, font_ok),
            ("literal_tofu_character", {**base, "UiAs.Btn.Start": "战斗\u25a1"}, ui_ok, font_ok),
            ("missing_glyph_codepoint", {**base, "UiAs.Btn.Start": "饕餮"}, ui_ok, font_ok),
            ("notdef_empty_glyph_outline", {**base, "UiAs.Btn.Start": "缺字"}, ui_ok, _compliant_glyphs(all_chars, notdef_chars={"缺"})),
            ("residual_source_script", {**base, "UiAs.Btn.Start": "开始한국어"}, ui_ok, font_ok),
            ("fullwidth_ascii_or_placeholder_misuse", {**base, "UiAs.Btn.Start": "增益％１２３"}, ui_ok, font_ok),
            ("halfwidth_cjk_punctuation_mismatch", {**base, "UiAs.Btn.Start": "战斗,测试（错配)"}, ui_ok, font_ok),
        ]

    def test_all_12_destructive_defect_categories_detected(self):
        cases = self._destructive_cases()
        self.assertEqual(len(cases), 12)
        for expected_kind, entries, ui_swf, font_swf in cases:
            with self.subTest(kind=expected_kind):
                report = run_l156_audit(entries, ui_swf, [font_swf])
                self.assertFalse(report["passed"])
                self.assertIn(expected_kind, report["summary"]["defectsByKind"])
                if expected_kind in ("literal_tofu_character", "missing_glyph_codepoint", "notdef_empty_glyph_outline"):
                    matched = [d for d in report["gates"]["glyphCoverage"]["defects"] if d["kind"] == expected_kind]
                    self.assertTrue(matched)
                    self.assertIn("UiAs.Btn.Start", matched[0]["keys"])

    def test_expected_sha256_verification_pass_and_reject(self):
        dict_bytes = _build_dict_bytes(self._base_entries())
        ui_swf = self._base_ui_swf()
        font_swf = _compliant_glyphs("".join(self._base_entries().values()))
        report = run_l156_audit(
            dict_bytes, ui_swf, [font_swf],
            expected_dictionary_sha256=sha256(dict_bytes).hexdigest(),
            expected_ui_swf_sha256=sha256(ui_swf).hexdigest(),
            expected_font_swf_sha256s=[sha256(font_swf).hexdigest()],
        )
        self.assertTrue(report["passed"])
        self.assertTrue(report["assets"]["dictionary"]["expectedSha256Verified"])
        self.assertTrue(report["assets"]["uiSwf"]["expectedSha256Verified"])
        self.assertTrue(report["assets"]["fontSwfs"][0]["expectedSha256Verified"])
        with self.assertRaises(ValueError):
            load_dictionary(dict_bytes, expected_sha256="0" * 64)
        with self.assertRaises(ValueError):
            load_swf(ui_swf, expected_sha256="f" * 64)

    def test_edge_cases_errors_and_graceful_skips(self):
        with self.assertRaises(OSError):
            load_dictionary(Path("/tmp/nonexistent_l156_dict_99999.txt"))
        with self.assertRaises(OSError):
            load_swf(Path("/tmp/nonexistent_l156_ui_99999.swf"))
        with self.assertRaises(ValueError):
            load_swf(b"BAD\x08\x10\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00")
        with self.assertRaises(ValueError):
            load_dictionary(b"\xff\xfeinvalid_utf8\r\n")
        with self.assertRaises(ValueError):
            load_dictionary(b'not_a_tr_line = "broken"\r\n')
        empty_report = run_l156_audit({}, None, [_compliant_glyphs("测试")])
        self.assertTrue(empty_report["passed"])
        self.assertEqual(
            set(empty_report["summary"]["skippedGates"]),
            {"textOverflow", "richText", "glyphCoverage", "localeAndWidth"},
        )
        pure_font_report = run_l156_audit({"UiAs.Ok": "测试"}, None, [_compliant_glyphs("测试")])
        self.assertTrue(pure_font_report["passed"])
        self.assertTrue(pure_font_report["gates"]["textOverflow"]["skipped"])
        self.assertIsNotNone(pure_font_report["gates"]["textOverflow"]["skipReason"])
        self.assertFalse(pure_font_report["gates"]["glyphCoverage"]["skipped"])

    def test_cli_exit_codes_and_json_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ok_dict = root / "ok.txt"
            bad_dict = root / "bad.txt"
            ui_path = root / "ui.swf"
            font_path = root / "font.swf"
            entries = self._base_entries()
            ok_dict.write_bytes(_build_dict_bytes(entries))
            bad_dict.write_bytes(_build_dict_bytes({**entries, "UiAs.Btn.Start": "缺\u25a1"}))
            ui_path.write_bytes(self._base_ui_swf())
            font_path.write_bytes(_compliant_glyphs("".join(entries.values()) + "缺"))
            out_ok = io.StringIO()
            with patch("sys.stdout", out_ok):
                code_ok = main(["--dictionary", str(ok_dict), "--ui-swf", str(ui_path), "--font-swf", str(font_path)])
            self.assertEqual(code_ok, 0)
            self.assertTrue(json.loads(out_ok.getvalue())["passed"])
            out_bad = io.StringIO()
            with patch("sys.stdout", out_bad):
                code_bad = main(["--dictionary", str(bad_dict), "--ui-swf", str(ui_path), "--font-swf", str(font_path)])
            self.assertEqual(code_bad, 1)
            self.assertFalse(json.loads(out_bad.getvalue())["passed"])

    def test_rich_text_tags_and_escapes_stripped_before_glyph_coverage(self):
        # 最小闭环 DefineFont3 仅包含 6 个可见字形：攻、击、力、+、1、0
        minimal_font = _compliant_glyphs("攻击力+100")
        entries = {"UiAs.Stat.Atk": '<font color="#FF0000">攻击力+100</font>'}
        report = run_l156_audit(entries, None, [minimal_font])
        glyph_gate = report["gates"]["glyphCoverage"]
        self.assertTrue(glyph_gate["passed"], glyph_gate)
        self.assertEqual(glyph_gate["defectCount"], 0)
        self.assertEqual(glyph_gate["stats"]["distinctCodepoints"], 6)
        self.assertTrue(report["gates"]["richText"]["passed"])

        # 转义序列 \n 不应作为字形码点误报缺失
        escape_entries = {"UiAs.Desc.Wrap": r'<font color="#00FF00">攻击\n力+100</font>'}
        escape_report = run_l156_audit(escape_entries, None, [minimal_font])
        self.assertTrue(escape_report["gates"]["glyphCoverage"]["passed"], escape_report)
        self.assertEqual(escape_report["gates"]["glyphCoverage"]["defectCount"], 0)

        # 真实缺失可见汉字时仍能准确检出并反查词条键
        missing_entries = {"UiAs.Stat.Crit": '<font color="#FF0000">攻击力+100暴</font>'}
        missing_report = run_l156_audit(missing_entries, None, [minimal_font])
        missing_gate = missing_report["gates"]["glyphCoverage"]
        self.assertFalse(missing_gate["passed"])
        self.assertEqual(missing_gate["defectCount"], 1)
        self.assertEqual(missing_gate["defects"][0]["kind"], "missing_glyph_codepoint")
        self.assertEqual(missing_gate["defects"][0]["codepoint"], f"U+{ord('暴'):04X}")
        self.assertEqual(missing_gate["defects"][0]["keys"], ["UiAs.Stat.Crit"])

    def test_rich_text_entities_broken_tags_and_tofu_edge_cases(self):
        # XML 实体（&lt;、&amp;、&gt;）反转义后的可见符号须参与字库覆盖率检测
        entity_entries = {"UiAs.Entity": "攻击&lt;100&amp;力&gt;0"}
        no_entity_font = _compliant_glyphs("攻击力100")
        entity_fail = run_l156_audit(entity_entries, None, [no_entity_font])
        missing_cps = {d["codepoint"] for d in entity_fail["gates"]["glyphCoverage"]["defects"]}
        self.assertEqual(missing_cps, {"U+003C", "U+0026", "U+003E"})

        with_entity_font = _compliant_glyphs("攻击力100<&>")
        entity_pass = run_l156_audit(entity_entries, None, [with_entity_font])
        self.assertTrue(entity_pass["gates"]["glyphCoverage"]["passed"], entity_pass)

        # 未闭合或损坏标签：richText 报错且 glyphCoverage 不应吞掉后续可见汉字或未转义尖括号
        broken_entries = {
            "UiAs.Unclosed": '<font color="#FF0000">暴击',
            "UiAs.Angle": '攻<b且<font color="#FF0000">力</font>',
        }
        broken_report = run_l156_audit(broken_entries, None, [_compliant_glyphs("攻力")])
        self.assertFalse(broken_report["gates"]["richText"]["passed"])
        self.assertIn("unclosed_tag", broken_report["summary"]["defectsByKind"])
        broken_missing = {
            d["codepoint"]: d["keys"]
            for d in broken_report["gates"]["glyphCoverage"]["defects"]
            if d["kind"] == "missing_glyph_codepoint"
        }
        self.assertEqual(broken_missing[f"U+{ord('暴'):04X}"], ["UiAs.Unclosed"])
        self.assertEqual(broken_missing[f"U+{ord('击'):04X}"], ["UiAs.Unclosed"])
        self.assertEqual(broken_missing["U+003C"], ["UiAs.Angle"])
        self.assertEqual(broken_missing[f"U+{ord('且'):04X}"], ["UiAs.Angle"])

        # 富文本包裹下的字面豆腐块 U+25A1 与 U+FFFD 仍须按原契约检出
        tofu_entries = {"UiAs.Tofu": '<font color="#FF0000">攻击\u25a1\ufffd</font>'}
        tofu_report = run_l156_audit(tofu_entries, None, [_compliant_glyphs("攻击")])
        tofu_cps = {
            d["codepoint"]
            for d in tofu_report["gates"]["glyphCoverage"]["defects"]
            if d["kind"] == "literal_tofu_character"
        }
        self.assertEqual(tofu_cps, {"U+25A1", "U+FFFD"})


if __name__ == "__main__":
    unittest.main()
