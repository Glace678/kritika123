"""【模块职责】验证 l156_ui_overflow_glyph_audit_pr70 的豆腐块识别、倒排索引、富文本剥离与零容忍门禁。
【上游入口与下游输出】unittest 合成 SWF 字库与本地化词库，覆盖缺码、空轮廓、单双框豆腐块与零误报夹具。
【线程模型与不变量】纯内存与临时目录只读测试，不读取游戏商业字库或修改任何既有模块。
【安全修改指南（供人类与轻量 AI 阅读）】新增几何判定或白名单条目时须同步补充正向检出与负向零误报断言。
"""
import contextlib
import io
import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
import zlib

from kritika_client_toolkit.localization_polisher.l156_ui_overflow_glyph_audit_pr70 import (
    GlyphStreamError,
    STATUS_EMPTY,
    STATUS_MISSING,
    STATUS_TOFU,
    STATUS_VALID_INK,
    audit_swf_bytes,
    build_codepoint_index,
    main,
    strip_rich_text,
)


def _sbits(value, width):
    mask = (1 << width) - 1
    return f"{value & mask:0{width}b}"


def _bit_width(*values):
    width = 2
    for val in values:
        while val < -(1 << (width - 1)) or val >= (1 << (width - 1)):
            width += 1
    return width


def _pack_bits(bits):
    size = (len(bits) + 7) // 8
    return int(bits.ljust(size * 8, "0"), 2).to_bytes(size, "big")


def _move_to(x, y, fill1=1):
    w = _bit_width(x, y) if (x or y) else 1
    flags = 1 | (4 if fill1 is not None else 0)
    out = "0" + f"{flags:05b}" + f"{w:05b}" + _sbits(x, w) + _sbits(y, w)
    if fill1 is not None:
        out += f"{fill1:01b}"
    return out


def _line(dx, dy):
    w = max(2, _bit_width(dx, dy))
    return "11" + f"{w - 2:04b}" + "1" + _sbits(dx, w) + _sbits(dy, w)


def _curve(cx, cy, ax, ay):
    w = max(2, _bit_width(cx, cy, ax, ay))
    return "10" + f"{w - 2:04b}" + _sbits(cx, w) + _sbits(cy, w) + _sbits(ax, w) + _sbits(ay, w)


def shape_solid_rect(x=0, y=0, w=80, h=100):
    bits = "00010000" + _move_to(x, y, fill1=1)
    bits += _line(w, 0) + _line(0, h) + _line(-w, 0) + _line(0, -h) + "000000"
    return _pack_bits(bits)


def shape_hollow_rect(x=0, y=0, w=100, h=120, border=15):
    bits = "00010000" + _move_to(x, y, fill1=1)
    bits += _line(w, 0) + _line(0, h) + _line(-w, 0) + _line(0, -h)
    ix, iy = x + border, y + border
    iw, ih = w - 2 * border, h - 2 * border
    bits += _move_to(ix, iy, fill1=None)
    bits += _line(0, ih) + _line(iw, 0) + _line(0, -ih) + _line(-iw, 0)
    return _pack_bits(bits + "000000")


def shape_complex_glyph():
    bits = "00010000" + _move_to(0, 0, fill1=1)
    bits += _line(60, 0) + _curve(20, 20, -20, 40) + _line(-30, 20) + _line(-30, 0)
    bits += _line(0, -80) + "000000"
    return _pack_bits(bits)


def shape_retraced_zero():
    bits = "00010000" + _move_to(0, 0, fill1=1) + _line(40, 0) + _line(-40, 0) + "000000"
    return _pack_bits(bits)


def _swf_tag(kind, content):
    return pack("<HI", (kind << 6) | 63, len(content)) + content


def _make_swf(tags, compressed=False):
    payload = b"\x08\0\0\x0c\x01\0" + tags + b"\0\0"
    mark = b"CWS" if compressed else b"FWS"
    length = len(payload) + 8
    body = zlib.compress(payload) if compressed else payload
    return mark + pack("<BI", 8, length) + body


def _make_define_font3(font_id, name, glyphs):
    name_bytes = name.encode("utf-8")
    count = len(glyphs)
    flags = 4 | 8  # WideCodes + WideOffsets
    header = pack("<HBBB", font_id, flags, 0, len(name_bytes)) + name_bytes + pack("<H", count)
    offset = 4 * (count + 1)
    offsets = [offset]
    shapes = bytearray()
    for _, raw_shape in glyphs:
        shapes.extend(raw_shape)
        offset += len(raw_shape)
        offsets.append(offset)
    offset_table = b"".join(pack("<I", off) for off in offsets)
    code_table = b"".join(pack("<H", cp) for cp, _ in glyphs)
    return header + offset_table + bytes(shapes) + code_table


