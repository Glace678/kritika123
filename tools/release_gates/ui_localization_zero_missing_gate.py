# 【模块职责】L198 独立发版铁闸，只读校验 Scaleform 富文本标签栈、色码白名单、转义与跨语种一致性。
# 【上游入口与下游输出】接收静态语料或外部 locale JSON，输出结构化违规裁决与退出码，不改写任何原文。
# 【线程模型与不变量】无状态纯函数扫描，线程安全；绝不自动补齐 </font> 或修改 color，零冲突独立运行。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增标签或色码规则须同步更新 tests/test_l198_scaleform_richtext_color_gate.py。

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys

RULE_UNCLOSED_FONT_TAG = "unclosed_font_tag"
RULE_EXTRA_CLOSE_FONT_TAG = "extra_close_font_tag"
RULE_INVALID_COLOR_HEX = "invalid_color_hex"
RULE_UNCLOSED_INLINE_TAG = "unclosed_inline_tag"
RULE_EXTRA_CLOSE_INLINE_TAG = "extra_close_inline_tag"
RULE_MISMATCHED_TAG_NESTING = "mismatched_tag_nesting"
RULE_UNCLOSED_TAG_BRACKET = "unclosed_tag_bracket"
RULE_INVALID_NEWLINE_ESCAPE = "invalid_newline_escape"
RULE_TRUNCATED_ESCAPE = "truncated_escape"
RULE_CROSS_LOCALE_FONT_MISMATCH = "cross_locale_font_mismatch"

PAIRED_TAGS = frozenset({"font", "b", "i", "u"})
VOID_TAGS = frozenset({"br"})

_TAG_HEADER_RE = re.compile(r"<(/?)(font|br|b|i|u)(?=[\s>/]|$)", re.IGNORECASE)
_COLOR_ATTR_RE = re.compile(
    r"(?:\s|^)color\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'/>]*))", re.IGNORECASE
)
_STATIC_HEX6_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_DYNAMIC_COLOR_RE = re.compile(r"^#?%[A-Za-z_][A-Za-z0-9_]*%$")
_DOUBLE_BACKSLASH_NL_RE = re.compile(r"(?<!\\)(?:\\\\)*\\\\n")
_BAD_ESCAPE_RE = re.compile(r"(?<!\\)(?:\\\\)*\\(?![ntr\\\"'])")


@dataclass(frozen=True)
class _TagFrame:
    name: str
    offset: int
    snippet: str


@dataclass(frozen=True)
class GateViolation:
    locale: str
    key: str
    rule: str
    detail: str
    snippet: str
    offset: int

    def to_dict(self) -> dict[str, object]:
        return {
            "locale": self.locale, "key": self.key, "rule": self.rule,
            "detail": self.detail, "snippet": self.snippet, "offset": self.offset,
        }


@dataclass(frozen=True)
class EntryAuditResult:
    locale: str
    key: str
    font_open_count: int
    dynamic_color_count: int
    violations: tuple[GateViolation, ...]

    @property
    def is_valid(self) -> bool:
        return not self.violations


@dataclass(frozen=True)
class GateReport:
    passed: bool
    total_entries: int
    violation_count: int
    rule_counts: dict[str, int]
    dynamic_color_count: int
    violations: tuple[GateViolation, ...]

    def to_dict(self, max_violations: int | None = None) -> dict[str, object]:
        items = self.violations if max_violations is None else self.violations[:max_violations]
        return {
            "passed": self.passed, "total_entries": self.total_entries,
            "violation_count": self.violation_count, "rule_counts": dict(self.rule_counts),
            "dynamic_color_count": self.dynamic_color_count,
            "violations": [item.to_dict() for item in items],
        }


def _add_violation(
    violations: list[GateViolation], locale: str, key: str,
    rule: str, detail: str, snippet: str, offset: int,
) -> None:
    violations.append(GateViolation(locale, key, rule, detail, snippet, offset))


def is_valid_color_value(value: str) -> tuple[bool, bool]:
    """Return (is_valid, is_dynamic_placeholder) for a Scaleform <font color=...> value."""
    if _STATIC_HEX6_RE.fullmatch(value):
        return True, False
    if _DYNAMIC_COLOR_RE.fullmatch(value):
        return True, True
    return False, False


