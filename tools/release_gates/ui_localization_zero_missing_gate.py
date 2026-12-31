# 【模块职责】L198 独立发版铁闸：校验 16 语种清单元数据、跨语种键集合差分、空值/未翻译占位符与三类格式占位符一致性。
# 【上游入口与下游输出】读取 config/p18_language_catalog.json、仓内 791 条静态语料或外部 JSON/FontConfig 词库，输出 JSON 判决报告与退出码。
# 【线程模型与不变量】纯只读单线程校验，严禁修改任何原始资源、语言包或术语文本；零误报放行 %rate%% 与 catalog.EDITS 合法删字补丁。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更规则后必跑 tests/test_l198_ui_localization_zero_missing_gate.py 与静态基线及 locale_zh.json 回归。

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CATALOG_PATH = REPO_ROOT / "config" / "p18_language_catalog.json"
EXPECTED_LOCALES: tuple[str, ...] = (
    "de-DE", "en-EN", "es-ES", "fr-FR", "id-ID", "it-IT", "ja-JP", "ko-KR",
    "pl-PL", "pt-BR", "ru-RU", "th-TH", "tr-TR", "vi-VN", "zh-Hans", "zh-Hant",
)
REQUIRED_MANIFEST_SECTIONS: tuple[str, ...] = ("archive", "font", "items")

SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
HANGUL_RE = re.compile(r"[\u1100-\u11ff\u3130-\u318f\ua960-\ua97f\uac00-\ud7ff\uffa0-\uffdc]")
UNTRANSLATED_TOKEN_RE = re.compile(r"(?:\b(?:TODO|TBD)\b|\[MISSING\]|UI_STRING_KEY_)")
STANDALONE_QMARK_RE = re.compile(r"(?:^|\s)\?{3,}(?:$|\s)")
NAMED_RE = re.compile(r"%[A-Za-z][A-Za-z0-9_]*%")
PRINTF_RE = re.compile(
    r"%(?:(?P<pos>[1-9]\d*)\$)?(?P<flags>[-+#0]*)(?P<width>\*|\d+)?"
    r"(?:\.(?P<prec>\*|\d+))?(?P<len>hh|h|ll|l|j|z|t|L)?(?P<conv>[diuoxXfFeEgGaAcspn])"
)
BRACE_RE = re.compile(r"\{(?P<index>\d+)(?:,(?P<align>-?\d+))?(?::(?P<fmt>[^}{}]+))?\}")
PERCENT_NON_SPEC_RE = re.compile(r"^(?:$|\s|[^A-Za-z0-9_.*+\-#$%])")
PRECEDING_DIGIT_RE = re.compile(r"[0-9][ \t]*$")
PRINTF_TYPE_FAMILY = {
    "d": "int", "i": "int", "u": "uint", "o": "uint", "x": "uint", "X": "uint",
    "f": "float", "F": "float", "e": "float", "E": "float", "g": "float", "G": "float",
    "a": "float", "A": "float", "s": "str", "c": "char", "p": "ptr", "n": "count_ptr",
}


@dataclass(frozen=True)
class PlaceholderSignature:
    printf_ordered: tuple[str, ...]
    printf_positional: tuple[tuple[int, str], ...]
    brace_counts: tuple[tuple[str, int], ...]
    named_counts: tuple[tuple[str, int], ...]
    syntax_errors: tuple[str, ...]

    def comparison_key(self) -> tuple:
        return (self.printf_ordered, self.printf_positional, self.brace_counts, self.named_counts)

    def to_dict(self) -> dict:
        return {
            "printf": list(self.printf_ordered),
            "printf_positional": [[pos, spec] for pos, spec in self.printf_positional],
            "brace": dict(self.brace_counts),
            "named": dict(self.named_counts),
            "syntax_errors": list(self.syntax_errors),
        }


def _violation(rule: str, locale: str, key: str, detail: str) -> dict[str, str]:
    return {"rule": rule, "locale": locale, "key": key, "detail": detail}


