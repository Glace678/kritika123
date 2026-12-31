# 【模块职责】提供零外部依赖的 UI 本地化发布铁闸，统一校验 16 语种清单、静态词库与多语种快照。
# 【上游入口与下游输出】只读扫描 config/p18_language_catalog.json、localization_polisher 及可选快照，输出确定性 JSON 裁决。
# 【线程模型与不变量】纯只读无副作用执行，不改写任何词库或资源文件，不依赖存在契约漂移的 catalog.validate_edits()。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改规则后须运行 tools/release_gates/test_ui_localization_zero_missing_gate.py 并确认基线 0 误报。

from __future__ import annotations

import argparse
from collections import Counter
import importlib
import json
from pathlib import Path
import re
import sys
import unicodedata
from typing import Any

EXPECTED_LOCALES = (
    "de-DE", "en-EN", "es-ES", "fr-FR",
    "id-ID", "it-IT", "ja-JP", "ko-KR",
    "pl-PL", "pt-BR", "ru-RU", "th-TH",
    "tr-TR", "vi-VN", "zh-Hans", "zh-Hant",
)
ARTIFACT_FIELDS = ("archive", "font", "items")
VALID_EDIT_KINDS = frozenset({"translation", "escape", "bullet"})
VOID_TAGS = frozenset({"br", "hr", "img"})

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
HANGUL_RE = re.compile(r"[\u1100-\u11ff\u3130-\u318f\ua960-\ua97f\uac00-\ud7ff\uffa0-\uffdc]")
UNTRANSLATED_RE = re.compile(
    r"\?{3,}|\b(?:UI_STRING_KEY_|MISSING_KEY_)[A-Za-z0-9_]+\b|\b(?:TODO|TBD|FIXME)\b"
)
NAMED_PH_RE = re.compile(r"%[A-Za-z][A-Za-z0-9_]*%")
PRINTF_PH_RE = re.compile(r"%(?:\d+\$)?[+-]?\d*(?:\.\d+)?[sdifuxX]")
BRACE_PH_RE = re.compile(r"\{[A-Za-z0-9_]+\}")
BROKEN_PCT_RE = re.compile(r"%[A-Za-z_][A-Za-z0-9_]+")
TAG_TOKEN_RE = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9_-]*)(?:\s+[^<>]*|=[^<>]*)?(/?)>")
STRIP_TAG_RE = re.compile(r"<[^<>]+>")
BAD_ESCAPE_RE = re.compile(r"\\(?![ntr\\\"'])|\\\\n")
FULLWIDTH_ALNUM_RE = re.compile(r"[\uFF10-\uFF19\uFF21-\uFF3A\uFF41-\uFF5A\uFF0B\uFF0D\uFF05\uFF1D]")
BUTTON_KEY_RE = re.compile(
    r"(?:(?:^|[._])(?:btn|button|tab|label|title)|(?:Btn|Button|Tab|Label|Title))(?:$|[._0-9])"
)

OPEN_BRACKETS = {"(": ("p", "h"), "\uFF08": ("p", "f"), "[": ("s", "h"), "\u3010": ("s", "f")}
CLOSE_BRACKETS = {")": ("p", "h"), "\uFF09": ("p", "f"), "]": ("s", "h"), "\u3011": ("s", "f")}