def _find_tag_end(text: str, start: int) -> int:
    quote: str | None = None
    pos = start + 1
    length = len(text)
    while pos < length:
        ch = text[pos]
        if quote is not None:
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == ">":
            return pos
        elif ch == "<":
            return -1
        pos += 1
    return -1


def _validate_font_colors(
    locale: str, key: str, attr_text: str, attr_base_offset: int,
    violations: list[GateViolation],
) -> int:
    dynamic_hits = 0
    for match in _COLOR_ATTR_RE.finditer(attr_text):
        raw_val = match.group(1)
        if raw_val is None:
            raw_val = match.group(2)
        if raw_val is None:
            raw_val = match.group(3) or ""
        valid, is_dynamic = is_valid_color_value(raw_val)
        if is_dynamic:
            dynamic_hits += 1
        if not valid:
            _add_violation(
                violations, locale, key, RULE_INVALID_COLOR_HEX,
                f"Invalid Scaleform font color value: {raw_val!r}",
                match.group(0).strip(), attr_base_offset + match.start(),
            )
    return dynamic_hits


def _find_stack_match(stack: list[_TagFrame], tag_name: str) -> int:
    for idx in range(len(stack) - 1, -1, -1):
        if stack[idx].name == tag_name:
            return idx
    return -1


def _handle_closing_tag(
    locale: str, key: str, tag_name: str, offset: int, snippet: str,
    stack: list[_TagFrame], violations: list[GateViolation],
) -> None:
    if tag_name in VOID_TAGS:
        _add_violation(
            violations, locale, key, RULE_EXTRA_CLOSE_INLINE_TAG,
            f"Void tag <{tag_name}> must not have a closing tag", snippet, offset,
        )
        return
    if stack and stack[-1].name == tag_name:
        stack.pop()
        return
    match_idx = _find_stack_match(stack, tag_name)
    if match_idx >= 0:
        expected = stack[-1].name
        _add_violation(
            violations, locale, key, RULE_MISMATCHED_TAG_NESTING,
            f"Expected </{expected}> before </{tag_name}>", snippet, offset,
        )
        stack.pop(match_idx)
        return
    rule = RULE_EXTRA_CLOSE_FONT_TAG if tag_name == "font" else RULE_EXTRA_CLOSE_INLINE_TAG
    _add_violation(
        violations, locale, key, rule,
        f"Unexpected closing tag </{tag_name}> with no matching open tag", snippet, offset,
    )


def _audit_escapes(locale: str, key: str, text: str, violations: list[GateViolation]) -> None:
    for match in _DOUBLE_BACKSLASH_NL_RE.finditer(text):
        _add_violation(
            violations, locale, key, RULE_INVALID_NEWLINE_ESCAPE,
            "Double-backslash newline escape breaks Scaleform line break",
            match.group(0), match.start(),
        )
    for match in _BAD_ESCAPE_RE.finditer(text):
        _add_violation(
            violations, locale, key, RULE_TRUNCATED_ESCAPE,
            "Truncated or unsupported backslash escape sequence",
            text[match.start() : match.start() + 2], match.start(),
        )


def _flush_unclosed_stack(
    locale: str, key: str, stack: list[_TagFrame], violations: list[GateViolation],
) -> None:
    for frame in stack:
        rule = RULE_UNCLOSED_FONT_TAG if frame.name == "font" else RULE_UNCLOSED_INLINE_TAG
        _add_violation(
            violations, locale, key, rule,
            f"Unclosed <{frame.name}> tag reaches end of string", frame.snippet, frame.offset,
        )


def _process_open_tag(
    locale: str, key: str, tag_name: str, text: str,
    start: int, attr_start: int, end: int,
    stack: list[_TagFrame], violations: list[GateViolation],
) -> tuple[int, int]:
    if tag_name in VOID_TAGS:
        return 0, 0
    font_inc = 0
    dyn_inc = 0
    if tag_name == "font":
        font_inc = 1
        dyn_inc = _validate_font_colors(
            locale, key, text[attr_start:end], attr_start, violations
        )
    stack.append(_TagFrame(name=tag_name, offset=start, snippet=text[start : end + 1]))
    return font_inc, dyn_inc


