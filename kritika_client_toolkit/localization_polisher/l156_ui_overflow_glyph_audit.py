# 【模块职责】只读解析 SWF 文本框边界、导出符号与字体布局度量，执行像素级超宽、折行顶爆与省略号遮盖关键数值审计。
# 【上游入口与下游输出】接收 UI/字体 SWF 字节流与待测词条，输出含词条键、SWF 符号名与像素预算的结构化告警，不改任何原资产。
# 【线程模型与不变量】无全局可变状态、单次只读解析；缺 HasLayout 字体必须显式告警，富文本仅剥离标签不跳过测量。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅做静态排版核验，严禁修改 Scaleform 布局尺寸或既有模块；改动后运行 tests/test_l156_*.py。

from dataclasses import dataclass, field
import html
import re
from struct import unpack

from .movie import Cursor, movie
from .outlines import Bits

TWIPS_PER_PX = 20.0
EM_DEFINE_FONT2 = 1024.0
EM_DEFINE_FONT3 = 20480.0
EPSILON_PX = 1e-6
MAX_FRAGMENT_CHARS = 64

BR_TAG_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
PARA_CLOSE_RE = re.compile(r"</p\s*>\s*<p(?:\s+[^<>]*)?>", re.IGNORECASE)
RICH_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9]*(?:\s+[^<>]*)?/?>")
WORD_TOKEN_RE = re.compile(r"\s+|[A-Za-z0-9_+.\-±×%/:]+|.")
CRITICAL_VALUE_RE = re.compile(
    r"(?:[+\-±×xX]\s*\d+(?:\.\d+)?%?|\d+(?:\.\d+)?\s*%|\d+(?:\.\d+)?\s*[xX×倍级层秒]|\d+)"
)


@dataclass(frozen=True)
class FontMetrics:
    character_id: int
    name: str
    tag: int
    has_layout: bool
    ascent: int = 0
    descent: int = 0
    leading: int = 0
    advances: dict[int, int] = field(default_factory=dict)
    kerning: dict[tuple[int, int], int] = field(default_factory=dict)

    @property
    def em_square(self) -> float:
        return EM_DEFINE_FONT3 if self.tag == 75 else EM_DEFINE_FONT2

    def scale(self, font_height_px: float) -> float:
        return font_height_px / self.em_square

    def line_height_px(self, font_height_px: float, box_leading_px: float = 0.0) -> float:
        body = self.ascent + self.descent
        if body <= 0:
            return font_height_px + box_leading_px
        return (body + self.leading) * self.scale(font_height_px) + box_leading_px


@dataclass(frozen=True)
class EditTextBox:
    character_id: int
    width_px: float
    height_px: float
    font_id: int | None
    font_height_px: float
    multiline: bool
    word_wrap: bool
    variable_name: str
    initial_text: str = ""
    left_margin_px: float = 0.0
    right_margin_px: float = 0.0
    leading_px: float = 0.0

    @property
    def budget_width_px(self) -> float:
        return max(0.0, self.width_px - self.left_margin_px - self.right_margin_px)


@dataclass
class SwfLayoutCatalog:
    fonts: dict[int, FontMetrics] = field(default_factory=dict)
    textboxes: dict[int, EditTextBox] = field(default_factory=dict)
    exports: dict[int, str] = field(default_factory=dict)

    def symbol_for(self, character_id: int) -> str:
        return self.exports.get(character_id, f"character:{character_id}")

    def resolve_textbox(self, target: int | str) -> EditTextBox | None:
        if isinstance(target, int):
            return self.textboxes.get(target)
        by_symbol = next(
            (self.textboxes[c] for c, s in self.exports.items() if s == target and c in self.textboxes), None,
        )
        if by_symbol is not None:
            return by_symbol
        return next((b for b in self.textboxes.values() if b.variable_name == target), None)


@dataclass(frozen=True)
class OverflowDefect:
    defect_type: str
    severity: str
    entry_key: str
    swf_symbol: str
    actual_width_px: float
    actual_height_px: float
    budget_width_px: float
    budget_height_px: float
    masked_fragment: str
    detail: str

    def to_dict(self) -> dict:
        return {
            "defectType": self.defect_type, "severity": self.severity,
            "entryKey": self.entry_key, "swfSymbol": self.swf_symbol,
            "actualWidthPx": round(self.actual_width_px, 2), "actualHeightPx": round(self.actual_height_px, 2),
            "budgetWidthPx": round(self.budget_width_px, 2), "budgetHeightPx": round(self.budget_height_px, 2),
            "maskedFragment": self.masked_fragment, "detail": self.detail,
        }


