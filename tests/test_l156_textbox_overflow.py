# 【模块职责】以合成 SWF 字节夹具验证像素级文本框超宽、折行顶爆、富文本测量与省略号数值遮盖审计。
# 【上游入口与下游输出】unittest 直接调用 l156_ui_overflow_glyph_audit_pr72，验证告警结构与边界条件，不触碰真实游戏资产。
# 【线程模型与不变量】纯内存合成夹具单线程执行；正负对照覆盖 100% 检出率、0 误报率与 0% 富文本跳过率。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增用例保持自包含夹具；改动后用 unittest discover 与 readability_lint 复核。

from struct import pack
import unittest
import zlib

from kritika_client_toolkit.localization_polisher.l156_ui_overflow_glyph_audit_pr72 import (
    audit_swf_textboxes,
    inspect_swf_layout,
)


def _pack_rect(xmin: int, xmax: int, ymin: int, ymax: int) -> bytes:
    values = (xmin, xmax, ymin, ymax)
    nbits = max(v.bit_length() + 1 for v in values)
    mask = (1 << nbits) - 1
    bits = f"{nbits:05b}" + "".join(f"{v & mask:0{nbits}b}" for v in values)
    pad = (-len(bits)) % 8
    bits += "0" * pad
    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def _tag(tag_id: int, content: bytes) -> bytes:
    return pack("<HI", (tag_id << 6) | 63, len(content)) + content


def _swf(tags: bytes, compressed: bool = False) -> bytes:
    payload = b"\x08\0\0\x0c\x01\0" + tags + b"\0\0"
    magic = b"CWS" if compressed else b"FWS"
    total_len = len(payload) + 8
    body = zlib.compress(payload) if compressed else payload
    return magic + pack("<BI", 8, total_len) + body


def _make_font_tag(
    char_id: int,
    name: str,
    advances: dict[str, int],
    *,
    tag_id: int = 75,
    has_layout: bool = True,
    ascent: int = 16384,
    descent: int = 4096,
    leading: int = 2048,
    kerning: dict[tuple[str, str], int] | None = None,
) -> bytes:
    flags = 4 | (128 if has_layout else 0)
    chars = list(advances.keys())
    count = len(chars)
    name_bytes = name.encode("utf-8")
    header = pack("<HBBB", char_id, flags, 0, len(name_bytes)) + name_bytes + pack("<H", count)
    first_off = 2 * (count + 1)
    offsets = b"".join(pack("<H", first_off + idx * 3) for idx in range(count + 1))
    shapes = b"\x10\x0b\0" * count
    codes = b"".join(pack("<H", ord(ch)) for ch in chars)
    layout = b""
    if has_layout:
        adv_bytes = b"".join(pack("<h", advances[ch]) for ch in chars)
        bounds = b"\0" * count
        pairs = kerning or {}
        kern_bytes = pack("<H", len(pairs))
        for (c1, c2), adj in pairs.items():
            kern_bytes += pack("<HHh", ord(c1), ord(c2), adj)
        layout = pack("<hhh", ascent, descent, leading) + adv_bytes + bounds + kern_bytes
    return _tag(tag_id, header + offsets + shapes + codes + layout)


def _make_edit_text_tag(
    char_id: int,
    width_px: int,
    height_px: int,
    *,
    font_id: int = 1,
    font_height_px: int = 16,
    multiline: bool = False,
    word_wrap: bool = False,
    variable_name: str = "",
    initial_text: str = "",
    left_margin_px: int = 0,
    right_margin_px: int = 0,
    leading_px: int = 0,
) -> bytes:
    has_text = bool(initial_text)
    has_layout = bool(left_margin_px or right_margin_px or leading_px)
    hi = 0x01 | (0x80 * int(has_text)) | (0x40 * int(word_wrap)) | (0x20 * int(multiline))
    lo = 0x20 * int(has_layout)
    body = pack("<H", char_id) + _pack_rect(0, width_px * 20, 0, height_px * 20)
    body += pack("<BBHH", hi, lo, font_id, font_height_px * 20)
    if has_layout:
        body += pack("<BHHHh", 0, left_margin_px * 20, right_margin_px * 20, 0, leading_px * 20)
    body += variable_name.encode("utf-8") + b"\0"
    if has_text:
        body += initial_text.encode("utf-8") + b"\0"
    return _tag(37, body)


def _make_export_assets_tag(exports: dict[int, str]) -> bytes:
    body = pack("<H", len(exports))
    for cid, symbol in exports.items():
        body += pack("<H", cid) + symbol.encode("utf-8") + b"\0"
    return _tag(56, body)