def audit_text(locale: str, key: str, text: str) -> EntryAuditResult:
    """Read-only Scaleform richtext stack, color whitelist, and escape audit for one entry."""
    violations: list[GateViolation] = []
    stack: list[_TagFrame] = []
    font_open_count = 0
    dynamic_color_count = 0
    pos = 0
    length = len(text)

    while pos < length:
        match = _TAG_HEADER_RE.search(text, pos)
        if match is None:
            break
        start = match.start()
        tag_name = match.group(2).lower()
        end = _find_tag_end(text, start)
        if end < 0:
            _add_violation(
                violations, locale, key, RULE_UNCLOSED_TAG_BRACKET,
                f"Unclosed angle bracket for <{tag_name}> tag",
                text[start : min(length, start + 32)], start,
            )
            pos = match.end()
            continue
        if match.group(1):
            _handle_closing_tag(
                locale, key, tag_name, start, text[start : end + 1], stack, violations
            )
        else:
            f_inc, d_inc = _process_open_tag(
                locale, key, tag_name, text, start, match.end(), end, stack, violations
            )
            font_open_count += f_inc
            dynamic_color_count += d_inc
        pos = end + 1

    _flush_unclosed_stack(locale, key, stack, violations)
    _audit_escapes(locale, key, text, violations)
    return EntryAuditResult(locale, key, font_open_count, dynamic_color_count, tuple(violations))


def audit_locale_entries(
    locale: str, entries: Mapping[str, str],
) -> tuple[list[EntryAuditResult], dict[str, int]]:
    results: list[EntryAuditResult] = []
    font_counts: dict[str, int] = {}
    for key, text in entries.items():
        if not isinstance(text, str):
            continue
        res = audit_text(locale, key, text)
        results.append(res)
        font_counts[key] = res.font_open_count
    return results, font_counts


def _resolve_reference_locale(
    per_locale_font_counts: Mapping[str, Mapping[str, int]], reference_locale: str | None,
) -> str:
    if reference_locale is not None and reference_locale in per_locale_font_counts:
        return reference_locale
    for candidate in ("zh", "zh-CN", "zh_CN", "ko"):
        if candidate in per_locale_font_counts:
            return candidate
    return next(iter(per_locale_font_counts))


def audit_cross_locale_consistency(
    per_locale_font_counts: Mapping[str, Mapping[str, int]],
    reference_locale: str | None = None,
) -> list[GateViolation]:
    if len(per_locale_font_counts) < 2:
        return []
    ref_locale = _resolve_reference_locale(per_locale_font_counts, reference_locale)
    ref_counts = per_locale_font_counts[ref_locale]
    violations: list[GateViolation] = []
    for locale, counts in per_locale_font_counts.items():
        if locale == ref_locale:
            continue
        for key, ref_count in ref_counts.items():
            cur_count = counts.get(key)
            if cur_count is not None and cur_count != ref_count:
                _add_violation(
                    violations, locale, key, RULE_CROSS_LOCALE_FONT_MISMATCH,
                    f"<font> count mismatch vs {ref_locale}: expected {ref_count}, got {cur_count}",
                    f"{ref_locale}={ref_count}, {locale}={cur_count}", 0,
                )
    return violations


def run_gate(
    locales_map: Mapping[str, Mapping[str, str]],
    *, reference_locale: str | None = None, check_cross_locale: bool = True,
) -> GateReport:
    """Run full L198 richtext, color, escape, and cross-locale gate across locales."""
    all_violations: list[GateViolation] = []
    per_locale_font_counts: dict[str, dict[str, int]] = {}
    total_entries = 0
    dynamic_color_count = 0

    for locale, entries in locales_map.items():
        results, font_counts = audit_locale_entries(locale, entries)
        per_locale_font_counts[locale] = font_counts
        total_entries += len(results)
        for res in results:
            dynamic_color_count += res.dynamic_color_count
            all_violations.extend(res.violations)

    if check_cross_locale:
        all_violations.extend(
            audit_cross_locale_consistency(per_locale_font_counts, reference_locale)
        )

    counts = Counter(item.rule for item in all_violations)
    return GateReport(
        not all_violations, total_entries, len(all_violations),
        dict(sorted(counts.items())), dynamic_color_count, tuple(all_violations),
    )