def _is_positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def validate_language_catalog(catalog_path: Path = DEFAULT_CATALOG_PATH) -> tuple[list[dict[str, str]], dict]:
    violations: list[dict[str, str]] = []
    if not catalog_path.is_file():
        violations.append(_violation("catalog_missing", "*", str(catalog_path), "Language catalog file not found"))
        return violations, {"catalog_locales_checked": 0, "expected_locales": len(EXPECTED_LOCALES)}
    data = json.loads(catalog_path.read_text(encoding="utf-8"))
    locales = data.get("locales") if isinstance(data, dict) else None
    if not isinstance(locales, dict):
        violations.append(_violation("catalog_schema", "*", "locales", "Missing or invalid 'locales' mapping"))
        return violations, {"catalog_locales_checked": 0, "expected_locales": len(EXPECTED_LOCALES)}
    actual_set, expected_set = set(locales.keys()), set(EXPECTED_LOCALES)
    for missing in sorted(expected_set - actual_set):
        violations.append(_violation("catalog_missing_locale", missing, "locales", "Required locale missing from catalog"))
    for extra in sorted(actual_set - expected_set):
        violations.append(_violation("catalog_extra_locale", extra, "locales", "Unexpected locale registered in catalog"))
    for locale in sorted(actual_set & expected_set):
        _validate_catalog_locale_entry(locale, locales[locale], violations)
    return violations, {"catalog_locales_checked": len(actual_set & expected_set), "expected_locales": len(EXPECTED_LOCALES)}


def _validate_catalog_locale_entry(locale: str, entry: object, violations: list[dict[str, str]]) -> None:
    if not isinstance(entry, dict):
        violations.append(_violation("catalog_invalid_entry", locale, "locale", "Locale entry must be a mapping"))
        return
    for section in REQUIRED_MANIFEST_SECTIONS:
        meta = entry.get(section)
        if not isinstance(meta, dict):
            violations.append(_violation("catalog_missing_section", locale, section, f"Missing '{section}' metadata"))
            continue
        name = meta.get("name")
        if not isinstance(name, str) or not name.strip():
            violations.append(_violation("catalog_invalid_name", locale, f"{section}.name", "Invalid or empty artifact name"))
        if not _is_positive_int(meta.get("bytes")):
            violations.append(_violation("catalog_invalid_bytes", locale, f"{section}.bytes", f"Non-positive bytes: {meta.get('bytes')!r}"))
        digest = meta.get("sha256")
        if not isinstance(digest, str) or not SHA256_HEX_RE.fullmatch(digest):
            violations.append(_violation("catalog_invalid_sha256", locale, f"{section}.sha256", f"Invalid SHA-256 hex: {digest!r}"))


def _scan_percent_token(
    text: str, pos: int, last_named_end: int,
    printf_seq: list[str], printf_pos: list[tuple[int, str]],
    named: Counter[str], errors: list[str],
) -> tuple[int, int]:
    if pos + 1 < len(text) and text[pos + 1] == "%":
        return pos + 2, -1
    named_match = NAMED_RE.match(text, pos)
    if named_match:
        named[named_match.group(0)] += 1
        return named_match.end(), named_match.end()
    after = text[pos + 1:]
    if pos == last_named_end and PERCENT_NON_SPEC_RE.match(after):
        return pos + 1, -1
    if PRECEDING_DIGIT_RE.search(text[:pos]):
        return pos + 1, -1
    printf_match = PRINTF_RE.match(text, pos)
    if printf_match:
        _record_printf_match(printf_match, printf_seq, printf_pos)
        return printf_match.end(), -1
    if not PERCENT_NON_SPEC_RE.match(after):
        errors.append(f"Malformed percent token at {pos}: {text[pos:pos + 8]!r}")
    return pos + 1, -1


def _record_printf_match(match: re.Match[str], printf_seq: list[str], printf_pos: list[tuple[int, str]]) -> None:
    conv = match.group("conv")
    length = match.group("len") or ""
    dyn_w = "*" if match.group("width") == "*" else ""
    dyn_p = ".*" if match.group("prec") == "*" else ""
    canonical = f"%{dyn_w}{dyn_p}{length}{PRINTF_TYPE_FAMILY[conv]}"
    pos_str = match.group("pos")
    if pos_str:
        printf_pos.append((int(pos_str), canonical))
    else:
        printf_seq.append(canonical)


