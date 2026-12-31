# 【模块职责】严格栈式富文本安全解析器，校验 Scaleform 标签闭合、十六进制色码与正文转义并输出伴生纯文本。
# 【上游入口与下游输出】接收本地化词条或原始字典行，输出结构化缺陷报告与剥离标签后的可见文本分段供像素溢出审计复用。
# 【线程模型与不变量】无状态纯函数扫描，线程安全；绝不改写原版色码值，绝不做 HTML5 容错自动闭合。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅修改本文件与 tests/test_l156_*.py，新增标签或色码规则须同步补充逆向单测。

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from .polish import entry

ERROR_UNCLOSED_TAG = "unclosed_tag"
ERROR_MISMATCHED_CLOSING_TAG = "mismatched_closing_tag"
ERROR_UNEXPECTED_CLOSING_TAG = "unexpected_closing_tag"
ERROR_INVALID_COLOR_HEX = "invalid_color_hex"
ERROR_MALFORMED_TAG = "malformed_tag"
ERROR_UNESCAPED_ENTITY = "unescaped_entity"

ERROR_TYPES = frozenset({
    ERROR_UNCLOSED_TAG,
    ERROR_MISMATCHED_CLOSING_TAG,
    ERROR_UNEXPECTED_CLOSING_TAG,
    ERROR_INVALID_COLOR_HEX,
    ERROR_MALFORMED_TAG,
    ERROR_UNESCAPED_ENTITY,
})

PAIRED_TAGS = frozenset({"font", "b", "i", "u"})
VOID_TAGS = frozenset({"br"})
KNOWN_TAGS = PAIRED_TAGS | VOID_TAGS

NAMED_ENTITIES = {
    "lt": "<",
    "gt": ">",
    "amp": "&",
    "quot": '"',
    "apos": "'",
}

_HEX6_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_TAG_NAME_RE = re.compile(r"^[A-Za-z]+")
_ATTR_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
_ENTITY_RE = re.compile(r"&(?:(lt|gt|amp|quot|apos)|#([0-9]+)|#x([0-9a-fA-F]+));")
_CARET_VALID_RE = re.compile(r"\^[0-9a-fA-F]{6}")
_CARET_ALNUM_RE = re.compile(r"\^([0-9a-zA-Z]+)")
_BRACE_COLOR_RE = re.compile(r"\{#([^}<>\s]*)(\}?)")


@dataclass(frozen=True)
class _OpenTag:
    name: str
    offset: int
    snippet: str


@dataclass(frozen=True)
class RichTextDefect:
    key: str
    error_type: str
    snippet: str
    offset: int
    message: str
    swf_symbol: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "swf_symbol": self.swf_symbol,
            "error_type": self.error_type,
            "snippet": self.snippet,
            "offset": self.offset,
            "message": self.message,
        }


@dataclass(frozen=True)
class RichTextParseResult:
    key: str
    raw_text: str
    plain_text: str
    lines: tuple[str, ...]
    defects: tuple[RichTextDefect, ...]
    swf_symbol: str | None = None

    @property
    def is_valid(self) -> bool:
        return not self.defects

    def to_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "swf_symbol": self.swf_symbol,
            "raw_text": self.raw_text,
            "plain_text": self.plain_text,
            "lines": list(self.lines),
            "is_valid": self.is_valid,
            "defects": [defect.to_dict() for defect in self.defects],
        }


@dataclass(frozen=True)
class RichTextAuditReport:
    total_entries: int
    valid_entries: int
    invalid_entries: int
    defect_counts: dict[str, int]
    defects: tuple[RichTextDefect, ...]
    results: tuple[RichTextParseResult, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "total_entries": self.total_entries,
            "valid_entries": self.valid_entries,
            "invalid_entries": self.invalid_entries,
            "defect_counts": dict(self.defect_counts),
            "defects": [defect.to_dict() for defect in self.defects],
            "results": [result.to_dict() for result in self.results],
        }