def load_kritika123_static_corpus() -> dict[str, str]:
    """Load the 791 reviewed static localization strings in kritika123 (read-only)."""
    repo_root = Path(__file__).resolve().parents[2]
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    from kritika_client_toolkit.localization_polisher import (
        catalog, labels, words_descriptions, words_fixture_equipment,
        words_fixture_events, words_fixture_teams, words_world,
    )

    entries: dict[str, str] = {f"catalog:{k}": e.replacement for k, e in catalog.EDITS.items()}
    entries.update({f"labels.NAMES:{k}": v for k, v in labels.NAMES.items()})
    entries.update({f"labels.DIRECT:{k}": v for k, v in labels.DIRECT.items()})
    word_tables = (
        ("words_descriptions", words_descriptions.WORDS),
        ("words_world", words_world.WORDS),
        ("words_fixture_equipment", words_fixture_equipment.WORDS),
        ("words_fixture_events", words_fixture_events.WORDS),
        ("words_fixture_teams", words_fixture_teams.WORDS),
    )
    for prefix, table in word_tables:
        for key, text in table.items():
            entries[f"{prefix}:{key}"] = text
    return entries


def _infer_locale_name(path: Path) -> str:
    stem = path.stem
    if stem.startswith("locale_") and len(stem) > len("locale_"):
        return stem[len("locale_") :]
    return stem


def load_locale_json(path: Path, locale: str | None = None) -> dict[str, dict[str, str]]:
    """Load a flat {key: text} or nested {locale: {key: text}} JSON file (read-only)."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected JSON object in {path}")
    if raw and all(isinstance(val, dict) for val in raw.values()):
        return {
            str(loc): {str(k): str(v) for k, v in mapping.items() if isinstance(v, str)}
            for loc, mapping in raw.items()
        }
    loc_name = locale or _infer_locale_name(path)
    return {loc_name: {str(k): v for k, v in raw.items() if isinstance(v, str)}}


def _parse_locale_arg(spec: str) -> tuple[str | None, Path]:
    if "=" in spec and not Path(spec).exists():
        loc, raw_path = spec.split("=", 1)
        return loc.strip() or None, Path(raw_path)
    return None, Path(spec)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="L198 Scaleform richtext tag stack and dynamic color whitelist gate",
    )
    parser.add_argument("--static-corpus", action="store_true", help="Audit 791 static entries")
    parser.add_argument(
        "--locale-json", action="append", default=[], metavar="[LOCALE=]PATH",
        help="External locale JSON file to audit (repeatable)",
    )
    parser.add_argument("--reference-locale", default=None, help="Reference locale for diffing")
    parser.add_argument("--no-cross-locale", action="store_true", help="Skip cross-locale check")
    parser.add_argument("--json", action="store_true", dest="emit_json", help="Emit JSON output")
    parser.add_argument("--max-violations", type=int, default=None, help="Cap printed violations")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    locales_map: dict[str, dict[str, str]] = {}
    if args.static_corpus or not args.locale_json:
        locales_map["zh-CN"] = load_kritika123_static_corpus()
    for spec in args.locale_json:
        loc, path = _parse_locale_arg(spec)
        for loc_key, entries in load_locale_json(path, loc).items():
            locales_map[loc_key] = entries

    report = run_gate(
        locales_map, reference_locale=args.reference_locale,
        check_cross_locale=not args.no_cross_locale,
    )
    if args.emit_json:
        print(json.dumps(report.to_dict(args.max_violations), ensure_ascii=False, indent=2))
    else:
        status = "PASS" if report.passed else "BLOCK"
        print(
            f"[L198] {status} entries={report.total_entries} violations={report.violation_count} "
            f"dynamic_colors={report.dynamic_color_count} rules={report.rule_counts}"
        )
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
