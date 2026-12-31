# 【模块职责】L198 UI 本地化零遗漏独立发布铁闸，统一检测乱码、隐形/控制字符、按钮字形宽度溢出及核心结构缺陷。
# 【上游入口与下游输出】只读扫描 kritika123 791 条静态语料或外部 JSON 词表，输出确定性 JSON 审计报告与 0/1 退出码。
# 【线程模型与不变量】纯函数无全局可变状态，天然满足 200 路并发零冲突；绝不修改任何源资源或词表文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更规则后须运行 test_ui_localization_zero_missing_gate.py，确保 791 静态语料 0 误报。

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys
import unicodedata

DEFAULT_BUTTON_MAX_WIDTH = 24.0
ALLOWED_CONTROL_CODES = frozenset({0x09, 0x0A, 0x0D})
INVISIBLE_BIDI_CODES = frozenset(
    list(range(0x200B, 0x2010)) + list(range(0x202A, 0x202F)) + [0x2060]
)
GBK_MOJIBAKE_TOKENS = ("锟斤拷", "烫烫烫", "屯屯屯")
ALL_RULE_IDS = (
    "replacement_char",
    "illegal_control_char",
    "zero_width_or_bidi_char",
    "embedded_bom",
    "mojibake_gbk_utf8",
    "mojibake_latin1_utf8",
    "button_text_overflow",
    "missing_key",
    "empty_value",
    "hangul_residual",
    "untranslated_placeholder",
    "placeholder_mismatch",
    "unclosed_richtext_tag",
    "tofu_box",
)

