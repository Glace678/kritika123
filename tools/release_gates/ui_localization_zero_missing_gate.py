# 【模块职责】提供 16 语种清单、791 条静态词库与外部多语种快照的零缺词发布阻断铁闸。
# 【上游入口与下游输出】只读扫描 config/p18_language_catalog.json、localization_polisher 词表及可选快照，输出确定性 JSON 裁决。
# 【线程模型与不变量】纯只读无副作用、零第三方依赖、不修改任何词库或资源文件，不调用存在契约漂移的 catalog.validate_edits()。
# 【安全修改指南】增改规则后须运行 tools/release_gates/test_ui_localization_zero_missing_gate.py 保持 791 基线零误报与 14 类缺陷全检出。

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping
import importlib
import json
from pathlib import Path
import re
import sys
import unicodedata

EXPECTED_LOCALES = (
    "de-DE", "en-EN", "es-ES", "fr-FR", "id-ID", "it-IT", "ja-JP", "ko-KR",
    "pl-PL", "pt-BR", "ru-RU", "th-TH", "tr-TR", "vi-VN", "zh-Hans", "zh-Hant",
)
CATALOG_SECTIONS = ("archive", "font", "items")
DEFECT_RULES = (
    "missing_locale", "missing_key", "empty_or_blank_value",
    "untranslated_key_echo", "residual_hangul", "punctuation_only_value",
    "unclosed_richtext_tag", "invalid_escape_sequence", "unbalanced_brackets",
    "broken_placeholder", "placeholder_mismatch", "encoding_mojibake",
    "control_char_or_quote", "button_text_overflow",
)
DEFAULT_MAX_BUTTON_WIDTH = 24
VOID_TAGS = frozenset({"br", "img", "hr"})

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_HANGUL_RE = re.compile(r"[\u1100-\u11ff\u3130-\u318f\ua960-\ua97f\uac00-\ud7ff\uffa0-\uffdc]")
_UNTRANSLATED_RE = re.compile(r"\?{3}|\b(?:UI_STRING_KEY|MISSING_KEY|TODO_LOC)[A-Za-z0-9_]*")
_VALID_PCT_VAR_RE = re.compile(r"%[A-Za-z][A-Za-z0-9_]*%")
_VALID_PRINTF_RE = re.compile(r"%(?:\d+\$)?[+-]?\d*(?:\.\d+)?[sdifuxX]")
_BROKEN_PCT_RE = re.compile(r"%[A-Za-z_]|%%")
_EMPTY_BRACE_RE = re.compile(r"\{\s*\}")
_PLACEHOLDER_RE = re.compile(
    r"%[A-Za-z][A-Za-z0-9_]*%"
    r"|%(?:\d+\$)?[+-]?\d*(?:\.\d+)?[sdifuxX]"
    r"|\{[A-Za-z0-9_]+\}"
)
_TAG_TOKEN_RE = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9_-]*)(?:\s[^<>]*|=[^<>]*)?(/?)>")
_ANY_TAG_RE = re.compile(r"<[^<>]+>")
_BAD_ESCAPE_RE = re.compile(r"\\(?![ntr\\\"'])|\\\\n")
_BUTTON_KEY_RE = re.compile(
    r"(?:^|[._A-Za-z0-9])(?:Button|Btn|Tab|Menu)(?:$|[._0-9])"
    r"|(?:^|[._])(?:btn|button|tab|menu)(?:$|[._0-9])"
)

_BRACKET_PAIRS = {"(": ")", "\uff08": "\uff09", "[": "]", "\u3010": "\u3011", "{": "}"}
_CLOSE_BRACKETS = frozenset(_BRACKET_PAIRS.values())


def _excerpt(value: object, limit: int = 80) -> str:
    text = repr(value) if not isinstance(value, str) else value
    clean = text.replace("\r", "\\r").replace("\n", "\\n")
    return clean if len(clean) <= limit else clean[: limit - 3] + "..."


def _violation(locale: str, key: str, rule: str, excerpt: str) -> dict[str, str]:
    return {
        "locale": locale,
        "key": key,
        "rule": rule,
        "severity": "BLOCK",
        "excerpt": _excerpt(excerpt),
    }


def display_width(text: str) -> int:
    plain = _ANY_TAG_RE.sub("", text)
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in plain)


def extract_placeholders(text: str) -> list[str]:
    return sorted(_PLACEHOLDER_RE.findall(text))