class _ParserState:
    def __init__(self, text: str, key: str, swf_symbol: str | None):
        self.text = text
        self.key = key
        self.swf_symbol = swf_symbol
        self.stack: list[_OpenTag] = []
        self.defects: list[RichTextDefect] = []
        self.plain_parts: list[str] = []

    def add_defect(self, error_type: str, snippet: str, offset: int, message: str) -> None:
        self.defects.append(
            RichTextDefect(
                key=self.key,
                error_type=error_type,
                snippet=snippet,
                offset=offset,
                message=message,
                swf_symbol=self.swf_symbol,
            )
        )


def _find_tag_close(text: str, start: int) -> int:
    idx = start + 1
    limit = len(text)
    while idx < limit:
        ch = text[idx]
        if ch == ">":
            return idx
        if ch == "<":
            return -1
        idx += 1
    return -1


def _decode_entity(match: re.Match[str]) -> str | None:
    named, dec_digits, hex_digits = match.groups()
    if named is not None:
        return NAMED_ENTITIES[named]
    codepoint = int(dec_digits, 10) if dec_digits is not None else int(hex_digits, 16)
    if codepoint <= 0 or codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
        return None
    return chr(codepoint)


def _scan_entity(state: _ParserState, pos: int) -> int:
    match = _ENTITY_RE.match(state.text, pos)
    if match is not None:
        decoded = _decode_entity(match)
        if decoded is not None:
            state.plain_parts.append(decoded)
            return match.end()
    state.add_defect(ERROR_UNESCAPED_ENTITY, "&", pos, "Unescaped '&' or invalid XML entity")
    state.plain_parts.append("&")
    return pos + 1


def _scan_brace_color(state: _ParserState, pos: int) -> int:
    match = _BRACE_COLOR_RE.match(state.text, pos)
    if match is None:
        state.plain_parts.append("{")
        return pos + 1
    payload, closer = match.groups()
    snippet = match.group(0)
    if closer == "}" and _HEX6_COLOR_RE.fullmatch("#" + payload):
        return match.end()
    state.add_defect(
        ERROR_INVALID_COLOR_HEX,
        snippet,
        pos,
        f"Invalid custom brace color code '{snippet}', expected '{{#RRGGBB}}'",
    )
    return match.end()


def _scan_caret_color(state: _ParserState, pos: int) -> int:
    if _CARET_VALID_RE.match(state.text, pos) is not None:
        return pos + 7
    alnum = _CARET_ALNUM_RE.match(state.text, pos)
    if alnum is None:
        state.plain_parts.append("^")
        return pos + 1
    token = alnum.group(1)
    is_bad_len6 = len(token) >= 6
    is_short_hex = 3 <= len(token) <= 5 and all(ch in "0123456789abcdefABCDEF" for ch in token)
    if is_bad_len6 or is_short_hex:
        snippet = "^" + token[:6] if is_bad_len6 else "^" + token
        state.add_defect(
            ERROR_INVALID_COLOR_HEX,
            snippet,
            pos,
            f"Invalid custom caret color code '{snippet}', expected '^RRGGBB'",
        )
        return pos + len(snippet)
    state.plain_parts.append("^")
    return pos + 1


def _parse_single_attr(body: str, cursor: int) -> tuple[str, str, int, int, str | None]:
    name_match = _ATTR_NAME_RE.match(body, cursor)
    if name_match is None:
        return "", "", cursor, cursor, "Expected attribute name"
    attr_name = name_match.group(0).lower()
    idx = name_match.end()
    while idx < len(body) and body[idx].isspace():
        idx += 1
    if idx >= len(body) or body[idx] != "=":
        return attr_name, "", idx, idx, f"Missing '=' after attribute '{attr_name}'"
    idx += 1
    while idx < len(body) and body[idx].isspace():
        idx += 1
    if idx >= len(body) or body[idx] not in ('"', "'"):
        return attr_name, "", idx, idx, f"Attribute '{attr_name}' value must be enclosed in matching quotes"
    quote = body[idx]
    val_start = idx + 1
    end_quote = body.find(quote, val_start)
    if end_quote == -1:
        return attr_name, "", val_start, len(body), f"Unclosed quote in attribute '{attr_name}'"
    return attr_name, body[val_start:end_quote], val_start, end_quote + 1, None


