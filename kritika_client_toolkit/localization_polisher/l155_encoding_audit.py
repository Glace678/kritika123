# 【模块职责】L155 唯一权威编码洁净度、字节流可逆性、完整占位符签名解析与三语双向对账模块。
# 【上游入口与下游输出】供 catalog.py、direct.py 与离线审计调用，输出异常或确定性 JSON 诊断字典。
# 【线程模型与不变量】纯函数只读计算，无全局可变状态；不修改游戏资源或输入字典；688 静态词库零误报。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更规则后须运行 localization_polisher 全量单测与 tests/test_l155_*.py。

import codecs
from collections import Counter
from dataclasses import asdict, dataclass, field
import json
import re
import sys
import unicodedata

from . import (
    words_descriptions,
    words_fixture_equipment,
    words_fixture_events,
    words_fixture_teams,
    words_world,
)

SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
HANGUL = re.compile(r"[\u1100-\u11ff\u3130-\u318f\ua960-\ua97f\uac00-\ud7ff\uffa0-\uffdc]")
QUESTION_RUN = re.compile(r"\?{3}")
UNRESOLVED_UI = re.compile(r"\bUI_STRING_KEY_[A-Za-z0-9_]+")
TAG_TOKEN = re.compile(r"<[^>]+>")
MARKUP_AND_ESCAPE_RE = re.compile(r"<[^>]+>|\\[ntr\\\"']|\"")
VALID_EDIT_KINDS = frozenset({"translation", "escape", "bullet"})
EXPECTED_STATIC_WORD_COUNT = 688

STATIC_WORD_MODULES = (
    ("words_world", words_world.WORDS),
    ("words_fixture_equipment", words_fixture_equipment.WORDS),
    ("words_fixture_teams", words_fixture_teams.WORDS),
    ("words_fixture_events", words_fixture_events.WORDS),
    ("words_descriptions", words_descriptions.WORDS),
)

UTF8_BOM = b"\xef\xbb\xbf"
UTF32_LE_BOM = b"\xff\xfe\x00\x00"
UTF32_BE_BOM = b"\x00\x00\xfe\xff"
UTF16_LE_BOM = b"\xff\xfe"
UTF16_BE_BOM = b"\xfe\xff"

BOM_SIGNATURES = (
    (UTF32_LE_BOM, "utf-32-le", "utf32_le_bom"),
    (UTF32_BE_BOM, "utf-32-be", "utf32_be_bom"),
    (UTF16_LE_BOM, "utf-16-le", "utf16_le_bom"),
    (UTF16_BE_BOM, "utf-16-be", "utf16_be_bom"),
    (UTF8_BOM, "utf-8", "utf8_bom"),
)

MOJIBAKE_SIGNATURES = ("锟斤拷", "烫烫烫", "屯屯屯", "锘?")
LATIN1_EXT_RUN = re.compile(r"[\u00a1-\u00ff]{3,}")
UTF8_AS_LATIN1_PAIR = re.compile(r"[\u00c2-\u00c3][\u00a0-\u00bf]")

NAMED_RE = re.compile(r"%[A-Za-z][A-Za-z0-9_]*%")
PRINTF_RE = re.compile(
    r"%(?:(?P<pos>[1-9]\d*)\$)?"
    r"(?P<flags>[-+#0 ]*)"
    r"(?P<width>\*|\d+)?"
    r"(?:\.(?P<prec>\*|\d+))?"
    r"(?P<len>hh|h|ll|l|j|z|t|L)?"
    r"(?P<conv>[diuoxXfFeEgGaAcspn])"
)
CSHARP_RE = re.compile(r"\{(?P<index>\d+)(?:,(?P<align>-?\d+))?(?::(?P<fmt>[^}{}]+))?\}")
PERCENT_FOLLOW_NON_SPEC = re.compile(r"^(?:$|\s|[^A-Za-z0-9_.*+\-#$%])")
PRECEDING_DIGIT = re.compile(r"[0-9][ \t]*$")

PRINTF_TYPE_MAP = {
    "d": "int", "i": "int",
    "u": "uint", "o": "uint", "x": "uint", "X": "uint",
    "f": "float", "F": "float", "e": "float", "E": "float",
    "g": "float", "G": "float", "a": "float", "A": "float",
    "s": "str", "c": "char", "p": "ptr", "n": "count_ptr",
}


class EncodingPollutionError(ValueError):
    """Raised when text or byte streams contain encoding pollution or mojibake."""


class PlaceholderParityError(ValueError):
    """Raised when placeholder signatures fail syntax or parity validation."""