def _is_punctuation_only(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    return all(
        unicodedata.category(ch)[0] in ("P", "S")
        for ch in stripped
        if not ch.isspace()
    )


def _has_mojibake(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return True
    return any(ch in ("\ufffd", "\u25a1", "\ufeff") for ch in text)


def _has_control_or_quote(text: str, *, forbid_quote: bool) -> bool:
    if forbid_quote and '"' in text:
        return True
    return any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in text)


def _has_unclosed_tags(text: str) -> bool:
    if "<" not in text and ">" not in text:
        return False
    if "<" in _ANY_TAG_RE.sub("", text) or ">" in _ANY_TAG_RE.sub("", text):
        return True
    stack: list[str] = []
    for closing, name, self_close in _TAG_TOKEN_RE.findall(text):
        lower = name.lower()
        if self_close or (not closing and lower in VOID_TAGS):
            continue
        if not closing:
            stack.append(lower)
            continue
        if not stack or stack[-1] != lower:
            return True
        stack.pop()
    return bool(stack)


def _has_unbalanced_brackets(text: str) -> bool:
    plain = _ANY_TAG_RE.sub("", text)
    stack: list[str] = []
    for ch in plain:
        if ch in _BRACKET_PAIRS:
            stack.append(_BRACKET_PAIRS[ch])
            continue
        if ch not in _CLOSE_BRACKETS:
            continue
        if not stack or stack[-1] != ch:
            return True
        stack.pop()
    return bool(stack)


def _has_broken_placeholder(text: str) -> bool:
    stripped = _VALID_PRINTF_RE.sub("", _VALID_PCT_VAR_RE.sub("", text))
    return bool(_BROKEN_PCT_RE.search(stripped) or _EMPTY_BRACE_RE.search(text))


def _is_button_key(key: str, *, force_button: bool) -> bool:
    return force_button or bool(_BUTTON_KEY_RE.search(key))


def validate_text_entry(
    locale: str,
    key: str,
    text: object,
    *,
    reference_text: str | None = None,
    allow_empty: bool = False,
    allow_punctuation_only: bool = False,
    forbid_quote: bool = False,
    is_button: bool = False,
    max_button_width: int = DEFAULT_MAX_BUTTON_WIDTH,
) -> list[dict[str, str]]:
    if not isinstance(text, str) or (not allow_empty and not text.strip()):
        return [_violation(locale, key, "empty_or_blank_value", repr(text))]
    issues: list[dict[str, str]] = []
    if _has_mojibake(text):
        issues.append(_violation(locale, key, "encoding_mojibake", text))
    if _has_control_or_quote(text, forbid_quote=forbid_quote):
        issues.append(_violation(locale, key, "control_char_or_quote", text))
    if _UNTRANSLATED_RE.search(text):
        issues.append(_violation(locale, key, "untranslated_key_echo", text))
    if locale != "ko-KR" and _HANGUL_RE.search(text):
        issues.append(_violation(locale, key, "residual_hangul", text))
    if not allow_punctuation_only and _is_punctuation_only(text):
        issues.append(_violation(locale, key, "punctuation_only_value", text))
    if _has_unclosed_tags(text):
        issues.append(_violation(locale, key, "unclosed_richtext_tag", text))
    if _BAD_ESCAPE_RE.search(text):
        issues.append(_violation(locale, key, "invalid_escape_sequence", text))
    if _has_unbalanced_brackets(text):
        issues.append(_violation(locale, key, "unbalanced_brackets", text))
    if _has_broken_placeholder(text):
        issues.append(_violation(locale, key, "broken_placeholder", text))
    if reference_text is not None:
        if extract_placeholders(reference_text) != extract_placeholders(text):
            issues.append(_violation(locale, key, "placeholder_mismatch", text))
    if _is_button_key(key, force_button=is_button) and display_width(text) > max_button_width:
        issues.append(_violation(locale, key, "button_text_overflow", text))
    return issues


def _validate_catalog_section(locale: str, section: str, meta: object) -> list[dict[str, str]]:
    if not isinstance(meta, Mapping):
        return [_violation(locale, f"catalog.{section}", "missing_locale", "missing section")]
    name = meta.get("name")
    size = meta.get("bytes")
    digest = meta.get("sha256")
    valid_size = isinstance(size, int) and not isinstance(size, bool) and size > 0
    valid_sha = isinstance(digest, str) and bool(_SHA256_RE.fullmatch(digest))
    if not isinstance(name, str) or not name.strip() or not valid_size or not valid_sha:
        return [_violation(locale, f"catalog.{section}", "missing_locale", str(meta))]
    return []


def validate_language_catalog(
    catalog_data: Mapping[str, object],
    expected_locales: tuple[str, ...] = EXPECTED_LOCALES,
) -> list[dict[str, str]]:
    locales = catalog_data.get("locales") if isinstance(catalog_data, Mapping) else None
    if not isinstance(locales, Mapping):
        return [_violation("catalog", "locales", "missing_locale", "invalid locales mapping")]
    issues: list[dict[str, str]] = []
    for locale in expected_locales:
        entry = locales.get(locale)
        if not isinstance(entry, Mapping):
            issues.append(_violation(locale, "catalog.locale", "missing_locale", "locale missing"))
            continue
        for section in CATALOG_SECTIONS:
            issues.extend(_validate_catalog_section(locale, section, entry.get(section)))
    return issues


def _load_static_corpus(repo_root: Path) -> dict[str, dict[str, str]]:
    root_str = str(repo_root.resolve())
    inserted = False
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
        inserted = True
    try:
        direct_mod = importlib.import_module("kritika_client_toolkit.localization_polisher.direct")
        labels_mod = importlib.import_module("kritika_client_toolkit.localization_polisher.labels")
        catalog_mod = importlib.import_module("kritika_client_toolkit.localization_polisher.catalog")
        return {
            "direct_words": dict(direct_mod.dictionary()),
            "labels_names": dict(labels_mod.NAMES),
            "labels_direct": dict(labels_mod.DIRECT),
            "catalog_edits": {
                key: edit.replacement for key, edit in catalog_mod.EDITS.items()
            },
        }
    finally:
        if inserted and root_str in sys.path:
            sys.path.remove(root_str)


def _audit_static_corpus(
    corpus: Mapping[str, Mapping[str, str]],
    max_button_width: int,
) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    for key, text in sorted(corpus["direct_words"].items()):
        issues.extend(validate_text_entry("zh-Hans", key, text, forbid_quote=True))
    for group in ("labels_names", "labels_direct"):
        for key, text in sorted(corpus[group].items()):
            issues.extend(
                validate_text_entry(
                    "zh-Hans", key, text, is_button=True, max_button_width=max_button_width
                )
            )
    for key, text in sorted(corpus["catalog_edits"].items()):
        issues.extend(
            validate_text_entry(
                "zh-Hans", key, text, allow_empty=True, allow_punctuation_only=True
            )
        )
    return issues


def _load_locale_dir(locale_dir: Path) -> dict[str, dict[str, object]]:
    result: dict[str, dict[str, object]] = {}
    for path in sorted(locale_dir.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        entries = payload.get("entries") if isinstance(payload, dict) and "entries" in payload else payload
        if not isinstance(entries, dict):
            raise ValueError(f"Locale snapshot must be a JSON object: {path}")
        result[path.stem] = entries
    return result


def _load_server_locale_json(path: Path) -> dict[str, dict[str, object]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Server locale JSON must be an object: {path}")
    if payload and all(isinstance(val, dict) for val in payload.values()):
        return {str(loc): dict(entries) for loc, entries in payload.items()}
    return {"zh-Hans": dict(payload)}


def _build_report(
    repo_root: str,
    baseline: dict[str, int],
    checked_locales: list[str],
    violations: list[dict[str, str]],
) -> dict[str, object]:
    ordered = sorted(violations, key=lambda item: (item["locale"], item["rule"], item["key"]))
    by_locale = Counter(item["locale"] for item in ordered)
    by_rule = Counter(item["rule"] for item in ordered)
    return {
        "gate": "ui_localization_zero_missing_gate",
        "version": 1,
        "verdict": "PASS" if not ordered else "FAIL",
        "repo_root": repo_root,
        "baseline": baseline,
        "checked_locales": sorted(set(checked_locales)),
        "summary_by_locale": dict(sorted(by_locale.items())),
        "summary_by_rule": dict(sorted(by_rule.items())),
        "violation_count": len(ordered),
        "violations": ordered,
    }


def _reference_for(
    locale_maps: Mapping[str, Mapping[str, object]],
    reference_locale: str | None,
) -> Mapping[str, object]:
    if reference_locale and reference_locale in locale_maps:
        return locale_maps[reference_locale]
    if "zh-Hans" in locale_maps:
        return locale_maps["zh-Hans"]
    if "en-EN" in locale_maps:
        return locale_maps["en-EN"]
    first = sorted(locale_maps)[0]
    return locale_maps[first]


def audit_locale_maps(
    locale_maps: Mapping[str, Mapping[str, object]],
    *,
    expected_locales: tuple[str, ...] | None = None,
    reference_locale: str | None = None,
    max_button_width: int = DEFAULT_MAX_BUTTON_WIDTH,
) -> dict[str, object]:
    issues: list[dict[str, str]] = []
    if expected_locales is not None:
        for locale in expected_locales:
            if locale not in locale_maps:
                issues.append(_violation(locale, "locale_map", "missing_locale", "locale missing"))
    if not locale_maps:
        return _build_report("<in-memory>", {}, [], issues)
    ref_map = _reference_for(locale_maps, reference_locale)
    all_keys = sorted({key for mapping in locale_maps.values() for key in mapping})
    for locale, mapping in sorted(locale_maps.items()):
        for key in all_keys:
            if key not in mapping:
                issues.append(_violation(locale, key, "missing_key", f"missing in {locale}"))
                continue
            ref_val = ref_map.get(key)
            ref_text = ref_val if isinstance(ref_val, str) else None
            issues.extend(
                validate_text_entry(
                    locale, key, mapping[key],
                    reference_text=ref_text, max_button_width=max_button_width,
                )
            )
    return _build_report("<in-memory>", {}, list(locale_maps), issues)


def run_gate(
    repo_root: str | Path,
    *,
    locale_dir: str | Path | None = None,
    server_locale_json: str | Path | None = None,
    max_button_width: int = DEFAULT_MAX_BUTTON_WIDTH,
) -> dict[str, object]:
    root = Path(repo_root).resolve()
    catalog_path = root / "config" / "p18_language_catalog.json"
    catalog_data = json.loads(catalog_path.read_text(encoding="utf-8"))
    corpus = _load_static_corpus(root)
    baseline = {
        "catalog_locales": len(catalog_data.get("locales", {})),
        "direct_words": len(corpus["direct_words"]),
        "labels_names": len(corpus["labels_names"]),
        "labels_direct": len(corpus["labels_direct"]),
        "catalog_edits": len(corpus["catalog_edits"]),
        "static_corpus_total": sum(len(items) for items in corpus.values()),
    }
    violations = validate_language_catalog(catalog_data)
    violations.extend(_audit_static_corpus(corpus, max_button_width))
    checked = list(catalog_data.get("locales", {}).keys())
    if locale_dir is not None:
        ext_maps = _load_locale_dir(Path(locale_dir))
        ext_report = audit_locale_maps(
            ext_maps, expected_locales=EXPECTED_LOCALES, max_button_width=max_button_width
        )
        violations.extend(ext_report["violations"])
        checked.extend(ext_maps.keys())
    if server_locale_json is not None:
        srv_maps = _load_server_locale_json(Path(server_locale_json))
        expected = EXPECTED_LOCALES if len(srv_maps) > 1 else None
        srv_report = audit_locale_maps(
            srv_maps, expected_locales=expected, max_button_width=max_button_width
        )
        violations.extend(srv_report["violations"])
        checked.extend(srv_maps.keys())
    return _build_report(str(root), baseline, checked, violations)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="UI localization zero-missing release gate")
    parser.add_argument("--repo-root", default=".", help="Repository root containing config/ and toolkit")
    parser.add_argument("--json-out", default=None, help="Optional path to write deterministic JSON verdict")
    parser.add_argument("--locale-dir", default=None, help="Optional directory of <locale>.json snapshots")
    parser.add_argument("--server-locale-json", default=None, help="Optional server locale JSON snapshot")
    parser.add_argument(
        "--max-button-width", type=int, default=DEFAULT_MAX_BUTTON_WIDTH,
        help="Max visual display width for button/label entries (default: 24)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        report = run_gate(
            args.repo_root,
            locale_dir=args.locale_dir,
            server_locale_json=args.server_locale_json,
            max_button_width=args.max_button_width,
        )
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        error_payload = {
            "gate": "ui_localization_zero_missing_gate",
            "verdict": "ERROR",
            "error": str(exc),
        }
        print(json.dumps(error_payload, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    serialized = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
