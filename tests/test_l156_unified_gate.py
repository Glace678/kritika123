# 【模块职责】端到端回归测试：验证 L156 规范主入口统一编排与 pr64/pr70/pr72 高精度检测器 12/12 检出率及 0 误报。
# 【上游入口与下游输出】直接调用 l156_ui_overflow_glyph_audit.run_l156_audit 与 CLI main，使用合成 FWS/CWS/ZWS 夹具验证。
# 【线程模型与不变量】纯内存与临时目录只读测试，不修改游戏资产；每项破坏性探针须 100% 检出且精确定位键与符号。
# 【安全修改指南（供人类与轻量 AI 阅读）】保持单文件<=450行/单函数<=50行/嵌套<=3层；新增子门禁规则须同步补充正反例。

from hashlib import sha256
import io
import json
import lzma
from pathlib import Path
from struct import pack
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from kritika_client_toolkit.localization_polisher.l156_ui_overflow_glyph_audit import (
    load_dictionary,
    load_swf,
    main,
    run_l156_audit,
)


def _bits_to_bytes(bits: str) -> bytes:
    size = (len(bits) + 7) // 8
    return int(bits.ljust(8 * size, "0"), 2).to_bytes(size, "big")


def _signed_bits(value: int, width: int) -> str:
    return f"{value & ((1 << width) - 1):0{width}b}"


def _edge_line(dx: int, dy: int, width: int = 8) -> str:
    return "11" + f"{width - 2:04b}" + "1" + _signed_bits(dx, width) + _signed_bits(dy, width)


def _move_to(x: int, y: int, width: int = 8) -> str:
    return "000001" + f"{width:05b}" + _signed_bits(x, width) + _signed_bits(y, width)


def _ink_triangle_shape() -> bytes:
    style = "00010000" + "000100" + "1"
    edges = _edge_line(20, 0) + _edge_line(0, 20) + _edge_line(-20, -20)
    return _bits_to_bytes(style + edges + "000000")


def _empty_retraced_shape() -> bytes:
    style = "00010000" + "000100" + "1"
    edges = _edge_line(10, 0) + _edge_line(-10, 0)
    return _bits_to_bytes(style + edges + "000000")


def _rect_tofu_shape(x0: int = 0, y0: int = 0, w: int = 40, h: int = 60) -> bytes:
    style = "00010000" + "000101" + f"{8:05b}" + _signed_bits(x0, 8) + _signed_bits(y0, 8) + "1"
    edges = _edge_line(w, 0) + _edge_line(0, h) + _edge_line(-w, 0) + _edge_line(0, -h)
    return _bits_to_bytes(style + edges + "000000")


def _concentric_tofu_shape() -> bytes:
    outer = "00010000" + "000101" + f"{8:05b}" + _signed_bits(0, 8) + _signed_bits(0, 8) + "1"
    outer += _edge_line(60, 0) + _edge_line(0, 80) + _edge_line(-60, 0) + _edge_line(0, -80)
    inner = _move_to(10, 10) + _edge_line(0, 60) + _edge_line(40, 0) + _edge_line(0, -60) + _edge_line(-40, 0)
    return _bits_to_bytes(outer + inner + "000000")


def _tag(kind: int, content: bytes) -> bytes:
    return pack("<HI", 64 * kind + 63, len(content)) + content


def _rect_bytes(xmin: int, xmax: int, ymin: int, ymax: int) -> bytes:
    values = (xmin, xmax, ymin, ymax)
    nbits = max(2, max(v.bit_length() + 1 for v in values))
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
        return b"ZWS" + pack("<BII", 13, total_len, len(alone[13:])) + alone[:5] + alone[13:]
    raise ValueError(f"Unsupported format: {fmt}")


def _build_font3_tag(
    font_id: int, name: str, glyph_specs: list[tuple[int, bytes, int]], has_layout: bool = True
) -> bytes:
    flags = (0x80 if has_layout else 0x00) | 0x04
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
    layout = b""
    if has_layout:
        advances = b"".join(pack("<h", adv) for _, _, adv in glyph_specs)
        layout = pack("<hhh", 16000, 4000, 2000) + advances + (b"\x00" * count) + pack("<H", 0)
    return _tag(75, header + offset_blob + shapes + code_blob + layout)


def _build_export_tag(exports: dict[int, str]) -> bytes:
    body = bytearray(pack("<H", len(exports)))
    for cid, name in exports.items():
        body.extend(pack("<H", cid) + name.encode("utf-8") + b"\0")
    return _tag(56, bytes(body))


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
    lines = [b'\xef\xbb\xbf[FontConfig "zh-Hans"]\r\n', b'fontlib "fonts_unified.swf"\r\n']
    for key, val in entries.items():
        lines.append(f'tr "{key}" = "{val}"\r\n'.encode("utf-8"))
    lines.append(b"\r\n")
    return b"".join(lines)