def _make_symbol_tag(kind, pairs):
    body = bytearray(pack("<H", len(pairs)))
    for char_id, sym_name in pairs:
        body.extend(pack("<H", char_id))
        body.extend(sym_name.encode("utf-8") + b"\0")
    return _swf_tag(kind, bytes(body))


class GlyphNotdefAuditTests(unittest.TestCase):
    def test_detects_missing_empty_and_single_tofu_with_keys_and_symbols(self):
        glyphs = [
            (0, shape_hollow_rect()),
            (ord("正"), shape_complex_glyph()),
            (ord("测"), shape_solid_rect(5, 5, 70, 90)),
            (ord("空"), b""),
            (ord("线"), shape_retraced_zero()),
        ]
        tags = (
            _swf_tag(75, _make_define_font3(7, "FZZhunYuan-M02", glyphs))
            + _make_symbol_tag(56, [(7, "$NormalFont")])
            + _make_symbol_tag(76, [(7, "Font_FZZhunYuan")])
        )
        entries = {
            "UiAs.Btn.Ok": "正测",
            "UiAs.Tip.Empty": "空线",
            "UiAs.Tip.Missing": "缺测",
        }
        report = audit_swf_bytes(_make_swf(tags, compressed=True), entries)
        self.assertFalse(report["passed"])
        self.assertEqual(report["totals"], {
            STATUS_VALID_INK: 1, STATUS_MISSING: 1, STATUS_EMPTY: 2, STATUS_TOFU: 1,
        })
        defects = {item["char"]: item for item in report["faces"][0]["defects"]}
        self.assertEqual(defects["缺"]["status"], STATUS_MISSING)
        self.assertEqual(defects["缺"]["affected_keys"], ["UiAs.Tip.Missing"])
        self.assertEqual(defects["缺"]["swf_symbols"], ["$NormalFont", "Font_FZZhunYuan"])
        self.assertEqual(defects["空"]["status"], STATUS_EMPTY)
        self.assertEqual(defects["线"]["status"], STATUS_EMPTY)
        self.assertEqual(defects["测"]["status"], STATUS_TOFU)
        self.assertEqual(defects["测"]["affected_keys"], ["UiAs.Btn.Ok", "UiAs.Tip.Missing"])

    def test_detects_concentric_hollow_tofu_and_glyph0_signature_match(self):
        notdef = shape_hollow_rect(0, 0, 100, 120, 15)
        shifted_notdef = shape_hollow_rect(20, 30, 100, 120, 15)
        self.assertNotEqual(notdef, shifted_notdef)
        glyphs = [
            (0, notdef),
            (ord("字"), shape_hollow_rect(0, 0, 80, 90, 12)),
            (ord("한"), shape_hollow_rect(0, 0, 90, 90, 10)),
            (ord("A"), shape_solid_rect(0, 0, 60, 80)),
            (ord("。"), shifted_notdef),
            (ord("！"), notdef),
        ]
        swf_raw = _make_swf(_swf_tag(75, _make_define_font3(9, "TestFace", glyphs)))
        entries = {"UiAs.Sample": "字한A。！"}
        report = audit_swf_bytes(swf_raw, entries)
        self.assertFalse(report["passed"])
        self.assertEqual(report["totals"][STATUS_TOFU], 5)
        defects = {item["char"]: item for item in report["faces"][0]["defects"]}
        self.assertEqual(defects["字"]["detail"], "concentric_hollow_rect")
        self.assertEqual(defects["한"]["detail"], "concentric_hollow_rect")
        self.assertEqual(defects["A"]["detail"], "single_axis_aligned_rect")
        self.assertEqual(defects["。"]["detail"], "matches_notdef_glyph0_signature")
        self.assertEqual(defects["！"]["detail"], "matches_notdef_glyph0_bytes")

    def test_zero_false_positives_for_complex_glyphs_and_box_whitelist(self):
        notdef = shape_hollow_rect()
        glyphs = [
            (0, notdef),
            (ord("龙"), shape_complex_glyph()),
            (ord("K"), shape_complex_glyph()),
            (ord("한"), shape_complex_glyph()),
            (0x25A0, shape_solid_rect()),
            (0x25A1, notdef),
            (0x25FB, shape_hollow_rect()),
            (0x25FE, shape_solid_rect()),
        ]
        swf_raw = _make_swf(_swf_tag(75, _make_define_font3(3, "CleanFont", glyphs)))
        entries = {"UiAs.Clean": "龙K한\u25a0\u25a1\u25fb\u25fe"}
        report = audit_swf_bytes(swf_raw, entries)
        self.assertTrue(report["passed"])
        self.assertEqual(report["totals"][STATUS_VALID_INK], 7)
        self.assertEqual(report["faces"][0]["defects"], [])

    def test_rich_text_stripping_and_no_32_truncation_with_pagination(self):
        raw_text = "<font color='#FF0000'><b>测</b></font><br/>&amp;&lt;&#x8BD5;\\n\\t\u200b\ufeff"
        self.assertEqual(strip_rich_text(raw_text), "测&<试")
        missing_chars = [chr(0x4E00 + i) for i in range(45)]
        entries = {f"UiAs.Row.{i:02d}": f"<b>{ch}</b>" for i, ch in enumerate(missing_chars)}
        index = build_codepoint_index(entries)
        self.assertEqual(len(index.codepoint_to_keys), 45)
        glyphs = [(0, shape_hollow_rect()), (ord("正"), shape_complex_glyph())]
        swf_raw = _make_swf(_swf_tag(75, _make_define_font3(1, "SmallFont", glyphs)))
        full = audit_swf_bytes(swf_raw, entries)
        self.assertFalse(full["passed"])
        self.assertEqual(len(full["faces"][0]["defects"]), 45)
        self.assertEqual(full["faces"][0]["pagination"]["total_defects"], 45)
        paged = audit_swf_bytes(swf_raw, entries, page=2, page_size=20)
        self.assertEqual(len(paged["faces"][0]["defects"]), 20)
        self.assertEqual(paged["faces"][0]["pagination"]["total_pages"], 3)

    def test_corrupted_glyph_stream_raises_structured_error(self):
        truncated = b"\x10\xff"
        glyphs = [(0, shape_hollow_rect()), (ord("坏"), truncated)]
        swf_raw = _make_swf(_swf_tag(75, _make_define_font3(5, "BrokenFont", glyphs)))
        with self.assertRaises(GlyphStreamError) as ctx:
            audit_swf_bytes(swf_raw, {"UiAs.Broken": "坏"})
        err = ctx.exception.to_dict()
        self.assertEqual(err["reason"], "corrupted_glyph_bitstream")
        self.assertEqual(err["font_name"], "BrokenFont")
        self.assertEqual(err["codepoint"], ord("坏"))
        self.assertEqual(err["glyph_index"], 1)

    def test_cli_zero_tolerance_exit_codes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            dict_path = root / "FontConfig_zh-Hans.txt"
            dict_path.write_bytes(
                b'\xef\xbb\xbf[FontConfig "zh-Hans"]\r\n'
                b'tr "UiAs.Hello" = "<font color=\'#fff\'>\xe6\xad\xa3</font>"\r\n'
                b"\r\n"
            )
            good_swf = root / "good.swf"
            good_swf.write_bytes(_make_swf(_swf_tag(75, _make_define_font3(1, "F", [
                (0, shape_hollow_rect()),
                (ord("正"), shape_complex_glyph()),
            ]))))
            bad_swf = root / "bad.swf"
            bad_swf.write_bytes(_make_swf(_swf_tag(75, _make_define_font3(1, "F", [
                (0, shape_hollow_rect()),
                (ord("正"), shape_solid_rect()),
            ]))))
            out_json = root / "report.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_good = main(["--font-library", str(good_swf), "--dictionary", str(dict_path)])
            self.assertEqual(rc_good, 0)
            self.assertTrue(json.loads(buf.getvalue())["passed"])
            buf_bad = io.StringIO()
            with contextlib.redirect_stdout(buf_bad):
                rc_bad = main([
                    "--font-library", str(bad_swf), "--dictionary", str(dict_path),
                    "--json-out", str(out_json),
                ])
            self.assertEqual(rc_bad, 1)
            written = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertFalse(written["passed"])
            self.assertEqual(written["libraries"][0]["totals"][STATUS_TOFU], 1)


if __name__ == "__main__":
    unittest.main()