def _default_advances() -> dict[str, int]:
    glyphs: dict[str, int] = {}
    for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+-×%., :!":
        glyphs[ch] = 10240
    cjk = "强化装备确认按钮超长说明文字属性加成暴击伤害大幅提升连击倍率触发最大生命值上限第一二三行成功"
    for ch in cjk:
        glyphs[ch] = 20480
    return glyphs


class TextboxOverflowAuditTests(unittest.TestCase):
    def _build_fixture_swf(self, compressed: bool = False) -> bytes:
        font_tag = _make_font_tag(1, "FZZhunYuan-M02", _default_advances())
        btn_tag = _make_edit_text_tag(10, 80, 24, font_id=1, font_height_px=16, variable_name="UiAs.Btn.Enhance")
        tip_tag = _make_edit_text_tag(
            11, 80, 40, font_id=1, font_height_px=16, multiline=True, word_wrap=True,
            variable_name="UiAs.Tip.Skill",
        )
        sprite_tag = _tag(39, pack("<HH", 20, 1) + tip_tag + b"\0\0")
        unexported_tag = _make_edit_text_tag(
            12, 84, 24, font_id=1, font_height_px=16, left_margin_px=2, right_margin_px=2,
        )
        export_tag = _make_export_assets_tag({10: "BtnEnhanceConfirm", 11: "TooltipSkillDesc"})
        return _swf(font_tag + btn_tag + sprite_tag + unexported_tag + export_tag, compressed=compressed)

    def test_parse_edit_text_export_assets_and_sprite(self):
        for compressed in (False, True):
            catalog = inspect_swf_layout(self._build_fixture_swf(compressed))
            self.assertIn(1, catalog.fonts)
            self.assertTrue(catalog.fonts[1].has_layout)
            self.assertEqual(catalog.fonts[1].ascent, 16384)
            self.assertEqual(catalog.fonts[1].descent, 4096)
            self.assertEqual(catalog.fonts[1].leading, 2048)
            self.assertEqual(catalog.symbol_for(10), "BtnEnhanceConfirm")
            self.assertEqual(catalog.symbol_for(11), "TooltipSkillDesc")
            self.assertEqual(catalog.symbol_for(12), "character:12")
            self.assertAlmostEqual(catalog.textboxes[12].budget_width_px, 80.0)
            self.assertTrue(catalog.textboxes[11].multiline)
            self.assertTrue(catalog.textboxes[11].word_wrap)

    def test_single_line_button_horizontal_overflow(self):
        report = audit_swf_textboxes(
            self._build_fixture_swf(),
            [("UiAs.Btn.Enhance", "强化装备确认", "BtnEnhanceConfirm")],
        )
        self.assertEqual(report.measured_count, 1)
        self.assertEqual(report.defect_count, 1)
        defect = report.defects[0]
        self.assertEqual(defect.defect_type, "horizontal_overflow")
        self.assertEqual(defect.entry_key, "UiAs.Btn.Enhance")
        self.assertEqual(defect.swf_symbol, "BtnEnhanceConfirm")
        self.assertAlmostEqual(defect.actual_width_px, 96.0)
        self.assertAlmostEqual(defect.budget_width_px, 80.0)
        self.assertTrue(defect.masked_fragment)

    def test_multiline_tooltip_vertical_wrap_overflow(self):
        report = audit_swf_textboxes(
            self._build_fixture_swf(),
            [("UiAs.Tip.Skill", "强化装备确认按钮超长说明", "TooltipSkillDesc")],
        )
        types = {d.defect_type for d in report.defects}
        self.assertEqual(types, {"vertical_overflow"})
        defect = report.defects[0]
        self.assertEqual(defect.entry_key, "UiAs.Tip.Skill")
        self.assertEqual(defect.swf_symbol, "TooltipSkillDesc")
        self.assertAlmostEqual(defect.actual_height_px, 52.8, places=2)
        self.assertAlmostEqual(defect.budget_height_px, 40.0)
        self.assertIn("说明", defect.masked_fragment)

    def test_richtext_measured_with_zero_skip_rate(self):
        entries = [
            ("UiAs.Rich.Btn", '<font color="#FFD700"><b>强化装备确认</b></font>', "BtnEnhanceConfirm"),
            ("UiAs.Rich.Br", "<font color='#00FF00'>第一行</font><br/>第二行<br>第三行", "TooltipSkillDesc"),
            ("UiAs.Rich.Esc", "第一行\\n第二行\\n第三行", "TooltipSkillDesc"),
            ("UiAs.Blank.Only", "<font color='#FFFFFF'>   </font>", "BtnEnhanceConfirm"),
        ]
        report = audit_swf_textboxes(self._build_fixture_swf(), entries)
        self.assertEqual(report.measured_count, 3)
        self.assertEqual(report.richtext_measured_count, 3)
        self.assertEqual(report.richtext_skipped_count, 0)
        self.assertEqual(report.blank_skipped_count, 1)
        by_key = {d.entry_key: d for d in report.defects}
        self.assertEqual(by_key["UiAs.Rich.Btn"].defect_type, "horizontal_overflow")
        self.assertAlmostEqual(by_key["UiAs.Rich.Btn"].actual_width_px, 96.0)
        self.assertEqual(by_key["UiAs.Rich.Br"].defect_type, "vertical_overflow")
        self.assertEqual(by_key["UiAs.Rich.Esc"].defect_type, "vertical_overflow")

    def test_ellipsis_masks_critical_numeric_values(self):
        cases = [
            ("UiAs.Num.Plus", "超长属性加成 +15", "+15"),
            ("UiAs.Num.Pct", "暴击伤害提升 35%", "35%"),
            ("UiAs.Num.Mult", "连击倍率触发 x2", "x2"),
            ("UiAs.Num.Int", "最大生命上限 9999", "9999"),
        ]
        entries = [(key, text, "BtnEnhanceConfirm") for key, text, _ in cases]
        report = audit_swf_textboxes(self._build_fixture_swf(), entries, ellipsis=True)
        high_alerts = {
            d.entry_key: d for d in report.defects if d.defect_type == "ellipsis_masks_critical_value"
        }
        self.assertEqual(len(high_alerts), len(cases))
        for key, _, token in cases:
            self.assertEqual(high_alerts[key].severity, "high")
            self.assertEqual(high_alerts[key].swf_symbol, "BtnEnhanceConfirm")
            self.assertIn(token, high_alerts[key].masked_fragment)

    def test_valid_plain_and_richtext_zero_false_positives(self):
        entries = [
            ("UiAs.Ok.Plain", "强化装备", "BtnEnhanceConfirm"),
            ("UiAs.Ok.Rich", '<font color="#FFD700"><b>强化+15</b></font>', "BtnEnhanceConfirm"),
            ("UiAs.Ok.Multi", "<b>第一行</b><br/>第二行", "TooltipSkillDesc"),
        ]
        report = audit_swf_textboxes(self._build_fixture_swf(), entries)
        self.assertEqual(report.measured_count, 3)
        self.assertEqual(report.defect_count, 0)

    def test_missing_has_layout_explicitly_reported(self):
        no_layout_font = _make_font_tag(2, "NoLayoutFont", {"测": 20480}, has_layout=False)
        box = _make_edit_text_tag(15, 80, 24, font_id=2, font_height_px=16)
        raw_swf = _swf(no_layout_font + box)
        report = audit_swf_textboxes(raw_swf, [("UiAs.NoLayout", "测", 15)])
        self.assertEqual(report.defect_count, 1)
        defect = report.defects[0]
        self.assertEqual(defect.defect_type, "missing_font_layout_metrics")
        self.assertEqual(defect.severity, "high")
        self.assertEqual(defect.swf_symbol, "character:15")
        self.assertIn("缺少字体布局度量", defect.detail)

    def test_define_font2_em_scaling_and_kerning(self):
        font2 = _make_font_tag(
            3, "LegacyFont2", {"A": 512, "V": 512, ".": 256},
            tag_id=48, ascent=800, descent=224, leading=100, kerning={("A", "V"): -128},
        )
        box_fit = _make_edit_text_tag(30, 18, 24, font_id=3, font_height_px=20)
        box_tight = _make_edit_text_tag(31, 17, 24, font_id=3, font_height_px=20)
        raw_swf = _swf(font2 + box_fit + box_tight)
        report = audit_swf_textboxes(
            raw_swf,
            [("UiAs.Kern.Fit", "AV", 30), ("UiAs.Kern.Tight", "AV", 31)],
        )
        self.assertEqual(report.defect_count, 1)
        defect = report.defects[0]
        self.assertEqual(defect.entry_key, "UiAs.Kern.Tight")
        self.assertAlmostEqual(defect.actual_width_px, 17.5, places=2)

    def test_external_font_library_and_unexported_symbol(self):
        ui_swf = _swf(_make_edit_text_tag(40, 80, 24, font_id=1, font_height_px=16))
        font_swf = _swf(_make_font_tag(1, "FZZhunYuan-M02", _default_advances()))
        report = audit_swf_textboxes(
            ui_swf,
            [("UiAs.Ext.Over", "强化装备确认", 40)],
            font_swfs=(font_swf,),
        )
        self.assertEqual(report.defect_count, 1)
        self.assertEqual(report.defects[0].swf_symbol, "character:40")
        self.assertEqual(report.defects[0].defect_type, "horizontal_overflow")


if __name__ == "__main__":
    unittest.main()