@dataclass(frozen=True)
class PrintfSpec:
    raw: str
    position: int | None
    flags: str
    width: str
    precision: str
    length: str
    conversion: str
    type_family: str
    dynamic_width: bool
    dynamic_precision: bool

    def canonical_type(self) -> tuple[str, str, bool, bool]:
        return (self.type_family, self.length, self.dynamic_width, self.dynamic_precision)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class CSharpSpec:
    raw: str
    index: int
    alignment: str | None
    format_spec: str | None

    def canonical_format(self) -> tuple[str | None, str | None]:
        return (self.alignment, self.format_spec)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PlaceholderSignature:
    named: list[str] = field(default_factory=list)
    named_percent_suffixes: list[str] = field(default_factory=list)
    escaped_percent_count: int = 0
    escaped_open_brace_count: int = 0
    escaped_close_brace_count: int = 0
    printf_specs: list[PrintfSpec] = field(default_factory=list)
    csharp_specs: list[CSharpSpec] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _classify_codepoint(cp, *, allow_newline, allow_whitespace_controls=False):
    if 0xD800 <= cp <= 0xDFFF:
        return "lone_surrogate"
    if cp == 0xFFFD:
        return "replacement_char"
    if cp == 0xFEFF:
        return "inline_bom"
    if 0x200B <= cp <= 0x200F:
        return "zero_width_format"
    if 0x202A <= cp <= 0x202E:
        return "bidi_override"
    if 0x2060 <= cp <= 0x206F:
        return "invisible_format"
    if allow_whitespace_controls and cp in (0x09, 0x0A, 0x0D):
        return None
    if cp == 0x0A and allow_newline:
        return None
    if cp <= 0x1F or cp == 0x7F:
        return "c0_control"
    if 0x80 <= cp <= 0x9F:
        return "c1_control"
    if 0xE000 <= cp <= 0xF8FF:
        return "private_use_area"
    return None


def _check_roundtrip(text):
    for encoding in ("utf-8", "utf-16-le"):
        try:
            rebuilt = text.encode(encoding, errors="strict").decode(encoding, errors="strict")
        except UnicodeError as exc:
            raise EncodingPollutionError(f"Encoding round-trip failed ({encoding}): {exc}") from exc
        if rebuilt != text:
            raise EncodingPollutionError(f"Encoding round-trip mismatch ({encoding})")


def _collect_mojibake_issues(text):
    issues = []
    for signature in MOJIBAKE_SIGNATURES:
        idx = text.find(signature)
        if idx != -1:
            issues.append({
                "kind": "mojibake_signature",
                "offset": idx,
                "detail": f"Pollution [mojibake_signature] at index {idx}: {signature!r}",
            })
    for match in LATIN1_EXT_RUN.finditer(text):
        segment = match.group(0)
        if not all(ch == "\u00b7" for ch in segment):
            issues.append({
                "kind": "mojibake_latin1_run",
                "offset": match.start(),
                "detail": f"Pollution [mojibake_latin1_run] at index {match.start()}: {segment!r}",
            })
    pair_match = UTF8_AS_LATIN1_PAIR.search(text)
    if pair_match is not None:
        issues.append({
            "kind": "mojibake_utf8_latin1",
            "offset": pair_match.start(),
            "detail": f"Pollution [mojibake_utf8_latin1] at index {pair_match.start()}: {pair_match.group(0)!r}",
        })
    return issues


def _collect_text_cleanliness_issues(text, *, allow_newline=False, allow_whitespace_controls=False):
    issues = []
    for idx, ch in enumerate(text):
        cp = ord(ch)
        kind = _classify_codepoint(
            cp,
            allow_newline=allow_newline,
            allow_whitespace_controls=allow_whitespace_controls,
        )
        if kind is not None:
            issues.append({
                "kind": kind,
                "offset": idx,
                "detail": f"Pollution [{kind}] at index {idx}: U+{cp:04X}",
            })
    issues.extend(_collect_mojibake_issues(text))
    return issues


def check_text_cleanliness(text, *, allow_newline=False, allow_whitespace_controls=False):
    if not isinstance(text, str):
        raise EncodingPollutionError("Text cleanliness check requires str input")
    issues = _collect_text_cleanliness_issues(
        text,
        allow_newline=allow_newline,
        allow_whitespace_controls=allow_whitespace_controls,
    )
    if issues:
        raise EncodingPollutionError(issues[0]["detail"])
    _check_roundtrip(text)
    return text


def find_encoding_violations(value, *, forbid_quote=False, allow_newline=False):
    if not isinstance(value, str):
        return ["non_string_value"]
    reasons = []
    seen = set()

    def _add(reason):
        if reason not in seen:
            seen.add(reason)
            reasons.append(reason)

    for item in _collect_text_cleanliness_issues(value, allow_newline=allow_newline):
        _add(item["kind"])
    try:
        _check_roundtrip(value)
    except EncodingPollutionError:
        _add("encoding_roundtrip_failed")
    if "\u25a1" in value:
        _add("tofu_box")
    if forbid_quote and '"' in value:
        _add("unescaped_quote")
    return reasons


def _detect_bom(data):
    for prefix, bom_name, issue_kind in BOM_SIGNATURES:
        if data.startswith(prefix):
            return prefix, bom_name, issue_kind
    return b"", None, None


def _collect_invalid_utf8_spans(data):
    spans = []
    pos = 0
    length = len(data)
    while pos < length:
        if data[pos] < 0x80:
            pos += 1
            continue
        run_end = pos
        while run_end < length and data[run_end] >= 0x80:
            run_end += 1
        try:
            data[pos:run_end].decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            spans.append((pos + exc.start, run_end))
        pos = run_end
    return spans


def _spans_decode_with(data, spans, encoding):
    for start, end in spans:
        chunk = data[start:end]
        if not chunk:
            continue
        try:
            chunk.decode(encoding, errors="strict")
        except UnicodeDecodeError:
            return False
    return True