def _validate_font_attrs(state: _ParserState, raw_tag: str, tag_offset: int, attr_body: str, body_offset: int) -> None:
    cursor = 0
    limit = len(attr_body)
    while cursor < limit:
        while cursor < limit and attr_body[cursor].isspace():
            cursor += 1
        if cursor >= limit:
            break
        attr_name, attr_val, val_start, next_cursor, err = _parse_single_attr(attr_body, cursor)
        if err is not None:
            state.add_defect(ERROR_MALFORMED_TAG, raw_tag, tag_offset, err)
            return
        if attr_name == "color" and _HEX6_COLOR_RE.fullmatch(attr_val) is None:
            state.add_defect(
                ERROR_INVALID_COLOR_HEX,
                attr_val,
                body_offset + val_start,
                f"Invalid <font> color '{attr_val}', expected '#RRGGBB'",
            )
        cursor = next_cursor
        if cursor < limit and not attr_body[cursor].isspace():
            state.add_defect(ERROR_MALFORMED_TAG, raw_tag, tag_offset, "Missing whitespace between attributes")
            return


def _handle_closing_tag(state: _ParserState, raw_tag: str, pos: int, inner: str) -> None:
    rest = inner[1:]
    name_match = _TAG_NAME_RE.match(rest)
    if name_match is None or rest[name_match.end() :].strip():
        state.add_defect(ERROR_MALFORMED_TAG, raw_tag, pos, f"Malformed closing tag '{raw_tag}'")
        return
    name = name_match.group(0).lower()
    if name not in KNOWN_TAGS:
        state.add_defect(ERROR_MALFORMED_TAG, raw_tag, pos, f"Unsupported closing tag '{raw_tag}'")
        return
    if name in VOID_TAGS or not state.stack:
        state.add_defect(ERROR_UNEXPECTED_CLOSING_TAG, raw_tag, pos, f"Unexpected closing tag '{raw_tag}'")
        return
    if state.stack[-1].name == name:
        state.stack.pop()
        return
    expected = state.stack[-1].name
    state.add_defect(
        ERROR_MISMATCHED_CLOSING_TAG,
        raw_tag,
        pos,
        f"Mismatched closing tag '{raw_tag}', expected '</{expected}>'",
    )
    for idx in range(len(state.stack) - 2, -1, -1):
        if state.stack[idx].name == name:
            del state.stack[idx]
            return


def _handle_opening_tag(state: _ParserState, raw_tag: str, pos: int, inner: str) -> None:
    name_match = _TAG_NAME_RE.match(inner)
    if name_match is None:
        state.add_defect(ERROR_MALFORMED_TAG, raw_tag, pos, f"Malformed tag '{raw_tag}'")
        return
    name = name_match.group(0).lower()
    tail = inner[name_match.end() :]
    if name not in KNOWN_TAGS:
        state.add_defect(ERROR_MALFORMED_TAG, raw_tag, pos, f"Unsupported tag '{raw_tag}'")
        return
    if name in VOID_TAGS:
        stripped = tail.strip()
        if stripped not in ("", "/"):
            state.add_defect(ERROR_MALFORMED_TAG, raw_tag, pos, f"Invalid attributes on void tag '{raw_tag}'")
        state.plain_parts.append("\n")
        return
    if tail.rstrip().endswith("/"):
        state.add_defect(ERROR_MALFORMED_TAG, raw_tag, pos, f"Paired tag '{raw_tag}' cannot be self-closing")
        return
    if name == "font":
        if tail and not tail[0].isspace():
            state.add_defect(ERROR_MALFORMED_TAG, raw_tag, pos, f"Malformed tag '{raw_tag}'")
        else:
            _validate_font_attrs(state, raw_tag, pos, tail, pos + 1 + name_match.end())
    elif tail.strip():
        state.add_defect(ERROR_MALFORMED_TAG, raw_tag, pos, f"Unexpected attributes on '{raw_tag}'")
    state.stack.append(_OpenTag(name=name, offset=pos, snippet=raw_tag))


