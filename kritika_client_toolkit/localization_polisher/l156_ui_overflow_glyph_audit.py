# 【模块职责】L156 规范主入口：提供分语种覆盖率、全半角错位检测与统一 UI 溢出/富文本/字库/语种门禁编排。
# 【上游入口与下游输出】接收词条映射/词库文件与 UI/字库 SWF，委托 pr64/pr68/pr70/pr72 高精度检测器输出结构化 JSON 与 0/1 退出码。
# 【线程模型与不变量】无全局可变状态、纯只读计算，天然满足 200 路并发零冲突；空语种桶覆盖率固定返回 100.0 防除零。
# 【安全修改指南（供人类与轻量 AI 阅读）】保持单文件<=450行/单函数<=50行/嵌套<=3层；改动后须运行 tests/test_l156_*.py 全绿。

from collections import Counter
from collections.abc import Collection, Iterable, Mapping
import json
from pathlib import Path
import re
import unicodedata

from . import (
    l156_ui_overflow_glyph_audit_pr64 as _pr64,
    l156_ui_overflow_glyph_audit_pr68 as _pr68,
    l156_ui_overflow_glyph_audit_pr70 as _pr70,
    l156_ui_overflow_glyph_audit_pr72 as _pr72,
)
from .outlines import spacing
from .polish import entry

TextBoxSpec = _pr68.TextBoxSpec
load_dictionary = _pr68.load_dictionary
load_swf = _pr68.load_swf

BUCKETS = ("chinese", "korean", "english_ascii", "punctuation")

_RICH_TEXT_TAG = re.compile(r"<[^>]+>")
_ESCAPED_WHITESPACE = re.compile(r"\\[nrt]")
_SENTENCE_SPLIT = re.compile(r"[\r\n]+")

_FULLWIDTH_ALNUM_OR_OP = re.compile(
    r"[+\-%0-9A-Za-z]*"
    r"[\uFF10-\uFF19\uFF21-\uFF3A\uFF41-\uFF5A\uFF0B\uFF0D\uFF05\uFF1D\uFF0F\uFF0A\uFF0E]"
    r"[+\-%0-9A-Za-z\uFF10-\uFF19\uFF21-\uFF3A\uFF41-\uFF5A\uFF0B\uFF0D\uFF05\uFF1D\uFF0F\uFF0A\uFF0E]*"
)

_MIXED_QUOTE_PATTERNS = (
    re.compile(r'\u201c[^\u201c\u201d"]*"'),
    re.compile(r'"[^\u201c\u201d"]*\u201d'),
    re.compile(r"\u2018[^\u2018\u2019']*'"),
    re.compile(r"'[^\u2018\u2019']*\u2019"),
)

_FULLWIDTH_CJK_PUNCT = re.compile(r"[\u3001\u3002\u300A\u300B\u3010\u3011\uFF01\uFF08\uFF09\uFF0C\uFF1A\uFF1B\uFF1F]")
_CJK_ADJACENT_HALFWIDTH_PUNCT = re.compile(
    r"(?:[\u3400-\u4DBF\u4E00-\u9FFF][,;:!?.]|[,;:!?.][\u3400-\u4DBF\u4E00-\u9FFF])"
)

_OPEN_BRACKETS = {
    "(": ("paren", "half"), "\uFF08": ("paren", "full"),
    "[": ("square", "half"), "\u3010": ("square", "full"), "\uFF3B": ("square", "full"),
    "{": ("curly", "half"), "\uFF5B": ("curly", "full"),
    "<": ("angle", "half"), "\u300A": ("angle", "full"), "\u3008": ("angle", "full"),
}

_CLOSE_BRACKETS = {
    ")": ("paren", "half"), "\uFF09": ("paren", "full"),
    "]": ("square", "half"), "\u3011": ("square", "full"), "\uFF3D": ("square", "full"),
    "}": ("curly", "half"), "\uFF5D": ("curly", "full"),
    ">": ("angle", "half"), "\u300B": ("angle", "full"), "\u3009": ("angle", "full"),
}


def strip_rich_text(text: str) -> str:
    """剥离富文本标签并将字面转义空白规整为空格。"""
    return _ESCAPED_WHITESPACE.sub(" ", _RICH_TEXT_TAG.sub("", text))


def _is_chinese_codepoint(cp: int) -> bool:
    return 0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF or 0xF900 <= cp <= 0xFAFF or 0x20000 <= cp < 0x32400