def _probe_legacy_encodings(data, spans):
    matched = []
    for enc in ("cp949", "gbk"):
        try:
            data.decode(enc, errors="strict")
            matched.append(enc)
            continue
        except UnicodeDecodeError:
            pass
        if spans and _spans_decode_with(data, spans, enc):
            matched.append(enc)
    return matched


def _audit_leading_bom(prefix, bom_name, issue_kind, payload, expected_codec, allow_leading_utf8_bom):
    second_prefix, second_bom, _ = _detect_bom(payload)
    if second_prefix:
        merged = f"double-{bom_name}" if second_bom == bom_name else "double-bom"
        return merged, [{
            "kind": "double_bom",
            "offset": len(prefix),
            "detail": f"Consecutive BOMs: {bom_name} followed by {second_bom}",
        }]
    if bom_name == "utf-8" and not allow_leading_utf8_bom:
        return bom_name, [{
            "kind": "unexpected_utf8_bom",
            "offset": 0,
            "detail": "Leading UTF-8 BOM is disallowed",
        }]
    if bom_name != expected_codec:
        return bom_name, [{
            "kind": issue_kind,
            "offset": 0,
            "detail": f"BOM {bom_name} conflicts with expected {expected_codec}",
        }]
    return bom_name, []


def _audit_bom_and_payload(data, expected_codec, allow_leading_utf8_bom):
    issues = []
    prefix, bom_name, issue_kind = _detect_bom(data)
    payload = data[len(prefix):]
    if prefix:
        bom_name, leading_issues = _audit_leading_bom(
            prefix, bom_name, issue_kind, payload, expected_codec, allow_leading_utf8_bom
        )
        issues.extend(leading_issues)
    inline_pos = payload.find(UTF8_BOM)
    if expected_codec == "utf-8" and inline_pos != -1 and not (prefix and inline_pos == 0):
        issues.append({
            "kind": "inline_bom",
            "offset": len(prefix) + inline_pos,
            "detail": "Inline UTF-8 BOM found inside byte stream",
        })
    return bom_name, payload, issues


def _diagnose_decode_failure(payload, decode_codec, exc):
    issue_kind = "invalid_utf8_bytes" if decode_codec == "utf-8" else "invalid_encoded_bytes"
    issues = [{"kind": issue_kind, "offset": exc.start, "detail": str(exc)}]
    if decode_codec != "utf-8":
        return f"invalid-{decode_codec}", issues
    spans = _collect_invalid_utf8_spans(payload)
    legacy = _probe_legacy_encodings(payload, spans)
    if not legacy:
        return "invalid-utf-8", issues
    detected = legacy[0] if len(legacy) == 1 else "mixed-cp949-gbk"
    issues.append({
        "kind": "suspected_cp949_or_gbk",
        "offset": exc.start,
        "detail": f"Invalid UTF-8 bytes match legacy encoding(s): {', '.join(legacy)}",
    })
    return detected, issues


def _decode_and_check_roundtrip(payload, decode_codec, initial_detected):
    try:
        decoded = payload.decode(decode_codec, errors="strict")
    except UnicodeDecodeError as exc:
        detected, issues = _diagnose_decode_failure(payload, decode_codec, exc)
        return False, detected, issues, None
    reversible = decoded.encode(decode_codec, errors="strict") == payload
    if reversible:
        return True, initial_detected, [], decoded
    return False, initial_detected, [{
        "kind": "non_reversible_roundtrip",
        "offset": 0,
        "detail": f"Byte stream is not round-trip reversible under {decode_codec}",
    }], decoded


def audit_raw_bytes(raw_bytes, expected_encoding="utf-8", *, allow_leading_utf8_bom=True):
    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise EncodingPollutionError("audit_raw_bytes requires bytes or bytearray input")
    data = bytes(raw_bytes)
    expected_codec = codecs.lookup(expected_encoding).name
    bom_name, payload, issues = _audit_bom_and_payload(data, expected_codec, allow_leading_utf8_bom)
    detected = bom_name if bom_name and bom_name != "utf-8" else expected_codec
    if bom_name == "utf-8":
        detected = "utf-8-sig"
    if expected_codec == "utf-8" and not bom_name and b"\x00" in payload:
        issues.append({
            "kind": "null_byte_in_utf8",
            "offset": payload.find(b"\x00"),
            "detail": "NUL byte detected in UTF-8 stream (possible BOM-less UTF-16)",
        })
    is_wide_bom = bool(bom_name and bom_name.startswith(("utf-16", "utf-32")))
    decode_codec = bom_name if is_wide_bom else expected_codec
    reversible, detected, decode_issues, decoded = _decode_and_check_roundtrip(
        payload, decode_codec, detected
    )
    issues.extend(decode_issues)
    if decoded is not None:
        existing_kinds = {item["kind"] for item in issues}
        for item in _collect_text_cleanliness_issues(decoded, allow_whitespace_controls=True):
            if item["kind"] == "inline_bom" and "inline_bom" in existing_kinds:
                continue
            issues.append(item)
    bom_mismatch = any(
        item["kind"] in ("utf16_le_bom", "utf16_be_bom", "utf32_le_bom", "utf32_be_bom")
        for item in issues
    )
    return {
        "ok": len(issues) == 0,
        "expected_encoding": expected_codec,
        "detected_encoding": detected,
        "bom": bom_name,
        "reversible": reversible and not bom_mismatch,
        "issues": issues,
    }


