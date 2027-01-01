"""【模块职责】提供解耦的参数化只读资产加载器与 L156 UI 溢出/富文本/字库/语种统一门禁。
【上游入口与下游输出】接收任意词库路径或映射、UI/字库 SWF 路径或字节流，输出含 SHA-256 溯源的结构化报告与 0/1 退出码。
【线程模型与不变量】纯函数式单线程只读解析，不修改原资产与既有模块；仅在显式指定 expected_sha256 时强校验摘要。
【安全修改指南（供人类与轻量 AI 阅读）】保持 450 行/50 行/三层嵌套上限；新增规则须同步补充 tests/test_l156_incremental_audit.py。
"""
import argparse, html, json, lzma, re, zlib
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from .l156_ui_overflow_glyph_audit_pr70 import ESCAPE_MAP, ESCAPE_RE
from .movie import Actions, Cursor, LIMIT
from .outlines import Bits, spacing
from .polish import HANGUL, entry
from .typefaces import Typeface, font

DICT_LIMIT, SWF_MAGICS, TOFU_CODES = 40 * 1024 * 1024, (b"FWS", b"CWS", b"ZWS"), (0x25A1, 0xFFFD)
HTML_TAG_RE = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9]*)([^>]*)>")
VISIBLE_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9]*(?:\s+[^<>]*)?/?>")
COLOR_ATTR_RE = re.compile(r"""color\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.IGNORECASE)
VALID_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$")
SELF_CLOSING_TAGS = frozenset({"br", "img", "hr"})
PROTECTED_STRIP_RE = re.compile(r"<[^>]+>|%[A-Za-z][A-Za-z0-9_]*%|\{[^}]*\}|\\[ntr\\\"']")
FW_MISUSE_RE = re.compile(r"[\uFF10-\uFF19\uFF21-\uFF3A\uFF41-\uFF5A\uFF05\uFF1C\uFF1E\uFF5B\uFF5D\uFF3C\uFF03\uFF1D\uFF02\uFF07]")
HW_CJK_PUNCT_RE = re.compile(r"(?:[\u4E00-\u9FFF][,:;?!()]|[,:;?!()][\u4E00-\u9FFF])")
MISMATCHED_PAIRS = (("（", ")"), ("(", "）"), ("【", "]"), ("[", "】"), ("「", "]"), ("“", '"'))

@dataclass(frozen=True)
class DictionaryAsset:
    entries: dict[str, str]
    sha256: str
    source: str
    expected_sha256_verified: bool
    codepoint_counts: Counter
    codepoint_to_keys: dict[int, list[str]]

@dataclass(frozen=True)
class TextBoxSpec:
    box_id: int
    variable_name: str
    width_px: float
    height_px: float
    font_id: int | None
    font_height_px: float
    multiline: bool
    word_wrap: bool
    html: bool
    max_length: int
    initial_text: str
    bound_key: str | None = None

@dataclass(frozen=True)
class SwfAsset:
    source: str
    sha256: str
    format: str
    expected_sha256_verified: bool
    fonts: dict[int, Typeface]
    text_boxes: list[TextBoxSpec]
    action_uses: Counter

def _verify_sha256(actual: str, expected: str | None, label: str) -> bool:
    if expected is None:
        return False
    if actual.lower() != expected.lower():
        raise ValueError(f"{label} SHA-256 mismatch: expected {expected}, got {actual}")
    return True

def _read_path_bytes(path: Path, limit: int, label: str) -> bytes:
    if not path.exists():
        raise FileNotFoundError(f"{label} not found: {path}")
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError(f"{label} invalid file or exceeds size limit ({limit} bytes): {path}")
    return path.read_bytes()

def _build_dictionary_asset(entries: dict[str, str], digest: str, source: str, verified: bool) -> DictionaryAsset:
    counts, cp_keys = Counter(), {}
    for key, text in entries.items():
        visible = html.unescape(VISIBLE_TAG_RE.sub("", ESCAPE_RE.sub(lambda m: ESCAPE_MAP[m.group(1)], text)))
        for code in (ord(ch) for ch in visible if not spacing(ord(ch))):
            counts[code] += 1
            cp_keys.setdefault(code, set()).add(key)
    return DictionaryAsset(entries, digest, source, verified, counts, {c: sorted(k) for c, k in cp_keys.items()})

def _parse_dictionary_bytes(raw: bytes) -> dict[str, str]:
    entries: dict[str, str] = {}
    in_header = True
    for raw_line in raw.splitlines(keepends=True):
        normalized = raw_line if raw_line.endswith(b"\r\n") else raw_line.rstrip(b"\n") + b"\r\n"
        if normalized == b"\r\n":
            in_header = False
            continue
        if in_header and normalized.lstrip(b"\xef\xbb\xbf").startswith((b"[FontConfig ", b"fontlib ", b"map ")):
            continue
        in_header = False
        key, text = entry(normalized)
        if key in entries:
            raise ValueError(f"Duplicate translation key: {key}")
        entries[key] = text
    return entries

def load_dictionary(source: Path | str | bytes | Mapping[str, str], expected_sha256: str | None = None) -> DictionaryAsset:
    """Read-only parameterized dictionary loader accepting path, raw bytes, or key-value mapping."""
    if isinstance(source, Mapping):
        entries = {str(k): str(v) for k, v in source.items()}
        digest = sha256(json.dumps(entries, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
        return _build_dictionary_asset(entries, digest, "<mapping>", _verify_sha256(digest, expected_sha256, "Dictionary"))
    if isinstance(source, (bytes, bytearray, memoryview)):
        raw, label = bytes(source), "<bytes>"
    else:
        path = Path(source)
        raw, label = _read_path_bytes(path, DICT_LIMIT, "Dictionary"), str(path)
    digest = sha256(raw).hexdigest()
    verified = _verify_sha256(digest, expected_sha256, "Dictionary")
    return _build_dictionary_asset(_parse_dictionary_bytes(raw), digest, label, verified)

def _decompress_zws(raw: bytes, expected: int) -> bytes:
    if len(raw) < 17 or len(raw) - 17 != int.from_bytes(raw[8:12], "little"):
        raise ValueError("Invalid ZWS header or compressed payload length")
    stream = raw[12:17] + (expected - 8).to_bytes(8, "little") + raw[17:]
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
    payload = decoder.decompress(stream, max_length=expected - 7)
    if not decoder.eof or decoder.unused_data:
        raise ValueError("Truncated or trailing ZWS LZMA stream")
    return payload

def _decompress_swf_payload(raw: bytes) -> tuple[str, bytes]:
    if len(raw) < 12 or len(raw) > LIMIT or raw[:3] not in SWF_MAGICS:
        raise ValueError(f"Invalid SWF length or unsupported magic bytes: {raw[:3]!r}")
    magic = raw[:3]
    expected = int.from_bytes(raw[4:8], "little")
    if not 12 < expected <= LIMIT:
        raise ValueError("SWF declared uncompressed size out of bounds")
    if magic == b"FWS":
        payload = raw[8:]
    elif magic == b"CWS":
        decoder = zlib.decompressobj()
        payload = decoder.decompress(raw[8:], expected - 7)
        if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError("Truncated or trailing CWS zlib stream")
    else:
        payload = _decompress_zws(raw, expected)
    if len(payload) != expected - 8:
        raise ValueError("Declared SWF uncompressed length mismatch")
    return magic.decode("ascii"), payload

def _read_rect_twips(cursor: Cursor) -> tuple[int, int, int, int]:
    if not cursor.remaining():
        raise ValueError("Missing SWF RECT")
    nbits = cursor.data[cursor.pos] >> 3
    reader = Bits(cursor.take((5 + 4 * nbits + 7) // 8))
    reader.take(5)
    return reader.signed(nbits), reader.signed(nbits), reader.signed(nbits), reader.signed(nbits)

def _parse_edit_text(payload: Cursor) -> TextBoxSpec:
    box_id, (xmin, xmax, ymin, ymax) = payload.number(2), _read_rect_twips(payload)
    f1, f2 = payload.number(1), payload.number(1)
    font_id = payload.number(2) if (f1 & 0x01) else None
    if f2 & 0x80:
        payload.string()
    font_height = payload.number(2) if (f1 & 0x01) else 240
    if f1 & 0x04:
        payload.take(4)
    max_length = payload.number(2) if (f1 & 0x02) else 0
    left_margin, right_margin = 0, 0
    if f2 & 0x20:
        payload.take(1)
        left_margin, right_margin = payload.number(2), payload.number(2)
        payload.take(4)
    var_name = payload.string()
    initial = payload.string() if (f1 & 0x80) else ""
    payload.finish()
    width_px = max(0.0, (xmax - xmin - left_margin - right_margin) / 20.0)
    return TextBoxSpec(box_id, var_name, width_px, max(0.0, (ymax - ymin) / 20.0), font_id, font_height / 20.0, bool(f1 & 0x20), bool(f1 & 0x40), bool(f2 & 0x02), max_length, initial)

def _visit_swf_tags(cursor: Cursor, state: dict, depth: int) -> None:
    if depth > 32:
        raise ValueError("SWF sprite nesting exceeds limit")
    while cursor.remaining():
        head = cursor.number(2)
        tag, size = head >> 6, head & 63
        if size == 63:
            size = cursor.number(4)
        payload = Cursor(cursor.take(size))
        state["total"] += 1
        if state["total"] > 1_000_000:
            raise ValueError("SWF tag count exceeds limit")
        if tag == 0:
            payload.finish()
            cursor.finish()
            return
        _dispatch_swf_tag(tag, payload, state, depth)
    raise ValueError("Missing SWF End tag")

def _dispatch_swf_tag(tag: int, payload: Cursor, state: dict, depth: int) -> None:
    if tag == 39:
        payload.take(4)
        _visit_swf_tags(payload, state, depth + 1)
    elif tag in (12, 59):
        if tag == 59:
            payload.take(2)
        state["actions"].read(payload)
    elif tag in (48, 75):
        identity, face = font(payload, tag, state["points"])
        if identity in state["fonts"]:
            raise ValueError(f"Duplicate font character identifier: {identity}")
        state["fonts"][identity] = face
    elif tag == 37:
        state["boxes"].append(_parse_edit_text(payload))

def load_swf(source: Path | str | bytes, points: set[int] | None = None, expected_sha256: str | None = None) -> SwfAsset:
    """Read-only parameterized SWF loader supporting FWS/CWS/ZWS, fonts, actions, and DefineEditText."""
    if isinstance(source, (bytes, bytearray, memoryview)):
        raw, label = bytes(source), "<bytes>"
    else:
        path = Path(source)
        raw, label = _read_path_bytes(path, LIMIT, "SWF"), str(path)
    digest = sha256(raw).hexdigest()
    verified = _verify_sha256(digest, expected_sha256, "SWF")
    fmt, payload = _decompress_swf_payload(raw)
    cursor = Cursor(payload)
    _read_rect_twips(cursor)
    cursor.take(4)
    state = {"points": points, "fonts": {}, "boxes": [], "actions": Actions(), "total": 0}
    _visit_swf_tags(cursor, state, 0)
    return SwfAsset(label, digest, fmt, verified, state["fonts"], state["boxes"], state["actions"].uses)

def _advance_map(fonts: dict[int, Typeface], font_id: int | None) -> tuple[dict[int, int], float]:
    face = fonts.get(font_id) if font_id is not None else None
    if face is None and fonts:
        face = next(iter(fonts.values()))
    if face is None or not face.advances:
        return {}, 20480.0
    return dict(zip(face.codes, face.advances)), (20480.0 if face.tag == 75 else 1024.0)

def _char_width_px(ch: str, font_px: float, advances: dict[int, int], em_square: float) -> float:
    code = ord(ch)
    if code in advances and advances[code] > 0:
        return advances[code] * font_px / em_square
    if ch.isspace():
        return font_px * 0.33
    return font_px if code > 0x7F else font_px * 0.55

def _measure_box_lines(text: str, box: TextBoxSpec, advances: dict[int, int], em_square: float) -> tuple[float, int]:
    plain = HTML_TAG_RE.sub("", text).replace("\\n", "\n")
    max_width, wrapped_lines = 0.0, 0
    for line in plain.split("\n"):
        width = sum(_char_width_px(c, box.font_height_px, advances, em_square) for c in line)
        max_width = max(max_width, width)
        if box.word_wrap and box.width_px > 0 and width > box.width_px:
            wrapped_lines += max(1, int((width + box.width_px - 1e-6) // box.width_px))
        else:
            wrapped_lines += 1
    return max_width, wrapped_lines

def _resolve_box_text(box: TextBoxSpec, entries: dict[str, str]) -> tuple[str, str]:
    for candidate in (box.bound_key, box.variable_name, box.initial_text):
        if candidate and candidate in entries:
            return candidate, entries[candidate]
    return box.bound_key or box.variable_name or f"box:{box.box_id}", box.initial_text

def audit_text_overflow(boxes: list[TextBoxSpec], entries: dict[str, str], fonts: dict[int, Typeface]) -> dict:
    """Sub-gate 1: Check horizontal/vertical pixel overflow and maxLength overflow."""
    if not boxes:
        return _gate_result([], True, "no text boxes supplied or found in UI SWF", {"boxesChecked": 0})
    defects = []
    for box in boxes:
        key, text = _resolve_box_text(box, entries)
        plain = HTML_TAG_RE.sub("", text).replace("\\n", "\n")
        advances, em_square = _advance_map(fonts, box.font_id)
        max_w, line_count = _measure_box_lines(text, box, advances, em_square)
        if not box.word_wrap and box.width_px > 0 and max_w > box.width_px:
            defects.append({"kind": "horizontal_pixel_overflow", "key": key, "boxId": box.box_id, "measuredWidthPx": round(max_w, 2), "boxWidthPx": round(box.width_px, 2)})
        needed_h = line_count * box.font_height_px * 1.2
        if box.height_px > 0 and (box.multiline or box.word_wrap) and needed_h > box.height_px:
            defects.append({"kind": "vertical_pixel_overflow", "key": key, "boxId": box.box_id, "measuredHeightPx": round(needed_h, 2), "boxHeightPx": round(box.height_px, 2), "lineCount": line_count})
        if box.max_length > 0 and len(plain) > box.max_length:
            defects.append({"kind": "max_length_overflow", "key": key, "boxId": box.box_id, "length": len(plain), "maxLength": box.max_length})
    return _gate_result(defects, False, None, {"boxesChecked": len(boxes)})

def _check_color_attrs(key: str, attrs: str, defects: list[dict]) -> None:
    for cm in COLOR_ATTR_RE.finditer(attrs):
        raw_val = next(val for val in cm.groups() if val is not None)
        if not VALID_HEX_COLOR_RE.match(raw_val.strip()):
            defects.append({"kind": "invalid_color_code", "key": key, "color": raw_val})

def _check_rich_text_entry(key: str, text: str, defects: list[dict]) -> None:
    stack: list[str] = []
    for match in HTML_TAG_RE.finditer(text):
        closing, tag_name, attrs = match.group(1), match.group(2).lower(), match.group(3)
        if not closing:
            _check_color_attrs(key, attrs, defects)
            if not attrs.rstrip().endswith("/") and tag_name not in SELF_CLOSING_TAGS:
                stack.append(tag_name)
        elif not stack or stack[-1] != tag_name:
            defects.append({"kind": "mismatched_closing_tag", "key": key, "tag": tag_name})
        else:
            stack.pop()
    for unclosed in stack:
        defects.append({"kind": "unclosed_tag", "key": key, "tag": unclosed})

def audit_rich_text(entries: dict[str, str], boxes: list[TextBoxSpec]) -> dict:
    """Sub-gate 2: Check rich-text HTML tag balance and hex color attributes."""
    items = list(entries.items())
    for box in boxes:
        if box.html and box.initial_text and box.initial_text not in entries:
            items.append((box.variable_name or f"box:{box.box_id}", box.initial_text))
    if not items:
        return _gate_result([], True, "no text entries to validate", {"entriesChecked": 0})
    defects: list[dict] = []
    for key, text in items:
        if "<" in text or ">" in text:
            _check_rich_text_entry(key, text, defects)
    return _gate_result(defects, False, None, {"entriesChecked": len(items)})

def _collect_font_coverage(fonts: dict[int, Typeface]) -> tuple[set[int], set[int]]:
    present_codes, ink_codes = set(), set()
    for face in fonts.values():
        present_codes.update(face.codes)
        ink_codes.update(face.inspected[0] if face.inspected is not None else face.recorded)
    return present_codes, ink_codes

def audit_glyph_coverage(dictionary: DictionaryAsset, fonts: dict[int, Typeface]) -> dict:
    """Sub-gate 3: Check literal tofu, missing glyph codepoints, and .notdef empty outlines with key reverse lookup."""
    stats = {"distinctCodepoints": len(dictionary.codepoint_counts), "fontFaces": len(fonts)}
    if not dictionary.entries:
        return _gate_result([], True, "empty dictionary", stats)
    defects: list[dict] = []
    for code in TOFU_CODES:
        if code in dictionary.codepoint_to_keys:
            defects.append({"kind": "literal_tofu_character", "codepoint": f"U+{code:04X}", "occurrences": dictionary.codepoint_counts[code], "keys": dictionary.codepoint_to_keys[code]})
    if not fonts:
        return _gate_result(defects, True, "no font faces supplied; skipped font table and .notdef outline checks", stats)
    present_codes, ink_codes = _collect_font_coverage(fonts)
    for code in sorted(dictionary.codepoint_counts):
        if spacing(code) or code in TOFU_CODES:
            continue
        if code not in present_codes:
            defects.append({"kind": "missing_glyph_codepoint", "codepoint": f"U+{code:04X}", "occurrences": dictionary.codepoint_counts[code], "keys": dictionary.codepoint_to_keys[code]})
        elif code not in ink_codes:
            defects.append({"kind": "notdef_empty_glyph_outline", "codepoint": f"U+{code:04X}", "occurrences": dictionary.codepoint_counts[code], "keys": dictionary.codepoint_to_keys[code]})
    return _gate_result(defects, False, None, stats)

def _classify_scripts(entries: dict[str, str]) -> dict[str, int]:
    counts = Counter({"cjkHan": 0, "hangul": 0, "latin": 0, "digits": 0, "other": 0})
    for text in entries.values():
        for ch in PROTECTED_STRIP_RE.sub("", text):
            code = ord(ch)
            if 0x4E00 <= code <= 0x9FFF:
                counts["cjkHan"] += 1
            elif HANGUL.match(ch):
                counts["hangul"] += 1
            elif ch.isascii() and ch.isalpha():
                counts["latin"] += 1
            elif ch.isascii() and ch.isdigit():
                counts["digits"] += 1
            elif not ch.isspace():
                counts["other"] += 1
    return dict(counts)

def audit_locale_and_width(dictionary: DictionaryAsset, action_uses: Counter | None = None) -> dict:
    """Sub-gate 4: Check per-script locale coverage, Hangul residue, and fullwidth/halfwidth misuse."""
    if not dictionary.entries:
        return _gate_result([], True, "empty dictionary", {"entriesChecked": 0})
    defects: list[dict] = []
    for key, text in dictionary.entries.items():
        if HANGUL.search(text):
            defects.append({"kind": "residual_source_script", "key": key})
        if FW_MISUSE_RE.search(text):
            defects.append({"kind": "fullwidth_ascii_or_placeholder_misuse", "key": key})
        cleaned = PROTECTED_STRIP_RE.sub("", text)
        if HW_CJK_PUNCT_RE.search(cleaned) or any(l in cleaned and r in cleaned for l, r in MISMATCHED_PAIRS):
            defects.append({"kind": "halfwidth_cjk_punctuation_mismatch", "key": key})
    stats = {"entriesChecked": len(dictionary.entries), "scriptCodepoints": _classify_scripts(dictionary.entries)}
    if action_uses:
        ui_keys = {k for k in action_uses if k.startswith("UiAs.")}
        covered = len(ui_keys & dictionary.entries.keys())
        stats.update({"uiKeysReferenced": len(ui_keys), "uiKeysCovered": covered, "uiCoverageRatio": round(covered / len(ui_keys), 4) if ui_keys else 1.0})
    return _gate_result(defects, False, None, stats)

def _gate_result(defects: list[dict], skipped: bool, skip_reason: str | None, stats: dict) -> dict:
    return {"passed": not defects, "skipped": skipped, "skipReason": skip_reason, "defectCount": len(defects), "defects": defects, "stats": stats}

def _asset_swf_summary(asset: SwfAsset) -> dict:
    return {"source": asset.source, "sha256": asset.sha256, "format": asset.format, "textBoxCount": len(asset.text_boxes), "fontCount": len(asset.fonts), "faces": [f.summary() for f in asset.fonts.values()], "expectedSha256Verified": asset.expected_sha256_verified}

def run_l156_audit(
    dictionary_source: Path | str | bytes | Mapping[str, str], ui_swf_source: Path | str | bytes | None = None,
    font_swf_sources: list[Path | str | bytes] | None = None, text_boxes: list[TextBoxSpec] | None = None,
    expected_dictionary_sha256: str | None = None, expected_ui_swf_sha256: str | None = None,
    expected_font_swf_sha256s: list[str | None] | None = None,
) -> dict:
    """Unified L156 audit gate orchestrator returning a structured JSON-serializable report."""
    dictionary = load_dictionary(dictionary_source, expected_dictionary_sha256)
    points = set(dictionary.codepoint_counts.keys())
    ui_swf = load_swf(ui_swf_source, points, expected_ui_swf_sha256) if ui_swf_source is not None else None
    exp_fonts = list(expected_font_swf_sha256s or [])
    font_assets = [load_swf(src, points, exp_fonts[i] if i < len(exp_fonts) else None) for i, src in enumerate(font_swf_sources or [])]
    all_fonts = dict(ui_swf.fonts) if ui_swf else {}
    for asset in font_assets:
        all_fonts.update(asset.fonts)
    all_boxes = (list(ui_swf.text_boxes) if ui_swf else []) + list(text_boxes or [])
    gates = {
        "textOverflow": audit_text_overflow(all_boxes, dictionary.entries, all_fonts),
        "richText": audit_rich_text(dictionary.entries, all_boxes),
        "glyphCoverage": audit_glyph_coverage(dictionary, all_fonts),
        "localeAndWidth": audit_locale_and_width(dictionary, ui_swf.action_uses if ui_swf else None),
    }
    kind_counts = Counter(d["kind"] for g in gates.values() for d in g["defects"])
    return {
        "passed": all(g["passed"] for g in gates.values()),
        "assets": {
            "dictionary": {"source": dictionary.source, "sha256": dictionary.sha256, "entries": len(dictionary.entries), "expectedSha256Verified": dictionary.expected_sha256_verified},
            "uiSwf": _asset_swf_summary(ui_swf) if ui_swf else None,
            "fontSwfs": [_asset_swf_summary(a) for a in font_assets],
        },
        "gates": gates,
        "summary": {
            "totalDefects": sum(g["defectCount"] for g in gates.values()),
            "defectsByGate": {name: g["defectCount"] for name, g in gates.items()},
            "defectsByKind": dict(sorted(kind_counts.items())),
            "skippedGates": [name for name, g in gates.items() if g["skipped"]],
        },
    }

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="L156 read-only UI overflow, rich-text, glyph, and locale audit gate")
    for flag, kw in (
        ("--dictionary", {"required": True, "type": Path}), ("--expected-dictionary-sha256", {"default": None}),
        ("--ui-swf", {"type": Path, "default": None}), ("--expected-ui-swf-sha256", {"default": None}),
        ("--font-swf", {"action": "append", "type": Path, "default": []}), ("--expected-font-swf-sha256", {"action": "append", "default": []}),
        ("--output", {"type": Path, "default": None}),
    ):
        p.add_argument(flag, **kw)
    return p

def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = run_l156_audit(args.dictionary, args.ui_swf, args.font_swf, None, args.expected_dictionary_sha256, args.expected_ui_swf_sha256, args.expected_font_swf_sha256)
    rendered = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2)
    if args.output is not None:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)
    return 0 if report["passed"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