_LATIN1_MOJIBAKE_RE = re.compile(
    r"(?:"
    r"\u00c3[\u0080-\u00bf\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u0192\u02c6\u02dc"
    r"\u2013-\u2026\u2030\u2039\u203a\u20ac\u2122]"
    r"|\u00c2[\u0080-\u00bf]"
    r"|\u00e2\u20ac[\u0098-\u009f\u00a0-\u00bf\u0152\u0153\u0160\u0161\u0178\u017d\u017e"
    r"\u0192\u02c6\u02dc\u2013-\u2026\u2030\u2039\u203a\u2122]"
    r"|\u00e2[\u0080-\u009f]"
    r"|\u00ef\u00bb\u00bf"
    r"|\u00f0\u0178"
    r"|(?:[\u00e4-\u00ef][\u0080-\u00bf\u0152\u0153\u0160\u0161\u0178\u017d\u017e"
    r"\u0192\u02c6\u02dc\u2013-\u2026\u2030\u2039\u203a\u20ac\u2122]{2})"
    r")"
)
_NON_ASCII_RUN_RE = re.compile(r"[^\x00-\x7f\ufffd]{3,}")
_RICHTEXT_TAG_RE = re.compile(
    r"</?(?:font\b[^<>]*|[A-Za-z][A-Za-z0-9_-]*(?:\s+[^<>]*)?)>"
)
_TAG_TOKEN_RE = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9_-]*)(?:\s+[^<>]*)?(/?)>")
_HANGUL_RE = re.compile(r"[\u1100-\u11ff\u3130-\u318f\ua960-\ua97f\uac00-\ud7a3\ud7b0-\ud7ff]")
_UNTRANSLATED_RE = re.compile(r"\?{3,}|\bUI_STRING_KEY_[A-Za-z0-9_]+\b|\bTODO\b")
_PLACEHOLDER_RE = re.compile(
    r"%[A-Za-z][A-Za-z0-9_]*%"
    r"|%(?:\d+\$)?[+-]?\d*(?:\.\d+)?[sdifuxX]"
    r"|\{[A-Za-z0-9_]+\}"
)
_BUTTON_KEY_RE = re.compile(
    r"(?:^|[._-])(?:btn|button|tab|label|confirm|cancel|submit|ok|close)(?:$|[._-])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class GateConfig:
    button_max_width: float = DEFAULT_BUTTON_MAX_WIDTH
    check_hangul: bool = True
    allow_deletion_patch: bool = True


@dataclass(frozen=True)
class LocaleEntry:
    key: str
    text: str
    category: str = "general"
    source: str = ""
    is_button: bool = False
    is_deletion_patch: bool = False
    max_width: float | None = None
    reference_text: str | None = None


@dataclass(frozen=True)
class GateViolation:
    rule: str
    key: str
    source: str
    detail: str
    snippet: str

    def to_dict(self) -> dict[str, str]:
        return {
            "rule": self.rule,
            "key": self.key,
            "source": self.source,
            "detail": self.detail,
            "snippet": self.snippet,
        }


def strip_richtext_tags(text: str) -> str:
    """剔除 <font ...> / </font> 等富文本标签，保留纯展示文本。"""
    return _RICHTEXT_TAG_RE.sub("", text)


def display_width(text: str) -> float:
    """基于 unicodedata.east_asian_width 计算视觉展示宽度（W/F=2.0，其余=1.0）。"""
    plain = strip_richtext_tags(text).replace("\r", "")
    lines = plain.split("\n")
    best = 0.0
    for line in lines:
        width = 0.0
        for ch in line:
            width += 2.0 if unicodedata.east_asian_width(ch) in ("W", "F") else 1.0
        if width > best:
            best = width
    return best


def placeholder_signature(text: str) -> list[str]:
    """提取并排序文本中的命名/printf/花括号占位符签名。"""
    return sorted(_PLACEHOLDER_RE.findall(text))


def detect_gbk_utf8_mojibake(text: str) -> str | None:
    """检出 GBK↔UTF-8 误解码乱码，返回命中片段或 None。"""
    for token in GBK_MOJIBAKE_TOKENS:
        if token in text:
            return token
    for match in _NON_ASCII_RUN_RE.finditer(text):
        chunk = match.group(0)
        decoded = _try_gb18030_to_utf8(chunk)
        if decoded is not None:
            return chunk[:16]
    return None


def _try_gb18030_to_utf8(chunk: str) -> str | None:
    try:
        raw = chunk.encode("gb18030")
    except UnicodeEncodeError:
        return None
    if len(raw) < 6:
        return None
    decoded = raw.decode("utf-8", errors="ignore")
    if decoded == chunk:
        return None
    cjk_count = sum(1 for ch in decoded if "\u4e00" <= ch <= "\u9fff")
    if cjk_count >= 2 and cjk_count * 3 >= len(raw) * 0.65:
        return decoded
    return None


def detect_latin1_utf8_mojibake(text: str) -> str | None:
    """检出明确的双/三字符 Latin-1↔UTF-8 错解序列，保留正常西文变音与中点。"""
    match = _LATIN1_MOJIBAKE_RE.search(text)
    return match.group(0) if match else None


def _check_character_cleanliness(entry: LocaleEntry) -> list[GateViolation]:
    violations: list[GateViolation] = []
    text = entry.text
    if "\ufffd" in text:
        violations.append(
            GateViolation("replacement_char", entry.key, entry.source, "发现 UTF-8 替换字符 U+FFFD", "\ufffd")
        )
    if "\ufeff" in text:
        violations.append(
            GateViolation("embedded_bom", entry.key, entry.source, "发现内嵌 BOM 字符 U+FEFF", "U+FEFF")
        )
    if "\u25a1" in text:
        violations.append(
            GateViolation("tofu_box", entry.key, entry.source, "发现缺字豆腐块 U+25A1", "\u25a1")
        )
    bad_ctrl = _find_illegal_controls(text)
    if bad_ctrl:
        violations.append(
            GateViolation("illegal_control_char", entry.key, entry.source, "发现非法 C0/C1 控制字符", ",".join(bad_ctrl))
        )
    bad_invis = _find_invisible_bidi(text)
    if bad_invis:
        violations.append(
            GateViolation("zero_width_or_bidi_char", entry.key, entry.source, "发现零宽或双向控制隐形字符", ",".join(bad_invis))
        )
    return violations


def _find_illegal_controls(text: str) -> list[str]:
    found: list[str] = []
    for ch in text:
        cp = ord(ch)
        if cp in ALLOWED_CONTROL_CODES:
            continue
        if cp < 0x20 or 0x7F <= cp <= 0x9F:
            found.append(f"U+{cp:04X}")
    return found


def _find_invisible_bidi(text: str) -> list[str]:
    return [f"U+{ord(ch):04X}" for ch in text if ord(ch) in INVISIBLE_BIDI_CODES]


def _check_mojibake(entry: LocaleEntry) -> list[GateViolation]:
    violations: list[GateViolation] = []
    gbk_hit = detect_gbk_utf8_mojibake(entry.text)
    if gbk_hit is not None:
        violations.append(
            GateViolation("mojibake_gbk_utf8", entry.key, entry.source, "疑似 GBK↔UTF-8 误解码乱码", gbk_hit)
        )
    latin1_hit = detect_latin1_utf8_mojibake(entry.text)
    if latin1_hit is not None:
        violations.append(
            GateViolation("mojibake_latin1_utf8", entry.key, entry.source, "疑似 Latin-1↔UTF-8 误解码乱码", latin1_hit)
        )
    return violations


def _is_button_slot(entry: LocaleEntry) -> bool:
    if entry.is_button or entry.max_width is not None:
        return True
    if entry.category in ("labels", "button"):
        return True
    if entry.category == "description" or "\n" in entry.text or "\\n" in entry.text:
        return False
    return bool(_BUTTON_KEY_RE.search(entry.key))


def _check_button_overflow(entry: LocaleEntry, config: GateConfig) -> list[GateViolation]:
    if not _is_button_slot(entry):
        return []
    limit = entry.max_width if entry.max_width is not None else config.button_max_width
    measured = display_width(entry.text)
    if measured <= limit:
        return []
    detail = f"按钮/短标签展示宽度 {measured:.1f} 超出上限 {limit:.1f}"
    return [GateViolation("button_text_overflow", entry.key, entry.source, detail, strip_richtext_tags(entry.text)[:32])]


def _has_unclosed_richtext_tag(text: str) -> bool:
    stripped = _RICHTEXT_TAG_RE.sub("", text)
    if "<" in stripped or ">" in stripped:
        return True
    stack: list[str] = []
    for is_close, name, is_self_close in _TAG_TOKEN_RE.findall(text):
        lower = name.lower()
        if is_self_close or lower == "br":
            continue
        if not is_close:
            stack.append(lower)
            continue
        if not stack or stack[-1] != lower:
            return True
        stack.pop()
    return bool(stack)


def _check_structural_integrity(entry: LocaleEntry, config: GateConfig) -> list[GateViolation]:
    violations: list[GateViolation] = []
    text = entry.text
    if not text.strip():
        if not (entry.is_deletion_patch and config.allow_deletion_patch):
            violations.append(GateViolation("empty_value", entry.key, entry.source, "译文为空串或纯空白", repr(text)))
        return violations
    if config.check_hangul and _HANGUL_RE.search(text):
        violations.append(GateViolation("hangul_residual", entry.key, entry.source, "译文存在残留韩文字符", text[:24]))
    untrans = _UNTRANSLATED_RE.search(text)
    if untrans:
        violations.append(GateViolation("untranslated_placeholder", entry.key, entry.source, "发现未翻译占位标记", untrans.group(0)))
    if _has_unclosed_richtext_tag(text):
        violations.append(GateViolation("unclosed_richtext_tag", entry.key, entry.source, "富文本标签未闭合或存在孤立尖括号", text[:32]))
    if entry.reference_text is not None:
        ref_sig = placeholder_signature(entry.reference_text)
        cur_sig = placeholder_signature(text)
        if ref_sig != cur_sig:
            violations.append(GateViolation("placeholder_mismatch", entry.key, entry.source, f"占位符错配: 期望 {ref_sig} 实际 {cur_sig}", text[:32]))
    return violations


def audit_entries(
    entries: Iterable[LocaleEntry],
    config: GateConfig | None = None,
    reference_keys: Iterable[str] | None = None,
) -> dict[str, object]:
    """对本地化条目列表执行全量 L198 零遗漏与编码/溢出闸门审计。"""
    cfg = config or GateConfig()
    entry_list = list(entries)
    violations: list[GateViolation] = []
    seen_keys: set[str] = set()
    for entry in entry_list:
        seen_keys.add(entry.key)
        violations.extend(_check_character_cleanliness(entry))
        violations.extend(_check_mojibake(entry))
        violations.extend(_check_structural_integrity(entry, cfg))
        violations.extend(_check_button_overflow(entry, cfg))
    if reference_keys is not None:
        for ref_key in sorted(set(reference_keys) - seen_keys):
            violations.append(GateViolation("missing_key", ref_key, "reference", "目标语种缺失基准键", ref_key))
    by_rule = dict(sorted(Counter(v.rule for v in violations).items()))
    return {
        "passed": not violations,
        "scanned_count": len(entry_list),
        "violation_count": len(violations),
        "by_rule": by_rule,
        "config": {"button_max_width": cfg.button_max_width},
        "violations": [v.to_dict() for v in violations],
    }


def audit_mapping(
    target_map: Mapping[str, str],
    *,
    reference_map: Mapping[str, str] | None = None,
    button_keys: Iterable[str] | None = None,
    config: GateConfig | None = None,
    category: str = "general",
    source: str = "mapping",
) -> dict[str, object]:
    """对键值映射字典执行 L198 闸门审计，支持对照基准字典与按钮键集合。"""
    btn_set = set(button_keys or ())
    ref_map = reference_map or {}
    entries = [
        LocaleEntry(
            key=key,
            text=str(value),
            category="button" if key in btn_set else category,
            source=source,
            is_button=key in btn_set,
            reference_text=ref_map.get(key),
        )
        for key, value in sorted(target_map.items())
    ]
    ref_keys = ref_map.keys() if reference_map is not None else None
    return audit_entries(entries, config=config, reference_keys=ref_keys)


def load_kritika123_static_corpus() -> list[LocaleEntry]:
    """只读加载 kritika123 既有 791 条静态本地化语料（words_* 688 + labels 85 + catalog 18）。"""
    repo_root = str(Path(__file__).resolve().parents[2])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    from kritika_client_toolkit.localization_polisher import (
        catalog,
        labels,
        words_descriptions,
        words_fixture_equipment,
        words_fixture_events,
        words_fixture_teams,
        words_world,
    )

    corpus: list[LocaleEntry] = []
    word_sources = (
        ("words_world", words_world.WORDS, "general"),
        ("words_fixture_equipment", words_fixture_equipment.WORDS, "general"),
        ("words_fixture_teams", words_fixture_teams.WORDS, "general"),
        ("words_fixture_events", words_fixture_events.WORDS, "general"),
        ("words_descriptions", words_descriptions.WORDS, "description"),
    )
    for src, mapping, cat in word_sources:
        for key, text in sorted(mapping.items()):
            corpus.append(LocaleEntry(key=key, text=text, category=cat, source=src))
    for src, mapping in (("labels.NAMES", labels.NAMES), ("labels.DIRECT", labels.DIRECT)):
        for key, text in sorted(mapping.items()):
            corpus.append(LocaleEntry(key=key, text=text, category="labels", source=src, is_button=True))
    for key, edit in sorted(catalog.EDITS.items()):
        corpus.append(
            LocaleEntry(
                key=key,
                text=edit.replacement,
                category="patch",
                source="catalog.EDITS",
                is_deletion_patch=(edit.replacement == ""),
            )
        )
    return corpus


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="L198 UI 本地化零遗漏、乱码与按钮溢出发布闸门")
    parser.add_argument("--static-corpus", action="store_true", help="审计 kritika123 791 条静态语料")
    parser.add_argument("--input", type=Path, help="待审计的 JSON 键值映射文件路径")
    parser.add_argument("--reference", type=Path, help="可选的基准 JSON 键值映射文件路径")
    parser.add_argument("--button-keys", default="", help="逗号分隔的按钮键列表")
    parser.add_argument("--button-max-width", type=float, default=DEFAULT_BUTTON_MAX_WIDTH, help="按钮最大展示宽度")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    cfg = GateConfig(button_max_width=args.button_max_width)
    if args.input is not None:
        target_map = json.loads(args.input.read_text(encoding="utf-8"))
        ref_map = json.loads(args.reference.read_text(encoding="utf-8")) if args.reference else None
        btn_keys = [k.strip() for k in args.button_keys.split(",") if k.strip()]
        report = audit_mapping(target_map, reference_map=ref_map, button_keys=btn_keys, config=cfg, source=str(args.input))
    else:
        report = audit_entries(load_kritika123_static_corpus(), config=cfg)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