def _build_printf_spec(match: re.Match) -> PrintfSpec:
    pos_text = match.group("pos")
    width = match.group("width") or ""
    prec = match.group("prec") or ""
    conv = match.group("conv")
    return PrintfSpec(
        raw=match.group(0),
        position=int(pos_text) if pos_text else None,
        flags=match.group("flags") or "",
        width=width,
        precision=prec,
        length=match.group("len") or "",
        conversion=conv,
        type_family=PRINTF_TYPE_MAP[conv],
        dynamic_width=(width == "*"),
        dynamic_precision=(prec == "*"),
    )


def _scan_percent(text: str, pos: int, sig: PlaceholderSignature, last_named: tuple[int, str]) -> tuple[int, tuple[int, str]]:
    if pos + 1 < len(text) and text[pos + 1] == "%":
        sig.escaped_percent_count += 1
        return pos + 2, (-1, "")
    named_match = NAMED_RE.match(text, pos)
    if named_match:
        token = named_match.group(0)
        sig.named.append(token)
        return named_match.end(), (named_match.end(), token)
    after = text[pos + 1:]
    if pos == last_named[0] and PERCENT_FOLLOW_NON_SPEC.match(after):
        sig.named_percent_suffixes.append(f"{last_named[1]}%")
        return pos + 1, (-1, "")
    if PERCENT_FOLLOW_NON_SPEC.match(after) and PRECEDING_DIGIT.search(text[:pos]):
        return pos + 1, (-1, "")
    printf_match = PRINTF_RE.match(text, pos)
    if printf_match:
        sig.printf_specs.append(_build_printf_spec(printf_match))
        return printf_match.end(), (-1, "")
    sig.errors.append(f"Malformed percent placeholder at index {pos}: {text[pos:pos + 8]!r}")
    return pos + 1, (-1, "")


def _scan_brace(text: str, pos: int, sig: PlaceholderSignature) -> int:
    if text[pos] == "{":
        if pos + 1 < len(text) and text[pos + 1] == "{":
            sig.escaped_open_brace_count += 1
            return pos + 2
        match = CSHARP_RE.match(text, pos)
        if match:
            sig.csharp_specs.append(
                CSharpSpec(
                    raw=match.group(0),
                    index=int(match.group("index")),
                    alignment=match.group("align"),
                    format_spec=match.group("fmt"),
                )
            )
            return match.end()
        sig.errors.append(f"Unclosed or invalid '{{' placeholder at index {pos}: {text[pos:pos + 12]!r}")
        return pos + 1
    if pos + 1 < len(text) and text[pos + 1] == "}":
        sig.escaped_close_brace_count += 1
        return pos + 2
    sig.errors.append(f"Unmatched '}}' placeholder at index {pos}: {text[max(0, pos - 4):pos + 8]!r}")
    return pos + 1


def _validate_printf_consistency(sig: PlaceholderSignature) -> None:
    if not sig.printf_specs:
        return
    positional = [spec for spec in sig.printf_specs if spec.position is not None]
    sequential = [spec for spec in sig.printf_specs if spec.position is None]
    if positional and sequential:
        sig.errors.append("Mixed positional and sequential printf placeholders are not allowed")
        return
    if not positional:
        return
    by_pos: dict[int, tuple[str, str, bool, bool]] = {}
    for spec in positional:
        assert spec.position is not None
        canonical = spec.canonical_type()
        existing = by_pos.get(spec.position)
        if existing is not None and existing != canonical:
            sig.errors.append(
                f"Conflicting types for printf position %{spec.position}$: {existing} vs {canonical}"
            )
        by_pos[spec.position] = canonical
    missing = sorted(set(range(1, max(by_pos) + 1)) - set(by_pos))
    if missing:
        sig.errors.append(f"Non-contiguous printf positional indices, missing: {missing}")


def extract_placeholder_signature(text: str) -> PlaceholderSignature:
    sig = PlaceholderSignature()
    if not isinstance(text, str):
        return sig
    pos = 0
    length = len(text)
    last_named = (-1, "")
    while pos < length:
        ch = text[pos]
        if ch == "%":
            pos, last_named = _scan_percent(text, pos, sig, last_named)
        elif ch in "{}":
            pos = _scan_brace(text, pos, sig)
            last_named = (-1, "")
        else:
            pos += 1
    _validate_printf_consistency(sig)
    return sig


def placeholder_signature(text):
    return extract_placeholder_signature(text).to_dict()


def _compare_printf(src: PlaceholderSignature, tgt: PlaceholderSignature, allow_positional_reorder: bool) -> list[str]:
    issues: list[str] = []
    src_pos = [spec for spec in src.printf_specs if spec.position is not None]
    tgt_pos = [spec for spec in tgt.printf_specs if spec.position is not None]
    if bool(src_pos) != bool(tgt_pos):
        return ["Printf placeholder style mismatch (positional vs sequential)"]
    if not src_pos:
        src_seq = [spec.canonical_type() for spec in src.printf_specs]
        tgt_seq = [spec.canonical_type() for spec in tgt.printf_specs]
        if src_seq != tgt_seq:
            issues.append(f"Sequential printf signature mismatch: expected {src_seq}, got {tgt_seq}")
        return issues
    src_map = {spec.position: spec.canonical_type() for spec in src_pos}
    tgt_map = {spec.position: spec.canonical_type() for spec in tgt_pos}
    if src_map != tgt_map:
        issues.append(f"Positional printf signature mismatch: expected {src_map}, got {tgt_map}")
    elif not allow_positional_reorder:
        src_order = [(spec.position, spec.canonical_type()) for spec in src_pos]
        tgt_order = [(spec.position, spec.canonical_type()) for spec in tgt_pos]
        if src_order != tgt_order:
            issues.append(f"Positional printf order mismatch: expected {src_order}, got {tgt_order}")
    return issues