def _scan_brace_token(
    text: str, pos: int, brace_depth: int, braces: Counter[str], errors: list[str],
) -> tuple[int, int]:
    if text[pos] == "{":
        if pos + 1 < len(text) and text[pos + 1] == "{":
            return pos + 2, brace_depth
        match = BRACE_RE.match(text, pos)
        if match:
            align = f",{match.group('align')}" if match.group("align") else ""
            fmt = f":{match.group('fmt')}" if match.group("fmt") else ""
            braces[f"{{{match.group('index')}{align}{fmt}}}"] += 1
            return match.end(), brace_depth
        return pos + 1, brace_depth + 1
    if pos + 1 < len(text) and text[pos + 1] == "}":
        return pos + 2, brace_depth
    if brace_depth <= 0:
        errors.append(f"Unmatched '}}' at index {pos}")
        return pos + 1, 0
    return pos + 1, brace_depth - 1


def extract_placeholder_signature(text: str) -> PlaceholderSignature:
    printf_seq: list[str] = []
    printf_pos: list[tuple[int, str]] = []
    braces: Counter[str] = Counter()
    named: Counter[str] = Counter()
    errors: list[str] = []
    pos, length, last_named_end, brace_depth = 0, len(text), -1, 0
    while pos < length:
        ch = text[pos]
        if ch == "%":
            pos, last_named_end = _scan_percent_token(text, pos, last_named_end, printf_seq, printf_pos, named, errors)
        elif ch in "{}":
            pos, brace_depth = _scan_brace_token(text, pos, brace_depth, braces, errors)
            last_named_end = -1
        else:
            pos += 1
    if brace_depth != 0:
        errors.append("Unclosed '{' placeholder")
    return PlaceholderSignature(
        printf_ordered=tuple(printf_seq),
        printf_positional=tuple(sorted(printf_pos)),
        brace_counts=tuple(sorted(braces.items())),
        named_counts=tuple(sorted(named.items())),
        syntax_errors=tuple(errors),
    )


def parse_fontconfig_text(content: str) -> tuple[dict[str, str], list[str]]:
    entries: dict[str, str] = {}
    duplicates: list[str] = []
    for raw_line in content.splitlines():
        line = raw_line.lstrip("\ufeff")
        if len(line) < 8 or not line.startswith("tr "):
            continue
        key_start = line.find('"')
        key_end = line.find('"', key_start + 1)
        eq_pos = line.find("=", key_end) if key_end >= 0 else -1
        val_start = line.find('"', eq_pos) if eq_pos >= 0 else -1
        val_end = line.rfind('"')
        if min(key_start, key_end, eq_pos, val_start) < 0 or val_end <= val_start:
            continue
        key = line[key_start + 1:key_end]
        if not key:
            continue
        value = line[val_start + 1:val_end].replace("\\n", "\n").replace('\\"', '"').replace("\\\\", "\\")
        if key in entries:
            duplicates.append(key)
        entries[key] = value
    return entries, duplicates


def load_locale_dictionary(path: Path) -> tuple[dict[str, str], list[str]]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        raw = json.loads(text)
        if not isinstance(raw, dict):
            raise ValueError(f"Expected JSON object in {path}")
        return {str(k): v for k, v in raw.items()}, []
    return parse_fontconfig_text(text)


def _find_locale_file(directory: Path, locale: str) -> Path | None:
    for name in (f"{locale}.json", f"FontConfig_{locale}.txt", f"locale_{locale}.json"):
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


def load_locales_dir(directory: Path) -> tuple[dict[str, dict[str, str]], dict[str, list[str]]]:
    dictionaries: dict[str, dict[str, str]] = {}
    duplicates_by_locale: dict[str, list[str]] = {}
    for locale in EXPECTED_LOCALES:
        candidate = _find_locale_file(directory, locale)
        if candidate is None:
            continue
        entries, dups = load_locale_dictionary(candidate)
        dictionaries[locale] = entries
        if dups:
            duplicates_by_locale[locale] = dups
    return dictionaries, duplicates_by_locale