def _excerpt(value: Any, limit: int = 80) -> str:
    text = value if isinstance(value, str) else repr(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _make_violation(locale: str, key: str, rule: str, excerpt: str) -> dict[str, str]:
    return {"locale": locale, "key": key, "rule": rule, "severity": "ERROR", "excerpt": _excerpt(excerpt)}


def _is_valid_sha256(value: Any) -> bool:
    return isinstance(value, str) and bool(SHA256_RE.fullmatch(value))


def _visual_width(text: str) -> int:
    plain = STRIP_TAG_RE.sub("", text)
    width = 0
    for ch in plain:
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def extract_placeholders(text: str) -> list[str]:
    tokens = NAMED_PH_RE.findall(text)
    remainder = NAMED_PH_RE.sub("", text)
    tokens.extend(PRINTF_PH_RE.findall(remainder))
    tokens.extend(BRACE_PH_RE.findall(text))
    return sorted(tokens)


def _check_rich_text_tags(text: str) -> str | None:
    stripped = TAG_TOKEN_RE.sub("", text)
    if "<" in stripped or ">" in stripped:
        return "unclosed_or_stray_angle_bracket"
    stack: list[str] = []
    for match in TAG_TOKEN_RE.finditer(text):
        closing, name, self_closing = match.group(1), match.group(2).lower(), match.group(3)
        if self_closing or (not closing and name in VOID_TAGS):
            continue
        if not closing:
            stack.append(name)
            continue
        if not stack or stack[-1] != name:
            return f"mismatched_closing_tag:</{name}>"
        stack.pop()
    return f"unclosed_tag:<{stack[-1]}>" if stack else None


def _check_malformed_placeholders(text: str) -> str | None:
    without_named = NAMED_PH_RE.sub("", text)
    without_printf = PRINTF_PH_RE.sub("", without_named)
    broken = BROKEN_PCT_RE.search(without_printf)
    if broken:
        return broken.group(0)
    depth = 0
    for ch in text:
        depth += (ch == "{") - (ch == "}")
        if depth < 0 or depth > 1:
            return text
    return text if depth != 0 else None


def _check_mojibake(text: str) -> str | None:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return "invalid_utf8_surrogate"
    for bad, label in (("\ufffd", "U+FFFD"), ("\u25a1", "U+25A1"), ("\ufeff", "U+FEFF")):
        if bad in text:
            return f"{label}:{text}"
    return None


def _check_control_or_escape(text: str) -> str | None:
    for ch in text:
        code = ord(ch)
        if code < 0x20 or 0x7F <= code <= 0x9F:
            return f"U+{code:04X}"
    bad_esc = BAD_ESCAPE_RE.search(text)
    return bad_esc.group(0) if bad_esc else None


def _check_fullwidth_anomaly(text: str) -> str | None:
    plain = STRIP_TAG_RE.sub("", text)
    alnum = FULLWIDTH_ALNUM_RE.search(plain)
    if alnum:
        return alnum.group(0)
    stack: list[tuple[str, str, int]] = []
    for idx, ch in enumerate(plain):
        if ch in OPEN_BRACKETS:
            stack.append((*OPEN_BRACKETS[ch], idx))
        elif ch in CLOSE_BRACKETS:
            family, width = CLOSE_BRACKETS[ch]
            mismatch = _pop_bracket_mismatch(stack, family, width, plain, idx)
            if mismatch:
                return mismatch
    return None


def _pop_bracket_mismatch(
    stack: list[tuple[str, str, int]], family: str, width: str, plain: str, close_idx: int
) -> str | None:
    for pos in range(len(stack) - 1, -1, -1):
        open_family, open_width, open_idx = stack[pos]
        if open_family != family:
            continue
        stack.pop(pos)
        return plain[open_idx : close_idx + 1] if open_width != width else None
    return None


def _audit_single_text(
    locale: str, key: str, value: Any, *, allow_empty: bool = False,
    is_button: bool = False, button_width_limit: int = 36,
) -> list[dict[str, str]]:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        return [_make_violation(locale, key, "blank_or_empty_value", value)]
    if not value:
        return []
    violations: list[dict[str, str]] = []
    if UNTRANSLATED_RE.search(value):
        violations.append(_make_violation(locale, key, "untranslated_placeholder_token", value))
    if not locale.lower().startswith("ko") and HANGUL_RE.search(value):
        violations.append(_make_violation(locale, key, "residual_hangul_in_target", value))
    _append_text_structure_violations(
        violations, locale, key, value, is_button=is_button, button_width_limit=button_width_limit
    )
    return violations


def _append_text_structure_violations(
    violations: list[dict[str, str]], locale: str, key: str, value: str,
    *, is_button: bool, button_width_limit: int,
) -> None:
    checks = (
        ("rich_text_tag_unclosed_or_mismatched", _check_rich_text_tags(value)),
        ("malformed_placeholder_syntax", _check_malformed_placeholders(value)),
        ("mojibake_or_replacement_char", _check_mojibake(value)),
        ("forbidden_control_or_bad_escape", _check_control_or_escape(value)),
        ("fullwidth_mixed_anomaly", _check_fullwidth_anomaly(value)),
    )
    for rule, detail in checks:
        if detail is not None:
            violations.append(_make_violation(locale, key, rule, detail))
    if (is_button or BUTTON_KEY_RE.search(key)) and _visual_width(value) > button_width_limit:
        width = _visual_width(value)
        violations.append(
            _make_violation(locale, key, "button_text_overflow", f"width={width}>{button_width_limit}:{value}")
        )


def audit_language_catalog(catalog_data: Any) -> list[dict[str, str]]:
    if not isinstance(catalog_data, dict) or not isinstance(catalog_data.get("locales"), dict):
        return [_make_violation("catalog", "locales", "catalog_missing_locale", "invalid catalog structure")]
    locales = catalog_data["locales"]
    violations: list[dict[str, str]] = []
    for locale in EXPECTED_LOCALES:
        entry = locales.get(locale)
        if not isinstance(entry, dict):
            violations.append(_make_violation(locale, f"catalog.locales.{locale}", "catalog_missing_locale", locale))
            continue
        _audit_catalog_locale_entry(locale, entry, violations)
    return violations


def _audit_catalog_locale_entry(locale: str, entry: dict[str, Any], violations: list[dict[str, str]]) -> None:
    for field in ARTIFACT_FIELDS:
        meta = entry.get(field)
        key = f"catalog.locales.{locale}.{field}"
        if not isinstance(meta, dict):
            violations.append(_make_violation(locale, key, "catalog_missing_locale", f"missing {field}"))
            continue
        name, size, digest = meta.get("name"), meta.get("bytes"), meta.get("sha256")
        valid_size = isinstance(size, int) and not isinstance(size, bool) and size > 0
        if not isinstance(name, str) or not name.strip() or not valid_size or not _is_valid_sha256(digest):
            violations.append(_make_violation(locale, key, "catalog_invalid_artifact_meta", repr(meta)))


def _load_static_modules(repo_root: Path) -> tuple[Any, Any, Any]:
    root_str = str(repo_root.resolve())
    inserted = False
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
        inserted = True
    try:
        pkg = "kritika_client_toolkit.localization_polisher"
        direct_mod = importlib.import_module(f"{pkg}.direct")
        labels_mod = importlib.import_module(f"{pkg}.labels")
        catalog_mod = importlib.import_module(f"{pkg}.catalog")
        return direct_mod, labels_mod, catalog_mod
    finally:
        if inserted and root_str in sys.path:
            sys.path.remove(root_str)


def _audit_hashed_table(
    table: dict[str, Any], prefix: str, *, is_button: bool, button_width_limit: int
) -> list[dict[str, str]]:
    violations: list[dict[str, str]] = []
    for key in sorted(table):
        value, full_key = table[key], f"{prefix}.{key}"
        if not _is_valid_sha256(key):
            violations.append(_make_violation("zh-Hans", full_key, "invalid_static_entry_integrity", key))
        if isinstance(value, str) and '"' in value:
            violations.append(_make_violation("zh-Hans", full_key, "invalid_static_entry_integrity", value))
        violations.extend(
            _audit_single_text("zh-Hans", full_key, value, is_button=is_button, button_width_limit=button_width_limit)
        )
    return violations


def _audit_catalog_edits_readonly(edits: dict[str, Any], button_width_limit: int) -> list[dict[str, str]]:
    violations: list[dict[str, str]] = []
    for key in sorted(edits):
        edit, full_key = edits[key], f"catalog.EDITS.{key}"
        start, stop = getattr(edit, "start", None), getattr(edit, "stop", None)
        valid_span = (
            isinstance(start, int) and not isinstance(start, bool)
            and isinstance(stop, int) and not isinstance(stop, bool)
            and 0 <= start < stop
        )
        valid_meta = (
            _is_valid_sha256(getattr(edit, "line_sha256", None))
            and valid_span and getattr(edit, "kind", None) in VALID_EDIT_KINDS
        )
        if not valid_meta:
            violations.append(_make_violation("zh-Hans", full_key, "invalid_static_entry_integrity", repr(edit)))
        violations.extend(
            _audit_single_text(
                "zh-Hans", full_key, getattr(edit, "replacement", None),
                allow_empty=True, button_width_limit=button_width_limit,
            )
        )
    return violations


def audit_static_corpus(repo_root: Path, *, button_width_limit: int = 36) -> tuple[dict[str, int], list[dict[str, str]]]:
    direct_mod, labels_mod, catalog_mod = _load_static_modules(repo_root)
    words, names, direct_labels, edits = direct_mod.dictionary(), labels_mod.NAMES, labels_mod.DIRECT, catalog_mod.EDITS
    counts = {
        "words": len(words), "labels_names": len(names), "labels_direct": len(direct_labels),
        "catalog_edits": len(edits), "total": len(words) + len(names) + len(direct_labels) + len(edits),
    }
    violations = _audit_hashed_table(words, "direct.words", is_button=False, button_width_limit=button_width_limit)
    violations.extend(_audit_hashed_table(direct_labels, "labels.DIRECT", is_button=True, button_width_limit=button_width_limit))
    for key in sorted(names):
        violations.extend(
            _audit_single_text("zh-Hans", f"labels.NAMES.{key}", names[key], is_button=True, button_width_limit=button_width_limit)
        )
    violations.extend(_audit_catalog_edits_readonly(edits, button_width_limit))
    return counts, violations


def audit_locale_dictionaries(
    locale_maps: dict[str, dict[str, Any]], *, reference_locale: str = "zh-Hans", button_width_limit: int = 36
) -> list[dict[str, str]]:
    if not locale_maps:
        return []
    all_keys = sorted({key for mapping in locale_maps.values() for key in mapping})
    ref_locale = reference_locale if reference_locale in locale_maps else sorted(locale_maps)[0]
    ref_map = locale_maps[ref_locale]
    violations: list[dict[str, str]] = []
    for locale in sorted(locale_maps):
        mapping = locale_maps[locale]
        for key in all_keys:
            if key not in mapping:
                violations.append(_make_violation(locale, key, "missing_translation_key", f"missing in {locale}"))
                continue
            val = mapping[key]
            violations.extend(_audit_single_text(locale, key, val, button_width_limit=button_width_limit))
            _check_parity_against_ref(locale, ref_locale, key, val, ref_map.get(key), violations)
    return violations


def _check_parity_against_ref(
    locale: str, ref_locale: str, key: str, value: Any, ref_value: Any, violations: list[dict[str, str]]
) -> None:
    if locale == ref_locale or not isinstance(value, str) or not isinstance(ref_value, str):
        return
    ref_ph, cur_ph = extract_placeholders(ref_value), extract_placeholders(value)
    if ref_ph != cur_ph:
        violations.append(
            _make_violation(locale, key, "placeholder_parity_mismatch", f"{ref_locale}={ref_ph} vs {locale}={cur_ph}")
        )


def _load_locale_snapshots(locale_dir: Path | None, server_locale_json: Path | None) -> dict[str, dict[str, Any]]:
    combined: dict[str, dict[str, Any]] = {}
    if locale_dir is not None:
        for path in sorted(locale_dir.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"Locale snapshot must be a JSON object: {path}")
            combined.setdefault(path.stem, {}).update(data)
    if server_locale_json is not None:
        data = json.loads(server_locale_json.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"Server locale JSON must be an object: {server_locale_json}")
        for locale, mapping in data.items():
            if not isinstance(mapping, dict):
                raise ValueError(f"Locale mapping must be an object for {locale}")
            combined.setdefault(locale, {}).update(mapping)
    return combined


def run_gate(
    repo_root: str | Path, *, locale_dir: str | Path | None = None,
    server_locale_json: str | Path | None = None, reference_locale: str = "zh-Hans", button_width_limit: int = 36,
) -> dict[str, Any]:
    root = Path(repo_root).resolve()
    catalog_data = json.loads((root / "config" / "p18_language_catalog.json").read_text(encoding="utf-8"))
    violations = audit_language_catalog(catalog_data)
    static_counts, static_violations = audit_static_corpus(root, button_width_limit=button_width_limit)
    violations.extend(static_violations)
    snapshots = _load_locale_snapshots(
        Path(locale_dir) if locale_dir else None,
        Path(server_locale_json) if server_locale_json else None,
    )
    violations.extend(
        audit_locale_dictionaries(snapshots, reference_locale=reference_locale, button_width_limit=button_width_limit)
    )
    sorted_violations = sorted(violations, key=lambda v: (v["locale"], v["rule"], v["key"], v["excerpt"]))
    return {
        "verdict": "PASS" if not sorted_violations else "FAIL",
        "repo_root": str(root),
        "locales_checked": sorted(set(catalog_data.get("locales", {}).keys()) | set(snapshots.keys())),
        "static_corpus_counts": static_counts,
        "summary_by_locale": dict(sorted(Counter(v["locale"] for v in sorted_violations).items())),
        "summary_by_rule": dict(sorted(Counter(v["rule"] for v in sorted_violations).items())),
        "total_violations": len(sorted_violations),
        "violations": sorted_violations,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="UI localization zero-missing release gate.")
    parser.add_argument("--repo-root", default=".", help="Path to kritika123 repository root.")
    parser.add_argument("--locale-dir", default=None, help="Optional directory of <locale>.json snapshots.")
    parser.add_argument("--server-locale-json", default=None, help="Optional JSON file mapping locale -> {key: text}.")
    parser.add_argument("--json-out", default=None, help="Optional file path to write deterministic JSON verdict.")
    parser.add_argument("--reference-locale", default="zh-Hans", help="Reference locale for placeholder parity.")
    parser.add_argument("--button-width-limit", type=int, default=36, help="Max visual column width for button labels.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    report = run_gate(
        args.repo_root,
        locale_dir=args.locale_dir,
        server_locale_json=args.server_locale_json,
        reference_locale=args.reference_locale,
        button_width_limit=args.button_width_limit,
    )
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