def _compare_csharp(src: PlaceholderSignature, tgt: PlaceholderSignature, allow_positional_reorder: bool) -> list[str]:
    issues: list[str] = []
    src_by_idx: dict[int, Counter] = {}
    tgt_by_idx: dict[int, Counter] = {}
    for spec in src.csharp_specs:
        src_by_idx.setdefault(spec.index, Counter())[spec.canonical_format()] += 1
    for spec in tgt.csharp_specs:
        tgt_by_idx.setdefault(spec.index, Counter())[spec.canonical_format()] += 1
    if src_by_idx != tgt_by_idx:
        issues.append(f"C# placeholder mismatch: expected {src_by_idx}, got {tgt_by_idx}")
    elif not allow_positional_reorder:
        src_seq = [(spec.index, spec.canonical_format()) for spec in src.csharp_specs]
        tgt_seq = [(spec.index, spec.canonical_format()) for spec in tgt.csharp_specs]
        if src_seq != tgt_seq:
            issues.append(f"C# placeholder order mismatch: expected {src_seq}, got {tgt_seq}")
    return issues


def _compare_named_and_escapes(src: PlaceholderSignature, tgt: PlaceholderSignature, allow_positional_reorder: bool) -> list[str]:
    issues: list[str] = []
    cmp_fn = Counter if allow_positional_reorder else list
    if cmp_fn(src.named) != cmp_fn(tgt.named):
        issues.append(f"Named placeholder mismatch: expected {src.named}, got {tgt.named}")
    if cmp_fn(src.named_percent_suffixes) != cmp_fn(tgt.named_percent_suffixes):
        issues.append(
            f"Named percent suffix mismatch: expected {src.named_percent_suffixes}, got {tgt.named_percent_suffixes}"
        )
    escape_checks = [
        ("%%", src.escaped_percent_count, tgt.escaped_percent_count),
        ("{{", src.escaped_open_brace_count, tgt.escaped_open_brace_count),
        ("}}", src.escaped_close_brace_count, tgt.escaped_close_brace_count),
    ]
    for token, expected, actual in escape_checks:
        if expected != actual:
            issues.append(f"Escaped {token!r} count mismatch: expected {expected}, got {actual}")
    return issues


def collect_placeholder_parity_issues(
    source_text: str,
    target_text: str,
    *,
    allow_positional_reorder: bool = True,
) -> tuple[list[str], PlaceholderSignature, PlaceholderSignature]:
    src = extract_placeholder_signature(source_text)
    tgt = extract_placeholder_signature(target_text)
    issues: list[str] = []
    for err in src.errors:
        issues.append(f"Source placeholder syntax error: {err}")
    for err in tgt.errors:
        issues.append(f"Target placeholder syntax error: {err}")
    issues.extend(_compare_printf(src, tgt, allow_positional_reorder))
    issues.extend(_compare_csharp(src, tgt, allow_positional_reorder))
    issues.extend(_compare_named_and_escapes(src, tgt, allow_positional_reorder))
    return issues, src, tgt


def assert_placeholder_parity(
    source_text: str,
    target_text: str,
    *,
    allow_positional_reorder: bool = True,
) -> None:
    issues, _, _ = collect_placeholder_parity_issues(
        source_text, target_text, allow_positional_reorder=allow_positional_reorder
    )
    if issues:
        raise PlaceholderParityError("Placeholder signature mismatch: " + "; ".join(issues))


def audit_trilingual_placeholders(
    ko_text: str,
    en_text: str,
    zh_text: str,
    *,
    entry_id: str = "",
    allow_positional_reorder: bool = True,
) -> dict:
    ko_zh_issues, ko_sig, zh_sig = collect_placeholder_parity_issues(
        ko_text, zh_text, allow_positional_reorder=allow_positional_reorder
    )
    en_zh_issues, en_sig, _ = collect_placeholder_parity_issues(
        en_text, zh_text, allow_positional_reorder=allow_positional_reorder
    )
    ko_en_issues, _, _ = collect_placeholder_parity_issues(
        ko_text, en_text, allow_positional_reorder=allow_positional_reorder
    )
    all_issues = [f"[ko->zh] {msg}" for msg in ko_zh_issues]
    all_issues.extend(f"[en->zh] {msg}" for msg in en_zh_issues)
    all_issues.extend(f"[ko->en] {msg}" for msg in ko_en_issues)
    return {
        "entry_id": entry_id,
        "status": "CRITICAL" if all_issues else "OK",
        "issues": all_issues,
        "ko_vs_zh": ko_zh_issues,
        "en_vs_zh": en_zh_issues,
        "ko_vs_en": ko_en_issues,
        "signatures": {"ko": ko_sig.to_dict(), "en": en_sig.to_dict(), "zh": zh_sig.to_dict()},
    }