def check_value_quality(
    locale: str, key: str, value: object, *,
    allow_empty: bool = False, check_hangul: bool = True, check_syntax: bool = True,
) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    if not isinstance(value, str):
        issues.append(_violation("empty_or_blank_value", locale, key, f"Non-string translation value: {type(value).__name__}"))
        return issues
    if not value.strip():
        if not allow_empty:
            issues.append(_violation("empty_or_blank_value", locale, key, "Translation value is empty or whitespace-only"))
        return issues
    if UNTRANSLATED_TOKEN_RE.search(value):
        issues.append(_violation("untranslated_placeholder", locale, key, f"Untranslated debug placeholder in {value[:80]!r}"))
    if STANDALONE_QMARK_RE.search(value):
        issues.append(_violation("suspicious_qmark_stub", locale, key, f"Standalone '???' stub in {value[:80]!r}"))
    if check_hangul and locale != "ko-KR" and HANGUL_RE.search(value):
        issues.append(_violation("residual_hangul", locale, key, f"Residual Hangul characters in {value[:80]!r}"))
    if check_syntax:
        for err in extract_placeholder_signature(value).syntax_errors:
            issues.append(_violation("malformed_placeholder", locale, key, err))
    return issues


def audit_multilocale_dictionaries(
    dictionaries: dict[str, dict[str, str]], baseline_locale: str = "zh-Hans", *, allow_qmark_stub: bool = False,
) -> dict:
    if not dictionaries:
        raise ValueError("At least one locale dictionary is required")
    if baseline_locale not in dictionaries:
        baseline_locale = "ko-KR" if "ko-KR" in dictionaries else sorted(dictionaries)[0]
    violations: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    baseline = dictionaries[baseline_locale]
    baseline_keys = set(baseline.keys())
    baseline_sigs = {k: extract_placeholder_signature(v) for k, v in baseline.items() if isinstance(v, str)}
    for locale in sorted(dictionaries):
        _audit_single_locale_against_baseline(
            locale, dictionaries[locale], baseline_locale, baseline_keys, baseline_sigs,
            violations, warnings, allow_qmark_stub=allow_qmark_stub,
        )
    return _build_report(violations, warnings, {
        "baseline_locale": baseline_locale,
        "locales_checked": sorted(dictionaries.keys()),
        "baseline_key_count": len(baseline_keys),
    })


def _audit_single_locale_against_baseline(
    locale: str, target: dict[str, str], baseline_locale: str,
    baseline_keys: set[str], baseline_sigs: dict[str, PlaceholderSignature],
    violations: list[dict[str, str]], warnings: list[dict[str, str]], *, allow_qmark_stub: bool,
) -> None:
    target_keys = set(target.keys())
    if locale != baseline_locale:
        for key in sorted(baseline_keys - target_keys):
            violations.append(_violation("missing_key", locale, key, f"Missing key relative to baseline '{baseline_locale}'"))
        for key in sorted(target_keys - baseline_keys):
            violations.append(_violation("extra_key", locale, key, f"Extra key not present in baseline '{baseline_locale}'"))
    for key in sorted(target_keys):
        _audit_single_entry(locale, key, target[key], baseline_locale, baseline_sigs, violations, warnings, allow_qmark_stub)


def _audit_single_entry(
    locale: str, key: str, value: object, baseline_locale: str,
    baseline_sigs: dict[str, PlaceholderSignature],
    violations: list[dict[str, str]], warnings: list[dict[str, str]], allow_qmark_stub: bool,
) -> None:
    for issue in check_value_quality(locale, key, value):
        if allow_qmark_stub and issue["rule"] == "suspicious_qmark_stub":
            warnings.append(issue)
        else:
            violations.append(issue)
    if locale == baseline_locale or key not in baseline_sigs or not isinstance(value, str) or not value.strip():
        return
    target_sig = extract_placeholder_signature(value)
    if target_sig.comparison_key() != baseline_sigs[key].comparison_key():
        detail = f"Expected {baseline_sigs[key].to_dict()}, got {target_sig.to_dict()}"
        violations.append(_violation("placeholder_mismatch", locale, key, detail))


def _load_static_polisher_corpus() -> tuple[dict[str, tuple[str, bool]], int]:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from kritika_client_toolkit.localization_polisher import (
        catalog, labels, words_descriptions, words_fixtures, words_world,
    )
    entries: dict[str, tuple[str, bool]] = {}
    for key, edit in catalog.EDITS.items():
        entries[f"catalog.EDITS:{key}"] = (edit.replacement, edit.replacement == "" and edit.start < edit.stop)
    for prefix, mapping in (
        ("labels.NAMES", labels.NAMES), ("labels.DIRECT", labels.DIRECT),
        ("words_descriptions.WORDS", words_descriptions.WORDS),
        ("words_world.WORDS", words_world.WORDS), ("words_fixtures.WORDS", words_fixtures.WORDS),
    ):
        for key, value in mapping.items():
            entries[f"{prefix}:{key}"] = (value, False)
    return entries, len(entries)


