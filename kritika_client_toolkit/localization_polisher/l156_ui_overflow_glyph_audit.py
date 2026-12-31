# 【模块职责】核算中/韩/英/标点分语种字符覆盖率，并检测全角半角异常混用与括号错配。
# 【上游入口与下游输出】接收词条映射或原始翻译行及字库有效轮廓码点集，输出纯数据审计报告，不修改资源文件。
# 【线程模型与不变量】无全局可变状态、纯只读计算，天然满足 200 路并发零冲突；空语种桶覆盖率固定返回 100.0 防除零。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改区间或正则后须运行 tests/test_l156_charset_fullwidth.py 确认正反例 0 误报。

from collections.abc import Collection, Iterable, Mapping
import re
import unicodedata

from collections import Counter
from .outlines import spacing
from .polish import entry
from .rich_text import RichTextAuditReport, RichTextDefect, RichTextParseResult, parse_richtext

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
    "(": ("paren", "half"),
    "\uFF08": ("paren", "full"),
    "[": ("square", "half"),
    "\u3010": ("square", "full"),
    "\uFF3B": ("square", "full"),
    "{": ("curly", "half"),
    "\uFF5B": ("curly", "full"),
    "<": ("angle", "half"),
    "\u300A": ("angle", "full"),
    "\u3008": ("angle", "full"),
}

_CLOSE_BRACKETS = {
    ")": ("paren", "half"),
    "\uFF09": ("paren", "full"),
    "]": ("square", "half"),
    "\u3011": ("square", "full"),
    "\uFF3D": ("square", "full"),
    "}": ("curly", "half"),
    "\uFF5D": ("curly", "full"),
    ">": ("angle", "half"),
    "\u300B": ("angle", "full"),
    "\u3009": ("angle", "full"),
}


def strip_rich_text(text: str) -> str:
    """剥离富文本标签并将字面转义空白规整为空格。"""
    without_tags = _RICH_TEXT_TAG.sub("", text)
    return _ESCAPED_WHITESPACE.sub(" ", without_tags)


def _is_chinese_codepoint(cp: int) -> bool:
    return (
        0x4E00 <= cp <= 0x9FFF
        or 0x3400 <= cp <= 0x4DBF
        or 0xF900 <= cp <= 0xFAFF
        or 0x20000 <= cp < 0x32400
    )


def _is_korean_codepoint(cp: int) -> bool:
    return (
        0xAC00 <= cp <= 0xD7A3
        or 0x1100 <= cp <= 0x11FF
        or 0x3130 <= cp <= 0x318F
        or 0xA960 <= cp <= 0xA97F
        or 0xD7B0 <= cp <= 0xD7FF
    )


def _is_english_ascii_alnum(cp: int) -> bool:
    return (
        0x30 <= cp <= 0x39
        or 0x41 <= cp <= 0x5A
        or 0x61 <= cp <= 0x7A
    )


def _is_fullwidth_alnum(cp: int) -> bool:
    return (
        0xFF10 <= cp <= 0xFF19
        or 0xFF21 <= cp <= 0xFF3A
        or 0xFF41 <= cp <= 0xFF5A
    )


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
    return {
        "key": key,
        "defect_type": defect_type,
        "snippet": snippet,
        "message": message,
    }


def _check_fullwidth_alnum_or_op(key: str, text: str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for match in _FULLWIDTH_ALNUM_OR_OP.finditer(text):
        findings.append(
            _make_finding(
                key,
                "fullwidth_alnum_or_operator",
                match.group(0),
                "数值或属性模板中混入全角数字、字母或算术符号",
            )
        )
    return findings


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


def _symbol_entries(entries):
    if isinstance(entries, Mapping):
        for key, text in entries.items():
            yield key, text, None
        return
    for item in entries:
        if len(item) == 2:
            yield item[0], item[1], None
        elif len(item) == 3:
            yield item
        else:
            raise ValueError("Each entry must be (key, text) or (key, text, swf_symbol)")


def audit_richtext_entries(
    entries: Mapping[str, str] | Iterable[tuple[str, str] | tuple[str, str, str | None]],
) -> RichTextAuditReport:
    results: list[RichTextParseResult] = []
    all_defects: list[RichTextDefect] = []
    counts: Counter[str] = Counter()
    valid = 0
    for key, text, swf_symbol in _symbol_entries(entries):
        result = parse_richtext(text, key=key, swf_symbol=swf_symbol)
        results.append(result)
        if result.is_valid:
            valid += 1
        else:
            all_defects.extend(result.defects)
            for defect in result.defects:
                counts[defect.error_type] += 1
    total = len(results)
    return RichTextAuditReport(
        total_entries=total,
        valid_entries=valid,
        invalid_entries=total - valid,
        defect_counts=dict(counts),
        defects=tuple(all_defects),
        results=tuple(results),
    )


def audit_dictionary_rows(
    raw_rows: Iterable[bytes],
    symbol_map: Mapping[str, str] | None = None,
) -> RichTextAuditReport:
    symbols = symbol_map or {}
    rows = (entry(raw) for raw in raw_rows)
    return audit_richtext_entries((key, text, symbols.get(key)) for key, text in rows)