def audit_fontconfig_line(
    source_text: str,
    target_text: str,
    *,
    key: str = "",
    kind: str = "translation",
    allow_positional_reorder: bool = True,
) -> dict:
    control = source_text
    issues: list[str] = []
    if kind == "escape":
        if source_text.count(r"\\n") != 1:
            issues.append("Expected exactly one redundant escape in source")
        control = source_text.replace(r"\\n", r"\n")
    if HANGUL.search(target_text):
        issues.append("Target contains residual Hangul characters")
    if "\r" in target_text or "\n" in target_text:
        issues.append("Target contains raw CR/LF line breaks")
    if MARKUP_AND_ESCAPE_RE.findall(control) != MARKUP_AND_ESCAPE_RE.findall(target_text):
        issues.append("Markup or escape sequence mismatch")
    parity_issues, src_sig, tgt_sig = collect_placeholder_parity_issues(
        control, target_text, allow_positional_reorder=allow_positional_reorder
    )
    issues.extend(parity_issues)
    return {
        "key": key,
        "kind": kind,
        "status": "CRITICAL" if issues else "OK",
        "issues": issues,
        "source_signature": src_sig.to_dict(),
        "target_signature": tgt_sig.to_dict(),
    }


def audit_catalog_edit(key: str, edit) -> dict:
    issues: list[str] = []
    if not SHA256_HEX.match(getattr(edit, "line_sha256", "")):
        issues.append("Invalid line_sha256 digest")
    start = getattr(edit, "start", -1)
    stop = getattr(edit, "stop", -1)
    if not (isinstance(start, int) and isinstance(stop, int) and 0 <= start < stop):
        issues.append(f"Invalid edit slice bounds: [{start}, {stop})")
    replacement = getattr(edit, "replacement", "")
    if HANGUL.search(replacement):
        issues.append("Replacement contains residual Hangul characters")
    if "\r" in replacement or "\n" in replacement:
        issues.append("Replacement contains raw CR/LF line breaks")
    sig = extract_placeholder_signature(replacement)
    issues.extend(sig.errors)
    return {
        "key": key,
        "kind": getattr(edit, "kind", ""),
        "status": "CRITICAL" if issues else "OK",
        "issues": issues,
        "signature": sig.to_dict(),
    }


def audit_static_corpus() -> dict:
    from . import catalog, direct

    catalog_reports = [audit_catalog_edit(key, edit) for key, edit in sorted(catalog.EDITS.items())]
    direct_failures = []
    entries = direct.dictionary()
    for digest, text in sorted(entries.items()):
        sig = extract_placeholder_signature(text)
        if sig.errors:
            direct_failures.append({"digest": digest, "text": text, "errors": sig.errors})
    catalog_failures = [report for report in catalog_reports if report["status"] != "OK"]
    return {
        "status": "CRITICAL" if (catalog_failures or direct_failures) else "OK",
        "catalog_checked": len(catalog_reports),
        "catalog_failures": catalog_failures,
        "direct_checked": len(entries),
        "direct_failures": direct_failures,
    }


def _is_blank(value):
    return not isinstance(value, str) or not value.strip()


def _is_punctuation_only(value):
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if not stripped:
        return False
    return all(unicodedata.category(ch)[0] in ("P", "S") for ch in stripped if not ch.isspace())


def _has_untranslated_placeholder(value):
    if not isinstance(value, str):
        return False
    return bool(QUESTION_RUN.search(value) or UNRESOLVED_UI.search(value))


def _validate_single_edit(key, edit):
    reasons = []
    if _is_blank(key):
        reasons.append("blank_key")
    else:
        reasons.extend(find_encoding_violations(key, forbid_quote=False))
    if not isinstance(edit.line_sha256, str) or not SHA256_HEX.fullmatch(edit.line_sha256):
        reasons.append("invalid_line_sha256")
    if not (isinstance(edit.start, int) and isinstance(edit.stop, int) and 0 <= edit.start < edit.stop):
        reasons.append("invalid_span")
    if not isinstance(edit.replacement, str):
        reasons.append("non_string_replacement")
    else:
        if HANGUL.search(edit.replacement):
            reasons.append("hangul_residual")
        if QUESTION_RUN.search(edit.replacement):
            reasons.append("untranslated_placeholder")
        reasons.extend(find_encoding_violations(edit.replacement, forbid_quote=False))
        reasons.extend(extract_placeholder_signature(edit.replacement).errors)
    if edit.kind not in VALID_EDIT_KINDS:
        reasons.append("invalid_edit_kind")
    return reasons


def _audit_catalog_edits(edits, source_sha256):
    source_valid = isinstance(source_sha256, str) and bool(SHA256_HEX.fullmatch(source_sha256))
    issues = []
    for key in sorted(edits):
        reasons = _validate_single_edit(key, edits[key])
        if reasons:
            issues.append({"key": key, "reasons": reasons})
    return source_valid, issues