def _is_korean_codepoint(cp: int) -> bool:
    return 0xAC00 <= cp <= 0xD7A3 or 0x1100 <= cp <= 0x11FF or 0x3130 <= cp <= 0x318F or 0xA960 <= cp <= 0xA97F or 0xD7B0 <= cp <= 0xD7FF


def _is_english_ascii_alnum(cp: int) -> bool:
    return 0x30 <= cp <= 0x39 or 0x41 <= cp <= 0x5A or 0x61 <= cp <= 0x7A


def _is_fullwidth_alnum(cp: int) -> bool:
    return 0xFF10 <= cp <= 0xFF19 or 0xFF21 <= cp <= 0xFF3A or 0xFF41 <= cp <= 0xFF5A


def _is_punctuation_codepoint(cp: int) -> bool:
    if 0x21 <= cp <= 0x7E and not _is_english_ascii_alnum(cp):
        return True
    if 0x3001 <= cp <= 0x303F:
        return True
    if 0xFF01 <= cp <= 0xFF60 and not _is_fullwidth_alnum(cp):
        return True
    if 0xFE10 <= cp <= 0xFE6F:
        return True
    return unicodedata.category(chr(cp)).startswith("P")


def classify_codepoint(codepoint: int) -> str | None:
    """将可见码点归类至 chinese / korean / english_ascii / punctuation。"""
    if spacing(codepoint):
        return None
    if _is_chinese_codepoint(codepoint):
        return "chinese"
    if _is_korean_codepoint(codepoint):
        return "korean"
    if _is_english_ascii_alnum(codepoint):
        return "english_ascii"
    if _is_punctuation_codepoint(codepoint):
        return "punctuation"
    return None