def _scan_lt(state: _ParserState, pos: int) -> int:
    text = state.text
    is_tag_start = (
        pos + 1 < len(text)
        and ((text[pos + 1].isascii() and text[pos + 1].isalpha()) or text[pos + 1] == "/")
    )
    if not is_tag_start:
        state.add_defect(ERROR_UNESCAPED_ENTITY, "<", pos, "Unescaped '<' in text")
        state.plain_parts.append("<")
        return pos + 1
    close_idx = _find_tag_close(text, pos)
    if close_idx == -1:
        next_lt = text.find("<", pos + 1)
        end_idx = len(text) if next_lt == -1 else next_lt
        snippet = text[pos:end_idx]
        state.add_defect(ERROR_MALFORMED_TAG, snippet, pos, f"Unterminated tag '{snippet}'")
        return end_idx
    raw_tag = text[pos : close_idx + 1]
    inner = text[pos + 1 : close_idx]
    if inner.startswith("/"):
        _handle_closing_tag(state, raw_tag, pos, inner)
    else:
        _handle_opening_tag(state, raw_tag, pos, inner)
    return close_idx + 1


def _step_scan(state: _ParserState, pos: int) -> int:
    text = state.text
    ch = text[pos]
    if ch == "<":
        return _scan_lt(state, pos)
    if ch == ">":
        state.add_defect(ERROR_UNESCAPED_ENTITY, ">", pos, "Unescaped '>' in text")
        state.plain_parts.append(">")
        return pos + 1
    if ch == "&":
        return _scan_entity(state, pos)
    if ch == "{" and pos + 1 < len(text) and text[pos + 1] == "#":
        return _scan_brace_color(state, pos)
    if ch == "^":
        return _scan_caret_color(state, pos)
    state.plain_parts.append(ch)
    return pos + 1


def parse_richtext(text: str, key: str = "", swf_symbol: str | None = None) -> RichTextParseResult:
    state = _ParserState(text=text, key=key, swf_symbol=swf_symbol)
    pos = 0
    limit = len(text)
    while pos < limit:
        pos = _step_scan(state, pos)
    for unclosed in state.stack:
        state.add_defect(
            ERROR_UNCLOSED_TAG,
            unclosed.snippet,
            unclosed.offset,
            f"Unclosed tag '<{unclosed.name}>'",
        )
    plain_text = "".join(state.plain_parts)
    return RichTextParseResult(
        key=key,
        raw_text=text,
        plain_text=plain_text,
        lines=tuple(plain_text.split("\n")),
        defects=tuple(state.defects),
        swf_symbol=swf_symbol,
    )


def _normalize_entries(
    entries: Mapping[str, str] | Iterable[tuple[str, str] | tuple[str, str, str | None]],
) -> list[tuple[str, str, str | None]]:
    if isinstance(entries, Mapping):
        return [(key, value, None) for key, value in entries.items()]
    normalized: list[tuple[str, str, str | None]] = []
    for item in entries:
        if len(item) == 2:
            normalized.append((item[0], item[1], None))
        elif len(item) == 3:
            normalized.append((item[0], item[1], item[2]))
        else:
            raise ValueError("Each entry must be (key, text) or (key, text, swf_symbol)")
    return normalized


def audit_richtext_entries(
    entries: Mapping[str, str] | Iterable[tuple[str, str] | tuple[str, str, str | None]],
) -> RichTextAuditReport:
    results: list[RichTextParseResult] = []
    all_defects: list[RichTextDefect] = []
    counts: Counter[str] = Counter()
    valid = 0
    for key, text, swf_symbol in _normalize_entries(entries):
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
    parsed_entries: list[tuple[str, str, str | None]] = []
    for raw in raw_rows:
        key, text = entry(raw)
        parsed_entries.append((key, text, symbols.get(key)))
    return audit_richtext_entries(parsed_entries)