def _scan_word_module(module_name, words, seen_by_key, findings):
    for key in sorted(words):
        value = words[key]
        seen_by_key.setdefault(key, []).append(module_name)
        if not isinstance(key, str) or not SHA256_HEX.fullmatch(key):
            findings["invalid_sha256_keys"].append({"module": module_name, "key": key})
        if _is_blank(value):
            findings["blank_values"].append({"module": module_name, "key": key})
            continue
        if HANGUL.search(value):
            findings["hangul_residuals"].append({"module": module_name, "key": key})
        enc_issues = find_encoding_violations(value, forbid_quote=True)
        if enc_issues:
            findings["encoding_violations"].append({"module": module_name, "key": key, "reasons": enc_issues})
        if _has_untranslated_placeholder(value):
            findings["untranslated_placeholders"].append({"module": module_name, "key": key})
        elif _is_punctuation_only(value):
            findings["punctuation_only_values"].append({"module": module_name, "key": key})
        ph_errors = extract_placeholder_signature(value).errors
        if ph_errors:
            findings["placeholder_errors"].append({"module": module_name, "key": key, "errors": ph_errors})


def audit_static_words_corpus(modules=None, edits=None, source_sha256=None):
    module_list = STATIC_WORD_MODULES if modules is None else modules
    if edits is None or source_sha256 is None:
        from . import catalog
        edit_map = catalog.EDITS if edits is None else edits
        src_sha = catalog.SOURCE_SHA256 if source_sha256 is None else source_sha256
    else:
        edit_map = edits
        src_sha = source_sha256

    seen_by_key = {}
    by_module = {}
    findings = {
        "invalid_sha256_keys": [],
        "blank_values": [],
        "hangul_residuals": [],
        "encoding_violations": [],
        "untranslated_placeholders": [],
        "punctuation_only_values": [],
        "placeholder_errors": [],
    }
    for module_name, words in module_list:
        by_module[module_name] = len(words)
        _scan_word_module(module_name, words, seen_by_key, findings)

    duplicate_keys = [
        {"key": key, "modules": mods}
        for key, mods in sorted(seen_by_key.items())
        if len(mods) > 1
    ]
    source_sha256_valid, catalog_issues = _audit_catalog_edits(edit_map, src_sha)
    total_entries = sum(by_module.values())
    issue_count = (
        sum(len(items) for items in findings.values())
        + len(duplicate_keys)
        + len(catalog_issues)
        + (0 if source_sha256_valid else 1)
    )
    return {
        "total_entries": total_entries,
        "unique_keys": len(seen_by_key),
        "expected_entries": EXPECTED_STATIC_WORD_COUNT,
        "by_module": by_module,
        "catalog_edits_count": len(edit_map),
        "catalog_source_sha256_valid": source_sha256_valid,
        "duplicate_keys": duplicate_keys,
        "catalog_issues": catalog_issues,
        "issue_count": issue_count,
        **findings,
    }


def _scan_target_values(target_map):
    empty_or_whitespace = []
    hangul_residual = []
    encoding_issues = []
    untranslated_placeholders = []
    for key in sorted(target_map):
        val = target_map[key]
        if _is_blank(val):
            empty_or_whitespace.append(key)
            continue
        if HANGUL.search(val):
            hangul_residual.append(key)
        reasons = find_encoding_violations(val)
        if reasons:
            encoding_issues.append({"key": key, "reasons": reasons})
        if _has_untranslated_placeholder(val):
            untranslated_placeholders.append(key)
    return empty_or_whitespace, hangul_residual, encoding_issues, untranslated_placeholders


def _pair_placeholder_issues(source_val, target_val):
    src_text = source_val if isinstance(source_val, str) else ""
    tgt_text = target_val if isinstance(target_val, str) else ""
    issues, src_sig, tgt_sig = collect_placeholder_parity_issues(src_text, tgt_text)
    src_tags = sorted(TAG_TOKEN.findall(src_text))
    tgt_tags = sorted(TAG_TOKEN.findall(tgt_text))
    if src_tags != tgt_tags:
        issues.append(f"Markup tag mismatch: expected {src_tags}, got {tgt_tags}")
    return issues, src_sig, tgt_sig


def reconcile_dictionaries(source_map, target_map):
    source_keys = set(source_map.keys())
    target_keys = set(target_map.keys())
    missing_in_target = sorted(source_keys - target_keys)
    orphan_in_target = sorted(target_keys - source_keys)
    common_keys = sorted(source_keys & target_keys)

    empty_or_whitespace, hangul_residual, encoding_issues, untranslated_placeholders = (
        _scan_target_values(target_map)
    )
    placeholder_mismatch = []
    for key in common_keys:
        issues, src_sig, tgt_sig = _pair_placeholder_issues(source_map[key], target_map[key])
        if issues:
            placeholder_mismatch.append({
                "key": key,
                "source": src_sig.to_dict(),
                "target": tgt_sig.to_dict(),
                "issues": issues,
            })
    issue_count = (
        len(missing_in_target) + len(orphan_in_target) + len(empty_or_whitespace)
        + len(hangul_residual) + len(placeholder_mismatch)
        + len(encoding_issues) + len(untranslated_placeholders)
    )
    return {
        "summary": {
            "source_count": len(source_map), "target_count": len(target_map),
            "common_count": len(common_keys), "missing_in_target_count": len(missing_in_target),
            "orphan_in_target_count": len(orphan_in_target),
            "empty_or_whitespace_count": len(empty_or_whitespace),
            "hangul_residual_count": len(hangul_residual),
            "placeholder_mismatch_count": len(placeholder_mismatch),
            "encoding_issues_count": len(encoding_issues),
            "untranslated_placeholders_count": len(untranslated_placeholders),
            "issue_count": issue_count,
        },
        "issue_count": issue_count,
        "missing_in_target": missing_in_target,
        "orphan_in_target": orphan_in_target,
        "empty_or_whitespace": empty_or_whitespace,
        "hangul_residual": hangul_residual,
        "placeholder_mismatch": placeholder_mismatch,
        "encoding_issues": encoding_issues,
        "untranslated_placeholders": untranslated_placeholders,
    }


