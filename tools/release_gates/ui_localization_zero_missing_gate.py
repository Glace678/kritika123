# 【模块职责】L198 独立发版铁闸，只读审计 Scaleform 富文本标签栈、动态色码白名单、转义与跨语种一致性。
# 【上游入口与下游输出】接收静态语料或外部 locale JSON，输出结构化 JSON/对象裁决并以退出码阻断违规，不修改源文本。
# 【线程模型与不变量】无状态纯函数与只读文件读取；严禁自动补齐标签或改写色码，零冲突不修改存量业务文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更校验规则后须执行 tests/test_l198_scaleform_richtext_color_validator.py 并核对 791 条零误报。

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
RULE_UNCLOSED_INLINE_TAG = "unclosed_inline_tag"
RULE_EXTRA_CLOSE_INLINE_TAG = "extra_close_inline_tag"
RULE_MISMATCHED_TAG_NESTING = "mismatched_tag_nesting"
RULE_INVALID_COLOR_HEX = "invalid_color_hex"
RULE_UNCLOSED_ANGLE_BRACKET = "unclosed_angle_bracket"
RULE_INVALID_ESCAPE_SEQUENCE = "invalid_escape_sequence"
RULE_FONT_TAG_COUNT_MISMATCH = "font_tag_count_mismatch"

INLINE_PAIR_TAGS = frozenset({"b", "i", "u"})
SELF_CLOSING_TAGS = frozenset({"br"})
TRACKED_TAGS = frozenset({"font"}) | INLINE_PAIR_TAGS | SELF_CLOSING_TAGS
VALID_ESCAPES = frozenset({"n", "r", "t", '"', "'"})

_TAG_HEAD_RE = re.compile(r"^<\s*(/?)\s*(font|b|i|u|br)(?=$|[\s/>=])", re.IGNORECASE)
_COLOR_ATTR_RE = re.compile(
    r"""(?<![A-Za-z0-9_-])color\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s/>]+))""",
    re.IGNORECASE,
)
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_DYNAMIC_COLOR_RE = re.compile(r"^#?%[A-Za-z_][A-Za-z0-9_]*%$")