def _shape_for_char(ch: str, empty: set[str], tofu: set[str], concentric: set[str]) -> bytes:
    if ch in empty:
        return _empty_retraced_shape()
    if ch in concentric:
        return _concentric_tofu_shape()
    if ch in tofu:
        return _rect_tofu_shape()
    return _ink_triangle_shape()


def _build_font_swf(
    text: str,
    *,
    empty_chars: set[str] | None = None,
    tofu_chars: set[str] | None = None,
    concentric_chars: set[str] | None = None,
    has_layout: bool = True,
    fmt: str = "FWS",
) -> bytes:
    empty, tofu, concentric = empty_chars or set(), tofu_chars or set(), concentric_chars or set()
    specs = []
    for code in sorted({ord(c) for c in text if not c.isspace()} | {ord("."), 0x2026}):
        shape = _shape_for_char(chr(code), empty, tofu, concentric)
        advance = 20480 if code > 0x7F else 10240
        specs.append((code, shape, advance))
    tags = _build_font3_tag(1, "UnifiedFont", specs, has_layout=has_layout) + _build_export_tag({1: "Font.Unified"})
    return _build_swf(tags, fmt=fmt)


class L156UnifiedGateTests(unittest.TestCase):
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
            + _build_export_tag({10: "Sym.BtnStart", 11: "Sym.DescSkill"})
        )
        return _build_swf(tags, fmt=fmt)

    def test_compliant_assets_pass_across_fws_cws_zws_with_zero_false_positives(self):
        entries = self._base_entries()
        dict_bytes = _build_dict_bytes(entries)
        for fmt in ("FWS", "CWS", "ZWS"):
            with self.subTest(fmt=fmt):
                ui_swf = self._base_ui_swf(fmt=fmt)
                font_swf = _build_font_swf("".join(entries.values()), fmt=fmt)
                report = run_l156_audit(dict_bytes, ui_swf, [font_swf])
                self.assertTrue(report["passed"], report)
                self.assertEqual(report["summary"]["totalDefects"], 0)
                self.assertEqual(report["assets"]["uiSwf"]["format"], fmt)
                self.assertEqual(report["assets"]["fontSwfs"][0]["format"], fmt)
                cov = report["gates"]["localeAndWidth"]["stats"]["charsetCoverage"]
                self.assertEqual(cov["overall"]["coverage_percent"], 100.0)

    def _twelve_destructive_probes(self) -> list[tuple[str, str, dict[str, str], bytes, bytes]]:
        base = self._base_entries()
        pool = (
            "".join(base.values())
            + "超长文本溢出测试一二三四五六七八九十攻击力提升缺字测试한국어＋％１２３，。（）&<>^G{#Z}第一二三四行+0123456789%"
        )
        font_ok = _build_font_swf(pool)
        ui_ok = self._base_ui_swf()
        wide_max_ui = _build_swf(_build_edit_text_tag(10, 500, 24, 1, 12, "UiAs.Btn.Start", max_length=8))
        return [
            ("textOverflow", "horizontal_overflow", {**base, "UiAs.Btn.Start": "超长文本溢出测试一二三四五六七八九十"}, ui_ok, font_ok),
            ("textOverflow", "vertical_overflow", {**base, "UiAs.Desc.Skill": r"第一行\n第二行\n第三行\n第四行"}, ui_ok, font_ok),
            ("textOverflow", "ellipsis_masks_critical_value", {**base, "UiAs.Btn.Start": "超长文本溢出测试攻击力+150%"}, ui_ok, font_ok),
            ("textOverflow", "max_length_overflow", {**base, "UiAs.Btn.Start": "一二三四五六七八九十一二三"}, wide_max_ui, font_ok),
            ("richText", "unclosed_tag", {**base, "UiAs.Tip.Bonus": '<font color="#FFAA00">未闭合标签'}, ui_ok, font_ok),
            ("richText", "mismatched_closing_tag", {**base, "UiAs.Tip.Bonus": '<font color="#FFAA00">交错标签</b></font>'}, ui_ok, font_ok),
            ("richText", "invalid_color_hex", {**base, "UiAs.Tip.Bonus": '<font color="#GGGGGG">坏色码</font>'}, ui_ok, font_ok),
            ("richText", "unescaped_entity", {**base, "UiAs.Tip.Bonus": "攻击力 & 暴击率 < 100"}, ui_ok, font_ok),
            ("glyphCoverage", "literal_tofu_character", {**base, "UiAs.Btn.Start": "战斗\u25a1"}, ui_ok, font_ok),
            ("glyphCoverage", "missing_codepoint", {**base, "UiAs.Btn.Start": "饕餮"}, ui_ok, font_ok),
            ("glyphCoverage", "notdef_tofu", {**base, "UiAs.Btn.Start": "缺字"}, ui_ok, _build_font_swf(pool, tofu_chars={"缺"})),
            ("localeAndWidth", "fullwidth_alnum_or_operator", {**base, "UiAs.Btn.Start": "增益＋１２３％"}, ui_ok, font_ok),
        ]

    def test_all_12_standard_destructive_probes_100_percent_detected(self):
        probes = self._twelve_destructive_probes()
        self.assertEqual(len(probes), 12)
        for gate_name, expected_kind, entries, ui_swf, font_swf in probes:
            with self.subTest(gate=gate_name, kind=expected_kind):
                report = run_l156_audit(entries, ui_swf, [font_swf])
                self.assertFalse(report["passed"], f"Probe {expected_kind} was missed")
                self.assertIn(expected_kind, report["summary"]["defectsByKind"])
                self.assertFalse(report["gates"][gate_name]["passed"])

    def test_extra_high_precision_detectors_from_pr64_pr70_pr72_and_canonical(self):
        base = self._base_entries()
        pool = "".join(base.values()) + "缺字测试한국어，。（）,^GGGGGG{#ZZ}"
        ui_ok = self._base_ui_swf()
        cases = [
            ("textOverflow", "missing_font_layout_metrics", base, ui_ok, _build_font_swf(pool, has_layout=False)),
            ("richText", "invalid_color_hex", {**base, "UiAs.Tip.Bonus": "^GGGGGG自定义色码"}, ui_ok, _build_font_swf(pool)),
            ("glyphCoverage", "empty_outline", {**base, "UiAs.Btn.Start": "缺字"}, ui_ok, _build_font_swf(pool, empty_chars={"缺"})),
            ("glyphCoverage", "notdef_tofu", {**base, "UiAs.Btn.Start": "缺字"}, ui_ok, _build_font_swf(pool, concentric_chars={"缺"})),
            ("localeAndWidth", "residual_source_script", {**base, "UiAs.Btn.Start": "开始한국어"}, ui_ok, _build_font_swf(pool)),
            ("localeAndWidth", "mixed_width_bracket_or_quote", {**base, "UiAs.Btn.Start": "战斗（错配)"}, ui_ok, _build_font_swf(pool)),
            ("localeAndWidth", "mixed_cjk_halfwidth_punctuation", {**base, "UiAs.Btn.Start": "战斗,测试。"}, ui_ok, _build_font_swf(pool)),
        ]
        for gate_name, expected_kind, entries, ui_swf, font_swf in cases:
            with self.subTest(gate=gate_name, kind=expected_kind):
                report = run_l156_audit(entries, ui_swf, [font_swf])
                self.assertFalse(report["passed"])
                self.assertIn(expected_kind, report["summary"]["defectsByKind"])

    def test_sha256_verification_and_graceful_skips(self):
        entries = self._base_entries()
        dict_bytes = _build_dict_bytes(entries)
        ui_swf = self._base_ui_swf()
        font_swf = _build_font_swf("".join(entries.values()))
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
        empty_report = run_l156_audit({}, None, [font_swf])
        self.assertTrue(empty_report["passed"])
        self.assertEqual(set(empty_report["summary"]["skippedGates"]), {"textOverflow", "richText", "glyphCoverage", "localeAndWidth"})

    def test_cli_module_and_main_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ok_dict, bad_dict = root / "ok.txt", root / "bad.txt"
            ui_path, font_path, out_json = root / "ui.swf", root / "font.swf", root / "report.json"
            entries = self._base_entries()
            ok_dict.write_bytes(_build_dict_bytes(entries))
            bad_dict.write_bytes(_build_dict_bytes({**entries, "UiAs.Btn.Start": "超长文本溢出测试攻击力+150%"}))
            ui_path.write_bytes(self._base_ui_swf())
            font_path.write_bytes(_build_font_swf("".join(entries.values()) + "超长文本溢出测试攻击力+150%"))
            out_ok = io.StringIO()
            with patch("sys.stdout", out_ok):
                code_ok = main(["--dictionary", str(ok_dict), "--ui-swf", str(ui_path), "--font-swf", str(font_path)])
            self.assertEqual(code_ok, 0)
            self.assertTrue(json.loads(out_ok.getvalue())["passed"])
            code_bad = main(["--dictionary", str(bad_dict), "--ui-swf", str(ui_path), "--font-swf", str(font_path), "--output", str(out_json)])
            self.assertEqual(code_bad, 1)
            bad_report = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertFalse(bad_report["passed"])
            self.assertIn("ellipsis_masks_critical_value", bad_report["summary"]["defectsByKind"])
            proc = subprocess.run(
                [sys.executable, "-m", "kritika_client_toolkit.localization_polisher.l156_ui_overflow_glyph_audit",
                 "--dictionary", str(ok_dict), "--ui-swf", str(ui_path), "--font-swf", str(font_path)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(json.loads(proc.stdout)["passed"])


if __name__ == "__main__":
    unittest.main()