def _collect_trilingual_placeholder_mismatches(ko_map, en_map, zh_map):
    all_keys = sorted(set(ko_map) | set(en_map) | set(zh_map))
    mismatches = []
    for key in all_keys:
        present = {}
        if key in ko_map:
            present["ko"] = ko_map[key]
        if key in en_map:
            present["en"] = en_map[key]
        if key in zh_map:
            present["zh"] = zh_map[key]
        if len(present) < 2:
            continue
        sigs = {}
        pair_issues = []
        for left, right in (("ko", "zh"), ("en", "zh"), ("ko", "en")):
            if left in present and right in present:
                issues, left_sig, right_sig = _pair_placeholder_issues(present[left], present[right])
                sigs.setdefault(left, left_sig.to_dict())
                sigs.setdefault(right, right_sig.to_dict())
                pair_issues.extend(f"[{left}->{right}] {msg}" for msg in issues)
        if pair_issues:
            mismatches.append({
                "key": key,
                "ko": sigs.get("ko"),
                "en": sigs.get("en"),
                "zh": sigs.get("zh"),
                "issues": pair_issues,
            })
    return mismatches


def _collect_trilingual_encoding_violations(ko_map, en_map, zh_map):
    violations = []
    locale_maps = (("ko", ko_map), ("en", en_map), ("zh", zh_map))
    all_keys = sorted(set(ko_map) | set(en_map) | set(zh_map))
    for key in all_keys:
        for locale, mapping in locale_maps:
            if key not in mapping or _is_blank(mapping[key]):
                continue
            reasons = find_encoding_violations(mapping[key])
            if reasons:
                violations.append({"key": key, "locale": locale, "reasons": reasons})
    return violations


def _build_trilingual_summary(ko_map, en_map, zh_map, reference_keys, report_parts):
    blank_total = sum(len(items) for items in report_parts["blank_values"].values())
    issue_count = (
        len(report_parts["missing_keys"]["zh_missing_from_reference"])
        + len(report_parts["missing_keys"]["en_missing_from_ko"])
        + len(report_parts["missing_keys"]["ko_missing_from_en"])
        + len(report_parts["orphan_keys"])
        + blank_total
        + len(report_parts["hangul_residuals"])
        + len(report_parts["placeholder_mismatches"])
        + len(report_parts["encoding_violations"])
        + len(report_parts["untranslated_placeholders"])
    )
    return issue_count, {
        "ko_count": len(ko_map),
        "en_count": len(en_map),
        "zh_count": len(zh_map),
        "reference_union_count": len(reference_keys),
        "zh_missing_from_reference_count": len(report_parts["missing_keys"]["zh_missing_from_reference"]),
        "orphan_keys_count": len(report_parts["orphan_keys"]),
        "blank_values_count": blank_total,
        "hangul_residuals_count": len(report_parts["hangul_residuals"]),
        "placeholder_mismatches_count": len(report_parts["placeholder_mismatches"]),
        "encoding_violations_count": len(report_parts["encoding_violations"]),
        "untranslated_placeholders_count": len(report_parts["untranslated_placeholders"]),
        "issue_count": issue_count,
    }


def reconcile_trilingual(ko_map, en_map, zh_map):
    ko_keys, en_keys, zh_keys = set(ko_map), set(en_map), set(zh_map)
    reference_keys = ko_keys | en_keys
    parts = {
        "missing_keys": {
            "zh_missing_from_ko": sorted(ko_keys - zh_keys),
            "zh_missing_from_en": sorted(en_keys - zh_keys),
            "zh_missing_from_reference": sorted(reference_keys - zh_keys),
            "en_missing_from_ko": sorted(ko_keys - en_keys),
            "ko_missing_from_en": sorted(en_keys - ko_keys),
        },
        "orphan_keys": sorted(zh_keys - reference_keys),
        "blank_values": {
            "ko": sorted(k for k, v in ko_map.items() if _is_blank(v)),
            "en": sorted(k for k, v in en_map.items() if _is_blank(v)),
            "zh": sorted(k for k, v in zh_map.items() if _is_blank(v)),
        },
        "hangul_residuals": sorted(k for k, v in zh_map.items() if isinstance(v, str) and HANGUL.search(v)),
        "placeholder_mismatches": _collect_trilingual_placeholder_mismatches(ko_map, en_map, zh_map),
        "encoding_violations": _collect_trilingual_encoding_violations(ko_map, en_map, zh_map),
        "untranslated_placeholders": sorted(k for k, v in zh_map.items() if _has_untranslated_placeholder(v)),
    }
    issue_count, summary = _build_trilingual_summary(ko_map, en_map, zh_map, reference_keys, parts)
    return {"summary": summary, "issue_count": issue_count, **parts}


def main() -> int:
    report = audit_static_corpus()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())