def run_static_baseline_gate(catalog_path: Path = DEFAULT_CATALOG_PATH) -> dict:
    catalog_violations, catalog_meta = validate_language_catalog(catalog_path)
    entries, total_entries = _load_static_polisher_corpus()
    violations = list(catalog_violations)
    for scoped_key, (value, allow_empty) in entries.items():
        violations.extend(check_value_quality("zh-Hans", scoped_key, value, allow_empty=allow_empty))
    return _build_report(violations, [], {**catalog_meta, "static_entries_checked": total_entries})


def audit_server_locale_json(json_path: Path, locale: str = "zh-Hans", *, allow_qmark_stub: bool = False) -> dict:
    entries, _ = load_locale_dictionary(json_path)
    violations: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    printf_keys = named_keys = brace_keys = 0
    for key, value in entries.items():
        for issue in check_value_quality(locale, key, value, check_syntax=False):
            target_list = warnings if (allow_qmark_stub and issue["rule"] == "suspicious_qmark_stub") else violations
            target_list.append(issue)
        if isinstance(value, str) and ("%" in value or "{" in value):
            sig = extract_placeholder_signature(value)
            printf_keys += int(bool(sig.printf_ordered or sig.printf_positional))
            named_keys += int(bool(sig.named_counts))
            brace_keys += int(bool(sig.brace_counts))
    return _build_report(violations, warnings, {
        "source": str(json_path), "locale": locale, "entries_checked": len(entries),
        "printf_keys": printf_keys, "named_keys": named_keys, "brace_keys": brace_keys,
    })


def _build_report(violations: list[dict[str, str]], warnings: list[dict[str, str]], meta: dict) -> dict:
    return {
        "verdict": "PASS" if not violations else "FAIL",
        "violation_count": len(violations),
        "warning_count": len(warnings),
        "violations_by_rule": dict(sorted(Counter(v["rule"] for v in violations).items())),
        "warnings_by_rule": dict(sorted(Counter(w["rule"] for w in warnings).items())),
        "violations": violations,
        "warnings": warnings,
        **meta,
    }


def _parse_locale_file_args(items: list[str]) -> dict[str, dict[str, str]]:
    dictionaries: dict[str, dict[str, str]] = {}
    for spec in items:
        if "=" not in spec:
            raise ValueError(f"Invalid --locale-file argument (expected locale=path): {spec!r}")
        locale, raw_path = spec.split("=", 1)
        entries, _ = load_locale_dictionary(Path(raw_path))
        dictionaries[locale.strip()] = entries
    return dictionaries


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="L198 16-locale key diff and placeholder consistency release gate")
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG_PATH, help="Path to p18_language_catalog.json")
    parser.add_argument("--locales-dir", type=Path, help="Directory with <locale>.json or FontConfig_<locale>.txt files")
    parser.add_argument("--locale-file", action="append", default=[], help="Explicit locale=path pair (repeatable)")
    parser.add_argument("--baseline", default="zh-Hans", help="Baseline locale for cross-locale diff (default: zh-Hans)")
    parser.add_argument("--server-locale-json", type=Path, help="Audit an external server locale JSON (e.g. locale_zh.json)")
    parser.add_argument("--allow-qmark-stub", action="store_true", help="Downgrade standalone '???' to non-blocking warning")
    parser.add_argument("--output", type=Path, help="Optional file path to write JSON report")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.server_locale_json:
        report = audit_server_locale_json(args.server_locale_json, allow_qmark_stub=args.allow_qmark_stub)
    elif args.locales_dir or args.locale_file:
        cat_violations, cat_meta = validate_language_catalog(args.catalog)
        dictionaries, _ = load_locales_dir(args.locales_dir) if args.locales_dir else ({}, {})
        dictionaries.update(_parse_locale_file_args(args.locale_file))
        report = audit_multilocale_dictionaries(dictionaries, args.baseline, allow_qmark_stub=args.allow_qmark_stub)
        if cat_violations:
            merged_meta = {**cat_meta, "baseline_locale": report["baseline_locale"], "locales_checked": report["locales_checked"]}
            report = _build_report(cat_violations + report["violations"], report["warnings"], merged_meta)
    else:
        report = run_static_baseline_gate(args.catalog)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
