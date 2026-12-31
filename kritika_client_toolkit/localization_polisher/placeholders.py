# 【模块职责】单遍词法解析 printf、C# 复合格式与命名变量占位符签名，比较已解析签名与调用顺序。
# 【上游入口与下游输出】供 direct.pair、catalog.validate_edits 及离线审计调用，输出结构化签名或参数差异。
# 【线程模型与不变量】纯函数无共享可变状态；不修改原版资源或写锁外模块；日常数值百分号零误报。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更词法或类型映射后必跑 localization_polisher 既有 51 项及 test_l155_* 全量单测。

from collections import Counter
from dataclasses import asdict, dataclass, field
import re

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
    "s": "str",
    "c": "char",
    "p": "ptr",
    "n": "count_ptr",
}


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
        spec = _build_printf_spec(printf_match)
        sig.printf_specs.append(spec)
        return printf_match.end(), (-1, "")
    snippet = text[pos:pos + 8]
    sig.errors.append(f"Malformed percent placeholder at index {pos}: {snippet!r}")
    return pos + 1, (-1, "")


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


def _scan_brace(text: str, pos: int, sig: PlaceholderSignature) -> int:
    ch = text[pos]
    if ch == "{":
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
    expected_indices = set(range(1, max(by_pos) + 1))
    missing = sorted(expected_indices - set(by_pos))
    if missing:
        sig.errors.append(f"Non-contiguous printf positional indices, missing: {missing}")


def extract_placeholder_signature(text: str) -> PlaceholderSignature:
    sig = PlaceholderSignature()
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


def _compare_printf(
    src: PlaceholderSignature,
    tgt: PlaceholderSignature,
    allow_positional_reorder: bool,
) -> list[str]:
    issues: list[str] = []
    src_pos = [spec for spec in src.printf_specs if spec.position is not None]
    tgt_pos = [spec for spec in tgt.printf_specs if spec.position is not None]
    if bool(src_pos) != bool(tgt_pos):
        issues.append("Printf placeholder style mismatch (positional vs sequential)")
        return issues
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


def _compare_csharp(
    src: PlaceholderSignature,
    tgt: PlaceholderSignature,
    allow_positional_reorder: bool,
) -> list[str]:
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


def _compare_named_and_escapes(
    src: PlaceholderSignature,
    tgt: PlaceholderSignature,
    allow_positional_reorder: bool,
) -> list[str]:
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


def compare_signatures(src: PlaceholderSignature, tgt: PlaceholderSignature,
                       allow_positional_reorder: bool = True) -> list[str]:
    issues: list[str] = []
    for err in src.errors:
        issues.append(f"Source placeholder syntax error: {err}")
    for err in tgt.errors:
        issues.append(f"Target placeholder syntax error: {err}")
    issues.extend(_compare_printf(src, tgt, allow_positional_reorder))
    issues.extend(_compare_csharp(src, tgt, allow_positional_reorder))
    issues.extend(_compare_named_and_escapes(src, tgt, allow_positional_reorder))
    return issues


def collect_placeholder_parity_issues(
    source_text: str,
    target_text: str,
    *,
    allow_positional_reorder: bool = True,
) -> tuple[list[str], PlaceholderSignature, PlaceholderSignature]:
    src = extract_placeholder_signature(source_text)
    tgt = extract_placeholder_signature(target_text)
    return compare_signatures(src, tgt, allow_positional_reorder), src, tgt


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
        raise ValueError("Placeholder signature mismatch: " + "; ".join(issues))