@dataclass(frozen=True)
class RichTextViolation:
    rule: str
    locale: str
    key: str
    offset: int
    snippet: str
    detail: str

    def to_dict(self) -> dict[str, object]:
        return {
            "rule": self.rule,
            "locale": self.locale,
            "key": self.key,
            "offset": self.offset,
            "snippet": self.snippet,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class GateReport:
    passed: bool
    total_entries: int
    violation_count: int
    counts_by_rule: dict[str, int]
    violations: tuple[RichTextViolation, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "total_entries": self.total_entries,
            "violation_count": self.violation_count,
            "counts_by_rule": dict(self.counts_by_rule),
            "violations": [item.to_dict() for item in self.violations],
        }


def validate_color_value(value: str) -> bool:
    if not isinstance(value, str):
        return False
    return bool(_HEX_COLOR_RE.fullmatch(value) or _DYNAMIC_COLOR_RE.fullmatch(value))


def _clip_snippet(text: str, start: int, end: int, limit: int = 80) -> str:
    fragment = text[start:end]
    if len(fragment) <= limit:
        return fragment
    return fragment[: limit - 3] + "..."


def _emit(
    violations: list[RichTextViolation],
    rule: str,
    locale: str,
    key: str,
    offset: int,
    snippet: str,
    detail: str,
) -> None:
    violations.append(RichTextViolation(rule, locale, key, offset, snippet, detail))


def _check_font_color_attributes(
    raw_tag: str,
    tag_offset: int,
    *,
    locale: str,
    key: str,
    violations: list[RichTextViolation],
) -> None:
    for match in _COLOR_ATTR_RE.finditer(raw_tag):
        value = match.group(1)
        if value is None:
            value = match.group(2)
        if value is None:
            value = match.group(3) or ""
        if validate_color_value(value):
            continue
        _emit(
            violations,
            RULE_INVALID_COLOR_HEX,
            locale,
            key,
            tag_offset + match.start(),
            match.group(0),
            f"非法 color 属性值 {value!r}，仅允许 #RRGGBB 或 #?%var%",
        )


def _check_escapes(
    text: str,
    *,
    locale: str,
    key: str,
    violations: list[RichTextViolation],
) -> None:
    pos = 0
    length = len(text)
    while pos < length:
        slash = text.find("\\", pos)
        if slash == -1:
            break
        if slash + 1 >= length:
            _emit(violations, RULE_INVALID_ESCAPE_SEQUENCE, locale, key, slash, "\\", "行尾悬空反斜杠，转义被截断")
            break
        nxt = text[slash + 1]
        if nxt == "\\" and slash + 2 < length and text[slash + 2] in ("n", "r", "t"):
            snippet = text[slash : slash + 3]
            _emit(violations, RULE_INVALID_ESCAPE_SEQUENCE, locale, key, slash, snippet, f"非法双反斜杠转义 {snippet!r}")
            pos = slash + 3
            continue
        if nxt != "\\" and nxt not in VALID_ESCAPES:
            snippet = text[slash : slash + 2]
            _emit(violations, RULE_INVALID_ESCAPE_SEQUENCE, locale, key, slash, snippet, f"未知或损坏的转义序列 {snippet!r}")
        pos = slash + 2


def _handle_closing_tag(
    tag_name: str,
    raw_tag: str,
    offset: int,
    stack: list[tuple[str, int, str]],
    *,
    locale: str,
    key: str,
    violations: list[RichTextViolation],
) -> bool:
    if stack and stack[-1][0] == tag_name:
        stack.pop()
        return tag_name == "font"
    match_idx = -1
    for idx in range(len(stack) - 1, -1, -1):
        if stack[idx][0] == tag_name:
            match_idx = idx
            break
    if match_idx >= 0:
        expected = stack[-1][0]
        detail = f"标签交叉错配：期望闭合 </{expected}>，实际遇到 {raw_tag}"
        _emit(violations, RULE_MISMATCHED_TAG_NESTING, locale, key, offset, raw_tag, detail)
        stack.pop(match_idx)
        return tag_name == "font"
    extra_rule = RULE_EXTRA_CLOSE_FONT_TAG if tag_name == "font" else RULE_EXTRA_CLOSE_INLINE_TAG
    _emit(violations, extra_rule, locale, key, offset, raw_tag, f"多余的闭合标签 {raw_tag}")
    return False


def _flush_unclosed_stack(
    stack: list[tuple[str, int, str]],
    *,
    locale: str,
    key: str,
    violations: list[RichTextViolation],
) -> None:
    for tag_name, offset, raw_tag in stack:
        rule = RULE_UNCLOSED_FONT_TAG if tag_name == "font" else RULE_UNCLOSED_INLINE_TAG
        _emit(violations, rule, locale, key, offset, raw_tag, f"未闭合的开标签 {raw_tag}")


def _find_tag_end(text: str, start: int) -> int:
    next_gt = text.find(">", start + 1)
    next_lt = text.find("<", start + 1)
    if next_gt == -1:
        return -1
    if next_lt != -1 and next_lt < next_gt:
        return -1
    return next_gt


def _process_tag(
    is_closing: bool,
    tag_name: str,
    raw_tag: str,
    lt_pos: int,
    stack: list[tuple[str, int, str]],
    *,
    locale: str,
    key: str,
    violations: list[RichTextViolation],
) -> int:
    if is_closing:
        closed = _handle_closing_tag(
            tag_name, raw_tag, lt_pos, stack, locale=locale, key=key, violations=violations
        )
        return 1 if closed else 0
    if tag_name == "font":
        _check_font_color_attributes(raw_tag, lt_pos, locale=locale, key=key, violations=violations)
        stack.append((tag_name, lt_pos, raw_tag))
    elif tag_name in INLINE_PAIR_TAGS:
        stack.append((tag_name, lt_pos, raw_tag))
    return 0


def validate_richtext_entry(
    text: str,
    *,
    locale: str = "zh_CN",
    key: str = "",
) -> tuple[list[RichTextViolation], int]:
    if not isinstance(text, str):
        raise TypeError(f"Expected string value for {locale}:{key}")
    violations: list[RichTextViolation] = []
    _check_escapes(text, locale=locale, key=key, violations=violations)
    stack: list[tuple[str, int, str]] = []
    font_pairs = 0
    pos = 0
    length = len(text)
    while pos < length:
        lt_pos = text.find("<", pos)
        if lt_pos == -1:
            break
        head = _TAG_HEAD_RE.match(text[lt_pos:])
        if head is None:
            pos = lt_pos + 1
            continue
        is_closing = bool(head.group(1))
        tag_name = head.group(2).lower()
        gt_pos = _find_tag_end(text, lt_pos)
        if gt_pos == -1:
            next_lt = text.find("<", lt_pos + 1)
            end = next_lt if next_lt != -1 else length
            prefix = "/" if is_closing else ""
            _emit(
                violations,
                RULE_UNCLOSED_ANGLE_BRACKET,
                locale,
                key,
                lt_pos,
                _clip_snippet(text, lt_pos, end),
                f"标签 <{prefix}{tag_name} 缺少闭合尖括号 '>'",
            )
            pos = lt_pos + 1
            continue
        raw_tag = text[lt_pos : gt_pos + 1]
        font_pairs += _process_tag(
            is_closing, tag_name, raw_tag, lt_pos, stack, locale=locale, key=key, violations=violations
        )
        pos = gt_pos + 1
    _flush_unclosed_stack(stack, locale=locale, key=key, violations=violations)
    return violations, font_pairs


def _build_report(total_entries: int, violations: list[RichTextViolation]) -> GateReport:
    counts = Counter(item.rule for item in violations)
    return GateReport(
        passed=len(violations) == 0,
        total_entries=total_entries,
        violation_count=len(violations),
        counts_by_rule=dict(sorted(counts.items())),
        violations=tuple(violations),
    )


def audit_locale_entries(
    entries: Mapping[str, str],
    *,
    locale: str = "zh_CN",
) -> GateReport:
    violations: list[RichTextViolation] = []
    for key, text in entries.items():
        entry_violations, _ = validate_richtext_entry(text, locale=locale, key=key)
        violations.extend(entry_violations)
    return _build_report(len(entries), violations)


def _compare_font_parity(
    base: str,
    base_counts: Mapping[str, int],
    locale: str,
    entries: Mapping[str, str],
    target_counts: Mapping[str, int],
    violations: list[RichTextViolation],
) -> None:
    for key, expected_pairs in base_counts.items():
        if key not in target_counts:
            continue
        actual_pairs = target_counts[key]
        if actual_pairs == expected_pairs:
            continue
        detail = (
            f"跨语种 <font> 标签对数不一致：基线 {base} 为 {expected_pairs} 对，"
            f"当前 {locale} 为 {actual_pairs} 对"
        )
        _emit(
            violations,
            RULE_FONT_TAG_COUNT_MISMATCH,
            locale,
            key,
            -1,
            _clip_snippet(entries[key], 0, len(entries[key])),
            detail,
        )


def audit_cross_locale_tables(
    locale_tables: Mapping[str, Mapping[str, str]],
    *,
    baseline_locale: str | None = None,
) -> GateReport:
    if not locale_tables:
        return _build_report(0, [])
    base = baseline_locale if baseline_locale is not None else next(iter(locale_tables))
    if base not in locale_tables:
        raise ValueError(f"Baseline locale not found: {base}")
    violations: list[RichTextViolation] = []
    font_counts: dict[str, dict[str, int]] = {}
    total_entries = 0
    for locale, entries in locale_tables.items():
        total_entries += len(entries)
        locale_counts: dict[str, int] = {}
        for key, text in entries.items():
            entry_violations, pairs = validate_richtext_entry(text, locale=locale, key=key)
            violations.extend(entry_violations)
            locale_counts[key] = pairs
        font_counts[locale] = locale_counts
    base_counts = font_counts[base]
    for locale, entries in locale_tables.items():
        if locale != base:
            _compare_font_parity(base, base_counts, locale, entries, font_counts[locale], violations)
    return _build_report(total_entries, violations)


def load_kritika123_static_corpus() -> dict[str, str]:
    repo_root = str(Path(__file__).resolve().parents[2])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    from kritika_client_toolkit.localization_polisher import catalog, direct, labels

    corpus: dict[str, str] = {}
    for key, value in direct.dictionary().items():
        corpus[f"direct:{key}"] = value
    for key, edit in catalog.EDITS.items():
        corpus[f"catalog:{key}"] = edit.replacement
    for key, value in labels.DIRECT.items():
        corpus[f"labels.DIRECT:{key}"] = value
    for key, value in labels.NAMES.items():
        corpus[f"labels.NAMES:{key}"] = value
    return corpus


def load_locale_json(path: Path) -> dict[str, str]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return {str(key): value for key, value in raw.items() if isinstance(value, str)}


def _parse_locale_arg(spec: str) -> tuple[str, Path]:
    if "=" in spec:
        locale, raw_path = spec.split("=", 1)
        return locale.strip(), Path(raw_path)
    path = Path(spec)
    return path.stem, path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="L198 Scaleform rich-text tag stack & dynamic color whitelist release gate",
    )
    parser.add_argument(
        "--kritika123-static",
        action="store_true",
        help="Audit the 791 static localization entries bundled in kritika123",
    )
    parser.add_argument(
        "--locale-json",
        action="append",
        default=[],
        help="Read-only locale JSON path (PATH or LOCALE=PATH); repeatable for cross-locale parity",
    )
    parser.add_argument(
        "--baseline-locale",
        default=None,
        help="Baseline locale name when auditing multiple --locale-json files",
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON report")
    args = parser.parse_args(argv)

    tables: dict[str, dict[str, str]] = {}
    if args.kritika123_static or not args.locale_json:
        tables["kritika123_zh_CN"] = load_kritika123_static_corpus()
    for spec in args.locale_json:
        locale, path = _parse_locale_arg(spec)
        tables[locale] = load_locale_json(path)

    if len(tables) == 1:
        only_locale = next(iter(tables))
        report = audit_locale_entries(tables[only_locale], locale=only_locale)
    else:
        report = audit_cross_locale_tables(tables, baseline_locale=args.baseline_locale)

    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        status = "PASS" if report.passed else "BLOCK"
        print(
            f"[L198] {status}: entries={report.total_entries} "
            f"violations={report.violation_count} rules={report.counts_by_rule}"
        )
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