def _normalize_entries(entries: Mapping[str, str] | Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    if isinstance(entries, Mapping):
        return list(entries.items())
    return list(entries)


def _normalize_glyph_set(available_glyphs: Collection[int | str]) -> set[int]:
    result: set[int] = set()
    for item in available_glyphs:
        if isinstance(item, str):
            if len(item) != 1:
                raise ValueError("Glyph character must have length 1")
            result.add(ord(item))
        else:
            result.add(int(item))
    return result


def _build_bucket_stats(required: set[int], present: set[int]) -> dict[str, object]:
    total = len(required)
    covered = required & present
    missing = sorted(required - present)
    coverage_percent = 100.0 if total == 0 else round(len(covered) * 100.0 / total, 2)
    return {
        "total_unique_codepoints": total,
        "covered_glyph_count": len(covered),
        "missing_count": len(missing),
        "missing_codepoints": [f"U+{cp:04X}" for cp in missing],
        "missing_chars": [chr(cp) for cp in missing],
        "coverage_percent": coverage_percent,
    }


def compute_charset_coverage(
    entries: Mapping[str, str] | Iterable[tuple[str, str]],
    available_glyphs: Collection[int | str],
) -> dict[str, object]:
    """按中/韩/英/标点四个语种分桶计算可见字符覆盖率，并定位缺字词条键。"""
    present = _normalize_glyph_set(available_glyphs)
    bucket_points: dict[str, set[int]] = {name: set() for name in BUCKETS}
    missing_by_key: dict[str, list[str]] = {}

    for key, raw_text in _normalize_entries(entries):
        cleaned = strip_rich_text(raw_text)
        key_missing: set[int] = set()
        for ch in cleaned:
            cp = ord(ch)
            bucket = classify_codepoint(cp)
            if bucket is None:
                continue
            bucket_points[bucket].add(cp)
            if cp not in present:
                key_missing.add(cp)
        if key_missing:
            missing_by_key[key] = [f"U+{cp:04X}" for cp in sorted(key_missing)]

    buckets = {name: _build_bucket_stats(bucket_points[name], present) for name in BUCKETS}
    all_required = set().union(*bucket_points.values())
    return {
        "buckets": buckets,
        "overall": _build_bucket_stats(all_required, present),
        "missing_by_key": missing_by_key,
    }


def _make_finding(key: str, defect_type: str, snippet: str, message: str) -> dict[str, str]:
    return {"key": key, "defect_type": defect_type, "snippet": snippet, "message": message}


def _check_fullwidth_alnum_or_op(key: str, text: str) -> list[dict[str, str]]:
    return [
        _make_finding(key, "fullwidth_alnum_or_operator", m.group(0), "数值或属性模板中混入全角数字、字母或算术符号")
        for m in _FULLWIDTH_ALNUM_OR_OP.finditer(text)
    ]


def _check_mixed_brackets(key: str, text: str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    stack: list[tuple[str, str, int]] = []
    for idx, ch in enumerate(text):
        if ch in _OPEN_BRACKETS:
            family, width = _OPEN_BRACKETS[ch]
            stack.append((family, width, idx))
            continue
        if ch not in _CLOSE_BRACKETS:
            continue
        family, width = _CLOSE_BRACKETS[ch]
        for pos in range(len(stack) - 1, -1, -1):
            open_family, open_width, open_idx = stack[pos]
            if open_family != family:
                continue
            stack.pop(pos)
            if open_width != width:
                findings.append(
                    _make_finding(
                        key,
                        "mixed_width_bracket_or_quote",
                        text[open_idx:idx + 1],
                        "全角与半角括号成对错配",
                    )
                )
            break
    return findings


def _check_mixed_quotes(key: str, text: str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for pattern in _MIXED_QUOTE_PATTERNS:
        for match in pattern.finditer(text):
            findings.append(
                _make_finding(
                    key,
                    "mixed_width_bracket_or_quote",
                    match.group(0),
                    "全角与半角引号成对错配",
                )
            )
    return findings


def _check_mixed_cjk_punctuation(key: str, text: str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for line in _SENTENCE_SPLIT.split(text):
        if not _FULLWIDTH_CJK_PUNCT.search(line):
            continue
        for match in _CJK_ADJACENT_HALFWIDTH_PUNCT.finditer(line):
            findings.append(
                _make_finding(
                    key,
                    "mixed_cjk_halfwidth_punctuation",
                    match.group(0),
                    "半角标点紧贴中文字符且同句混用全角标点",
                )
            )
    return findings


def detect_fullwidth_anomalies(
    entries: Mapping[str, str] | Iterable[tuple[str, str]],
) -> list[dict[str, str]]:
    """检测词条中的全角数字/符号、全半角括号引号错配及中英文标点混用。"""
    findings: list[dict[str, str]] = []
    for key, raw_text in _normalize_entries(entries):
        cleaned = strip_rich_text(raw_text)
        findings.extend(_check_fullwidth_alnum_or_op(key, cleaned))
        findings.extend(_check_mixed_brackets(key, cleaned))
        findings.extend(_check_mixed_quotes(key, cleaned))
        findings.extend(_check_mixed_cjk_punctuation(key, cleaned))
    return findings


def parse_dictionary_rows(raw_lines: Iterable[bytes]) -> dict[str, str]:
    """解析 FontConfig 原始翻译行为词条键到文本的映射。"""
    parsed: dict[str, str] = {}
    for raw in raw_lines:
        key, text = entry(raw)
        if key in parsed:
            raise ValueError(f"Duplicate key: {key}")
        parsed[key] = text
    return parsed


def audit_entries(
    entries: Mapping[str, str] | Iterable[tuple[str, str]],
    available_glyphs: Collection[int | str],
) -> dict[str, object]:
    """执行分语种字符覆盖率统计与全角/半角错位联合审计。"""
    normalized = _normalize_entries(entries)
    coverage_report = compute_charset_coverage(normalized, available_glyphs)
    anomalies = detect_fullwidth_anomalies(normalized)
    return {
        "entry_count": len(normalized),
        "charset_coverage": coverage_report,
        "fullwidth_anomalies": anomalies,
        "anomaly_count": len(anomalies),
    }


def _to_fws_bytes(source: Path | str | bytes) -> bytes:
    raw = bytes(source) if isinstance(source, (bytes, bytearray, memoryview)) else Path(source).read_bytes()
    if raw[:3] != b"ZWS":
        return raw
    _, payload = _pr68._decompress_swf_payload(raw)
    return b"FWS" + raw[3:4] + (len(payload) + 8).to_bytes(4, "little") + payload


def _audit_overflow_gate(
    ui_swf: _pr68.SwfAsset | None, ui_fws: bytes | None, font_fws: tuple[bytes, ...],
    entries: dict[str, str], all_fonts: dict[int, object], extra_boxes: list[_pr68.TextBoxSpec],
) -> dict:
    ui_boxes = list(ui_swf.text_boxes) if ui_swf else []
    if not ui_boxes and not extra_boxes:
        return _pr68._gate_result([], True, "no text boxes supplied or found in UI SWF", {"boxesChecked": 0})
    defects: list[dict] = []
    stats: dict[str, object] = {"boxesChecked": len(ui_boxes) + len(extra_boxes)}
    if ui_fws is not None and ui_boxes:
        pr72_entries = [(*_pr68._resolve_box_text(b, entries), b.box_id) for b in ui_boxes]
        report = _pr72.audit_swf_textboxes(ui_fws, pr72_entries, font_swfs=font_fws)
        defects.extend({"kind": d.defect_type, "key": d.entry_key, **d.to_dict()} for d in report.defects)
        stats.update({"measuredCount": report.measured_count, "richtextMeasuredCount": report.richtext_measured_count})
    if extra_boxes:
        defects.extend(_pr68.audit_text_overflow(extra_boxes, entries, all_fonts)["defects"])
    for box in ui_boxes:
        key, text = _pr68._resolve_box_text(box, entries)
        plain = _pr68.HTML_TAG_RE.sub("", text).replace("\\n", "\n")
        if box.max_length > 0 and len(plain) > box.max_length:
            defects.append({"kind": "max_length_overflow", "key": key, "boxId": box.box_id, "length": len(plain), "maxLength": box.max_length})
    return _pr68._gate_result(defects, False, None, stats)


def _audit_richtext_gate(entries: dict[str, str], all_boxes: list[_pr68.TextBoxSpec], symbol_map: dict[int, str]) -> dict:
    key_symbols = {b.variable_name: symbol_map.get(b.box_id) for b in all_boxes if b.variable_name}
    items: list[tuple[str, str, str | None]] = [(k, v, key_symbols.get(k)) for k, v in entries.items()]
    for box in all_boxes:
        if box.html and box.initial_text and box.initial_text not in entries:
            items.append((box.variable_name or f"box:{box.box_id}", box.initial_text, symbol_map.get(box.box_id)))
    if not items:
        return _pr68._gate_result([], True, "no text entries to validate", {"entriesChecked": 0})
    report = _pr64.audit_richtext_entries(items)
    defects = [{"kind": d.error_type, **d.to_dict()} for d in report.defects]
    stats = {"entriesChecked": report.total_entries, "validEntries": report.valid_entries, "invalidEntries": report.invalid_entries, "defectCounts": report.defect_counts}
    return _pr68._gate_result(defects, False, None, stats)


def _audit_glyph_gate(dictionary: _pr68.DictionaryAsset, swf_pairs: list[tuple[_pr68.SwfAsset, bytes]], all_fonts: dict[int, object]) -> dict:
    stats: dict[str, object] = {"distinctCodepoints": len(dictionary.codepoint_counts), "fontFaces": len(all_fonts)}
    if not dictionary.entries:
        return _pr68._gate_result([], True, "empty dictionary", stats)
    defects: list[dict] = []
    for code in _pr68.TOFU_CODES:
        if code in dictionary.codepoint_to_keys:
            keys = dictionary.codepoint_to_keys[code]
            defects.append({"kind": "literal_tofu_character", "codepoint": f"U+{code:04X}", "occurrences": dictionary.codepoint_counts[code], "keys": keys, "affected_keys": keys})
    font_blobs = [raw for asset, raw in swf_pairs if asset.fonts]
    if not font_blobs:
        return _pr68._gate_result(defects, True, "no font faces supplied; skipped font table and .notdef outline checks", stats)
    for raw in font_blobs:
        res = _pr70.audit_swf_bytes(raw, dictionary.entries)
        for face in res["faces"]:
            defects.extend({"kind": row["status"], "keys": row["affected_keys"], **row} for row in face["defects"])
    return _pr68._gate_result(defects, False, None, stats)


def _audit_locale_gate(dictionary: _pr68.DictionaryAsset, all_fonts: dict[int, object], action_uses: Counter | None) -> dict:
    if not dictionary.entries:
        return _pr68._gate_result([], True, "empty dictionary", {"entriesChecked": 0})
    _, ink_codes = _pr68._collect_font_coverage(all_fonts)
    coverage = compute_charset_coverage(dictionary.entries, ink_codes)
    defects = [{"kind": f["defect_type"], **f} for f in detect_fullwidth_anomalies(dictionary.entries)]
    for key, text in dictionary.entries.items():
        if any(_is_korean_codepoint(ord(ch)) for ch in strip_rich_text(text)):
            defects.append({"kind": "residual_source_script", "key": key, "defect_type": "residual_source_script", "message": "译文中残留韩文源语种字符"})
    stats: dict[str, object] = {"entriesChecked": len(dictionary.entries), "charsetCoverage": coverage}
    if action_uses:
        ui_keys = {k for k in action_uses if k.startswith("UiAs.")}
        covered = len(ui_keys & dictionary.entries.keys())
        ratio = round(covered / len(ui_keys), 4) if ui_keys else 1.0
        stats.update({"uiKeysReferenced": len(ui_keys), "uiKeysCovered": covered, "uiCoverageRatio": ratio})
    return _pr68._gate_result(defects, False, None, stats)


def run_l156_audit(
    dictionary_source: Path | str | bytes | Mapping[str, str], ui_swf_source: Path | str | bytes | None = None,
    font_swf_sources: list[Path | str | bytes] | None = None, text_boxes: list[_pr68.TextBoxSpec] | None = None,
    expected_dictionary_sha256: str | None = None, expected_ui_swf_sha256: str | None = None,
    expected_font_swf_sha256s: list[str | None] | None = None,
) -> dict:
    """L156 规范统一门禁编排器，委托 pr64/pr70/pr72 与本模块执行全量只读审计。"""
    dictionary = load_dictionary(dictionary_source, expected_dictionary_sha256)
    points = set(dictionary.codepoint_counts.keys())
    ui_swf = load_swf(ui_swf_source, points, expected_ui_swf_sha256) if ui_swf_source is not None else None
    ui_fws = _to_fws_bytes(ui_swf_source) if ui_swf_source is not None else None
    exp_fonts = list(expected_font_swf_sha256s or [])
    font_pairs = [
        (load_swf(src, points, exp_fonts[i] if i < len(exp_fonts) else None), _to_fws_bytes(src))
        for i, src in enumerate(font_swf_sources or [])
    ]
    all_fonts = dict(ui_swf.fonts) if ui_swf else {}
    for asset, _ in font_pairs:
        all_fonts.update(asset.fonts)
    swf_pairs = ([(ui_swf, ui_fws)] if ui_swf and ui_fws is not None else []) + font_pairs
    symbol_map = _pr72.inspect_swf_layout(ui_fws).exports if ui_fws is not None else {}
    all_boxes = (list(ui_swf.text_boxes) if ui_swf else []) + list(text_boxes or [])
    gates = {
        "textOverflow": _audit_overflow_gate(ui_swf, ui_fws, tuple(raw for _, raw in font_pairs), dictionary.entries, all_fonts, list(text_boxes or [])),
        "richText": _audit_richtext_gate(dictionary.entries, all_boxes, symbol_map),
        "glyphCoverage": _audit_glyph_gate(dictionary, swf_pairs, all_fonts),
        "localeAndWidth": _audit_locale_gate(dictionary, all_fonts, ui_swf.action_uses if ui_swf else None),
    }
    kind_counts = Counter(d["kind"] for g in gates.values() for d in g["defects"])
    return {
        "passed": all(g["passed"] for g in gates.values()),
        "assets": {
            "dictionary": {"source": dictionary.source, "sha256": dictionary.sha256, "entries": len(dictionary.entries), "expectedSha256Verified": dictionary.expected_sha256_verified},
            "uiSwf": _pr68._asset_swf_summary(ui_swf) if ui_swf else None,
            "fontSwfs": [_pr68._asset_swf_summary(asset) for asset, _ in font_pairs],
        },
        "gates": gates,
        "summary": {
            "totalDefects": sum(g["defectCount"] for g in gates.values()),
            "defectsByGate": {name: g["defectCount"] for name, g in gates.items()},
            "defectsByKind": dict(sorted(kind_counts.items())),
            "skippedGates": [name for name, g in gates.items() if g["skipped"]],
        },
    }


def main(argv: list[str] | None = None) -> int:
    args = _pr68.build_parser().parse_args(argv)
    report = run_l156_audit(args.dictionary, args.ui_swf, args.font_swf, None, args.expected_dictionary_sha256, args.expected_ui_swf_sha256, args.expected_font_swf_sha256)
    rendered = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2)
    if args.output is not None:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