@dataclass(frozen=True)
class AuditReport:
    measured_count: int
    richtext_measured_count: int
    richtext_skipped_count: int
    blank_skipped_count: int
    defects: tuple[OverflowDefect, ...]

    @property
    def defect_count(self) -> int:
        return len(self.defects)

    def to_dict(self) -> dict:
        return {
            "measuredCount": self.measured_count, "richtextMeasuredCount": self.richtext_measured_count,
            "richtextSkippedCount": self.richtext_skipped_count, "blankSkippedCount": self.blank_skipped_count,
            "defectCount": self.defect_count, "defects": [item.to_dict() for item in self.defects],
        }


def read_rect_px(cursor: Cursor) -> tuple[float, float]:
    if not cursor.remaining():
        raise ValueError("Missing SWF RECT")
    nbits = cursor.data[cursor.pos] >> 3
    reader = Bits(cursor.take((5 + 4 * nbits + 7) // 8))
    reader.take(5)
    xmin, xmax = reader.signed(nbits), reader.signed(nbits)
    ymin, ymax = reader.signed(nbits), reader.signed(nbits)
    if xmax < xmin or ymax < ymin:
        raise ValueError("Inverted SWF RECT bounds")
    return (xmax - xmin) / TWIPS_PER_PX, (ymax - ymin) / TWIPS_PER_PX


def parse_export_assets(payload: Cursor) -> dict[int, str]:
    mapping = {payload.number(2): payload.string() for _ in range(payload.number(2))}
    payload.finish()
    return mapping


def parse_edit_text(payload: Cursor) -> EditTextBox:
    character_id = payload.number(2)
    width_px, height_px = read_rect_px(payload)
    flags_hi, flags_lo = payload.number(1), payload.number(1)
    has_font = bool(flags_hi & 0x01)
    font_id = payload.number(2) if has_font else None
    if flags_lo & 0x80:
        payload.string()
    font_height_px = payload.number(2) / TWIPS_PER_PX if has_font else 0.0
    if flags_hi & 0x04:
        payload.take(4)
    if flags_hi & 0x02:
        payload.take(2)
    left_px, right_px, leading_px = 0.0, 0.0, 0.0
    if flags_lo & 0x20:
        payload.take(1)
        left_px, right_px = payload.number(2) / TWIPS_PER_PX, payload.number(2) / TWIPS_PER_PX
        payload.take(2)
        leading_px = unpack("<h", payload.take(2))[0] / TWIPS_PER_PX
    variable_name = payload.string()
    initial_text = payload.string() if (flags_hi & 0x80) else ""
    payload.finish()
    return EditTextBox(
        character_id, width_px, height_px, font_id, font_height_px,
        bool(flags_hi & 0x20), bool(flags_hi & 0x40), variable_name, initial_text,
        left_px, right_px, leading_px,
    )


def _parse_font_layout(payload: Cursor, codes: list[int], codesize: int) -> tuple:
    count = len(codes)
    ascent, descent, leading = unpack("<hhh", payload.take(6))
    advances = dict(zip(codes, unpack(f"<{count}h", payload.take(2 * count)), strict=True))
    for _ in range(count):
        if not payload.remaining():
            raise ValueError("Missing glyph bounds in DefineFont")
        payload.take((5 + 4 * (payload.data[payload.pos] >> 3) + 7) // 8)
    kerning = {
        (payload.number(codesize), payload.number(codesize)): unpack("<h", payload.take(2))[0]
        for _ in range(payload.number(2))
    }
    return ascent, descent, leading, advances, kerning


def parse_font_metrics(payload: Cursor, tag: int) -> FontMetrics:
    cid, flags = payload.number(2), payload.number(1)
    payload.take(1)
    name = payload.take(payload.number(1)).rstrip(b"\0").decode("utf-8")
    count = payload.number(2)
    width = 4 if flags & 8 else 2
    codesize = 2 if flags & 4 else 1
    has_layout = bool(flags & 128)
    if not count:
        if has_layout and payload.remaining():
            ascent, descent, leading = unpack("<hhh", payload.take(6))
            payload.take(payload.number(2) * (2 * codesize + 2))
            payload.finish()
            return FontMetrics(cid, name, tag, True, ascent, descent, leading)
        payload.finish()
        return FontMetrics(cid, name, tag, False)
    start = payload.pos
    offsets = [payload.number(width) for _ in range(count + 1)]
    if offsets[0] != payload.pos - start or offsets != sorted(offsets):
        raise ValueError("Invalid glyph shape directory")
    payload.take(offsets[-1] - offsets[0])
    codes = [payload.number(codesize) for _ in range(count)]
    if not has_layout:
        payload.finish()
        return FontMetrics(cid, name, tag, False)
    layout = _parse_font_layout(payload, codes, codesize)
    payload.finish()
    return FontMetrics(cid, name, tag, True, *layout)


def _dispatch_layout_tag(tag: int, payload: Cursor, catalog: SwfLayoutCatalog, depth: int) -> None:
    if tag == 39:
        payload.take(4)
        _visit_layout_tags(payload, catalog, depth + 1)
    if tag == 37:
        box = parse_edit_text(payload)
        catalog.textboxes[box.character_id] = box
    if tag == 56:
        catalog.exports.update(parse_export_assets(payload))
    if tag in (48, 75):
        face = parse_font_metrics(payload, tag)
        catalog.fonts[face.character_id] = face


def _visit_layout_tags(cursor: Cursor, catalog: SwfLayoutCatalog, depth: int) -> None:
    if depth > 32:
        raise ValueError("Sprite nesting too deep")
    while cursor.remaining():
        head = cursor.number(2)
        tag, size = head >> 6, head & 63
        if size == 63:
            size = cursor.number(4)
        payload = Cursor(cursor.take(size))
        if tag == 0:
            payload.finish()
            cursor.finish()
            return
        _dispatch_layout_tag(tag, payload, catalog, depth)
    raise ValueError("Missing SWF End tag")


def inspect_swf_layout(raw: bytes) -> SwfLayoutCatalog:
    catalog = SwfLayoutCatalog()
    _visit_layout_tags(movie(raw), catalog, 0)
    return catalog


def normalize_rich_text(text: str) -> tuple[str, bool]:
    had_markup = bool(RICH_TAG_RE.search(text) or "\\n" in text or "\n" in text)
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\\n", "\n")
    normalized = BR_TAG_RE.sub("\n", PARA_CLOSE_RE.sub("\n", normalized))
    return html.unescape(RICH_TAG_RE.sub("", normalized)), had_markup


def measure_text_px(text: str, font: FontMetrics, font_height_px: float) -> float:
    scale = font.scale(font_height_px)
    total, prev_code = 0.0, None
    for ch in text:
        code = ord(ch)
        if prev_code is not None:
            total += font.kerning.get((prev_code, code), 0) * scale
        total += font.advances.get(code, 0) * scale
        prev_code = code
    return total


def _ellipsis_width_px(font: FontMetrics, font_height_px: float) -> float:
    if 0x2026 in font.advances:
        return font.advances[0x2026] * font.scale(font_height_px)
    if ord(".") in font.advances:
        return 3.0 * font.advances[ord(".")] * font.scale(font_height_px)
    return 0.0


def find_clipped_suffix(line: str, budget_px: float, font: FontMetrics, font_height_px: float, ellipsis: bool) -> str:
    limit_px = budget_px - _ellipsis_width_px(font, font_height_px) if ellipsis else budget_px
    if limit_px <= 0.0:
        return line
    scale, acc, prev_code = font.scale(font_height_px), 0.0, None
    for idx, ch in enumerate(line):
        code = ord(ch)
        step = font.advances.get(code, 0) * scale
        if prev_code is not None:
            step += font.kerning.get((prev_code, code), 0) * scale
        if acc + step > limit_px + EPSILON_PX:
            return line[idx:]
        acc, prev_code = acc + step, code
    return ""


def _split_long_token(token: str, budget_px: float, font: FontMetrics, font_height_px: float) -> list[str]:
    pieces, current = [], ""
    for ch in token:
        if current and measure_text_px(current + ch, font, font_height_px) > budget_px + EPSILON_PX:
            pieces.append(current)
            current = ch
        else:
            current += ch
    if current:
        pieces.append(current)
    return pieces


def wrap_paragraph(paragraph: str, budget_px: float, font: FontMetrics, font_height_px: float) -> list[str]:
    if not paragraph:
        return [""]
    lines: list[str] = []
    current = ""
    for token in WORD_TOKEN_RE.findall(paragraph):
        if measure_text_px(current + token, font, font_height_px) <= budget_px + EPSILON_PX:
            current += token
            continue
        if current:
            lines.append(current.rstrip())
            current = ""
        if token.isspace():
            continue
        if measure_text_px(token, font, font_height_px) <= budget_px + EPSILON_PX:
            current = token
            continue
        pieces = _split_long_token(token, budget_px, font, font_height_px)
        lines.extend(pieces[:-1])
        current = pieces[-1]
    if current or not lines:
        lines.append(current)
    return lines


def _summarize_fragment(fragment: str) -> str:
    clean = " ".join(fragment.split())
    return clean[: MAX_FRAGMENT_CHARS - 3] + "..." if len(clean) > MAX_FRAGMENT_CHARS else clean


def _build_overflow_defects(
    entry_key: str, swf_symbol: str, box: EditTextBox, font: FontMetrics,
    lines: list[str], widths: list[float], max_w: float, actual_h: float, v_clipped: str, ellipsis: bool,
) -> list[OverflowDefect]:
    defects: list[OverflowDefect] = []
    h_parts = [
        find_clipped_suffix(line, box.budget_width_px, font, box.font_height_px, ellipsis)
        for line, w in zip(lines, widths, strict=True) if w > box.budget_width_px + EPSILON_PX
    ]
    if max_w > box.budget_width_px + EPSILON_PX:
        h_summary = _summarize_fragment(" / ".join(p for p in h_parts if p))
        defects.append(OverflowDefect(
            "horizontal_overflow", "medium", entry_key, swf_symbol, max_w, actual_h,
            box.budget_width_px, box.height_px, h_summary, f"水平超宽：{max_w:.1f}px > 预算 {box.budget_width_px:.1f}px",
        ))
    if v_clipped:
        defects.append(OverflowDefect(
            "vertical_overflow", "medium", entry_key, swf_symbol, max_w, actual_h, box.budget_width_px,
            box.height_px, _summarize_fragment(v_clipped), f"垂直折行顶爆：{actual_h:.1f}px > 预算 {box.height_px:.1f}px",
        ))
    combined = " ".join(part for part in [*h_parts, v_clipped] if part)
    if combined and CRITICAL_VALUE_RE.search(combined):
        frag = _summarize_fragment(combined)
        defects.append(OverflowDefect(
            "ellipsis_masks_critical_value", "high", entry_key, swf_symbol, max_w, actual_h,
            box.budget_width_px, box.height_px, frag, f"省略号遮盖关键数值：被截断片段含数值「{frag}」",
        ))
    return defects


def _missing_layout_reason(visible: str, box: EditTextBox, font: FontMetrics | None) -> str:
    if font is None or not font.has_layout or box.font_height_px <= 0.0:
        return f"font_id={box.font_id} 未携带 HasLayout 度量或字号无效"
    missing = [ch for ch in visible if ch != "\n" and ord(ch) not in font.advances]
    return f"缺少字形 advance: {''.join(dict.fromkeys(missing))[:12]}" if missing else ""


def audit_entry(
    entry_key: str, text: str, box: EditTextBox, font: FontMetrics | None, swf_symbol: str, ellipsis: bool = True,
) -> list[OverflowDefect]:
    visible, _ = normalize_rich_text(text)
    if not visible.strip():
        return []
    reason = _missing_layout_reason(visible, box, font)
    if reason:
        return [OverflowDefect(
            "missing_font_layout_metrics", "high", entry_key, swf_symbol, 0.0, 0.0,
            box.budget_width_px, box.height_px, reason, f"缺少字体布局度量：{reason}",
        )]
    assert font is not None
    paragraphs = visible.split("\n")
    lines = paragraphs
    if box.multiline and box.word_wrap:
        lines = [ln for p in paragraphs for ln in wrap_paragraph(p, box.budget_width_px, font, box.font_height_px)]
    line_h = font.line_height_px(box.font_height_px, box.leading_px)
    widths = [measure_text_px(line, font, box.font_height_px) for line in lines]
    actual_h = len(lines) * line_h
    v_clipped = ""
    if actual_h > box.height_px + EPSILON_PX:
        visible_lines = max(0, int((box.height_px + EPSILON_PX) // line_h)) if line_h > 0 else 0
        v_clipped = "\n".join(lines[visible_lines:])
    return _build_overflow_defects(
        entry_key, swf_symbol, box, font, lines, widths, max(widths, default=0.0), actual_h, v_clipped, ellipsis,
    )


def _resolve_font(box: EditTextBox, catalog: SwfLayoutCatalog, external: list[FontMetrics]) -> FontMetrics | None:
    local = catalog.fonts.get(box.font_id) if box.font_id is not None else None
    if local is not None and local.has_layout:
        return local
    if local is not None:
        matched = next((e for e in external if e.name == local.name and e.has_layout), None)
        if matched is not None:
            return matched
    return next((e for e in external if e.character_id == box.font_id and e.has_layout), local)


def audit_swf_textboxes(
    swf_bytes: bytes, entries: list[tuple[str, str, int | str]], font_swfs: tuple[bytes, ...] = (),
    ellipsis: bool = True,
) -> AuditReport:
    catalog = inspect_swf_layout(swf_bytes)
    external_fonts = [f for raw in font_swfs for f in inspect_swf_layout(raw).fonts.values()]
    measured, richtext_measured, blank_skipped = 0, 0, 0
    defects: list[OverflowDefect] = []
    for entry_key, text, target in entries:
        visible, had_markup = normalize_rich_text(text)
        if not visible.strip():
            blank_skipped += 1
            continue
        box = catalog.resolve_textbox(target)
        if box is None:
            raise KeyError(f"Textbox target not found in SWF: {target}")
        measured, richtext_measured = measured + 1, richtext_measured + int(had_markup)
        font = _resolve_font(box, catalog, external_fonts)
        defects.extend(audit_entry(entry_key, text, box, font, catalog.symbol_for(box.character_id), ellipsis))
    return AuditReport(measured, richtext_measured, 0, blank_skipped, tuple(defects))
