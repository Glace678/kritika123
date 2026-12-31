# 【模块职责】L198 独立本地化铁闸：校验 16 语种清单、跨语种键集合差分、空值/调试占位符及三类占位符一致性。
# 【上游入口与下游输出】支持 CLI 与 Python 导入，读取 p18_language_catalog.json、静态词表及多语种 JSON/FontConfig，输出结构化 JSON 报告与退出码。
# 【线程模型与不变量】纯只读审计，不修改任何词库或存量文件；保留 %rate%% 双百分号转义与 catalog.EDITS 合法删字补丁零误报。
# 【安全修改指南】变更规则后须运行 tests/test_l198_ui_localization_zero_missing_gate.py 与默认静态巡检并确认零误报。

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys
from typing import Any

EXPECTED_LOCALES = frozenset({
    "ko-KR", "zh-Hans", "zh-Hant", "en-EN",
    "ja-JP", "ru-RU", "th-TH", "pt-BR",
    "id-ID", "vi-VN", "es-ES", "fr-FR",
    "de-DE", "tr-TR", "pl-PL", "it-IT",
})
REQUIRED_CATALOG_SECTIONS = ("archive", "font", "items")

SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
HANGUL_RE = re.compile(r"[\u1100-\u11ff\u3130-\u318f\ua960-\ua97f\uac00-\ud7ff\uffa0-\uffdc]")
DEBUG_STUB_RE = re.compile(r"\bTODO\b|\bTBD\b|\[MISSING\]|UI_STRING_KEY_")
QMARK_STUB_RE = re.compile(r"(?<!\?)\?\?\?(?!\?)")

NAMED_RE = re.compile(r"%[A-Za-z][A-Za-z0-9_]*%")
PRINTF_RE = re.compile(
    r"%(?:(?P<pos>[1-9]\d*)\$)?"
    r"(?P<flags>[-+#0]*)"
    r"(?P<width>\*|\d+)?"
    r"(?:\.(?P<prec>\*|\d+))?"
    r"(?P<len>hh|h|ll|l|j|z|t|L)?"
    r"(?P<conv>[diuoxXfFeEgGaAcspn])"
)
BRACE_RE = re.compile(r"\{(?P<index>\d+)(?:,(?P<align>-?\d+))?(?::(?P<fmt>[^}{}]+))?\}")
BRACE_UNCLOSED_RE = re.compile(r"\{\d+(?:,-?\d+)?(?::[^}{}]*)?$")
PERCENT_NON_SPEC_RE = re.compile(r"^(?:$|\s|[^A-Za-z0-9_.*+\-#$%])")
PRECEDING_DIGIT_RE = re.compile(r"[0-9][ \t]*$")
MALFORMED_PRINTF_RE = re.compile(
    r"%(?:[1-9]\d*\$)?[-+#0]*(?:\*|\d+)?(?:\.(?:\*|\d+))?(?:hh|h|ll|l|j|z|t|L)?[A-Za-z]"
)

PRINTF_FAMILY = {
    "d": "int", "i": "int",
    "u": "uint", "o": "uint", "x": "uint", "X": "uint",
    "f": "float", "F": "float", "e": "float", "E": "float",
    "g": "float", "G": "float", "a": "float", "A": "float",
    "s": "str", "c": "char", "p": "ptr", "n": "count_ptr",
}


@dataclass
class PlaceholderSignature:
    printf_specs: list[tuple[int | None, str, str]] = field(default_factory=list)
    brace_specs: list[tuple[int, str]] = field(default_factory=list)
    named_specs: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "printf": [raw for _, raw, _ in self.printf_specs],
            "brace": [raw for _, raw in self.brace_specs],
            "named": list(self.named_specs),
            "errors": list(self.errors),
        }


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _make_violation(category: str, locale: str, key: str, message: str) -> dict[str, str]:
    return {"category": category, "locale": locale, "key": key, "message": message}


def _scan_percent(
    text: str, pos: int, sig: PlaceholderSignature, last_named_end: int
) -> tuple[int, int]:
    if pos + 1 < len(text) and text[pos + 1] == "%":
        return pos + 2, -1
    named = NAMED_RE.match(text, pos)
    if named:
        sig.named_specs.append(named.group(0))
        return named.end(), named.end()
    after = text[pos + 1:]
    if pos == last_named_end and PERCENT_NON_SPEC_RE.match(after):
        return pos + 1, -1
    preceded_digit = bool(PRECEDING_DIGIT_RE.search(text[:pos]))
    if preceded_digit and PERCENT_NON_SPEC_RE.match(after):
        return pos + 1, -1
    pf = PRINTF_RE.match(text, pos)
    if pf:
        next_char = text[pf.end():pf.end() + 1]
        if preceded_digit and next_char.isascii() and next_char.isalpha():
            return pos + 1, -1
        pos_str = pf.group("pos")
        pos_num = int(pos_str) if pos_str else None
        canonical = f"{PRINTF_FAMILY[pf.group('conv')]}:{pf.group('len') or ''}"
        sig.printf_specs.append((pos_num, pf.group(0), canonical))
        return pf.end(), -1
    if preceded_digit:
        return pos + 1, -1
    if MALFORMED_PRINTF_RE.match(text, pos):
        sig.errors.append(f"malformed percent token at {pos}: {text[pos:pos + 8]!r}")
    return pos + 1, -1


def _scan_brace(text: str, pos: int, sig: PlaceholderSignature) -> int:
    ch = text[pos]
    if ch == "{":
        if pos + 1 < len(text) and text[pos + 1] == "{":
            return pos + 2
        bm = BRACE_RE.match(text, pos)
        if bm:
            sig.brace_specs.append((int(bm.group("index")), bm.group(0)))
            return bm.end()
        if BRACE_UNCLOSED_RE.match(text[pos:]):
            sig.errors.append(f"unclosed brace placeholder at {pos}: {text[pos:pos + 12]!r}")
        return pos + 1
    if pos + 1 < len(text) and text[pos + 1] == "}":
        return pos + 2
    return pos + 1


def extract_placeholder_signature(text: str) -> PlaceholderSignature:
    sig = PlaceholderSignature()
    pos, length, last_named_end = 0, len(text), -1
    while pos < length:
        ch = text[pos]
        if ch == "%":
            pos, last_named_end = _scan_percent(text, pos, sig, last_named_end)
        elif ch in "{}":
            pos = _scan_brace(text, pos, sig)
            last_named_end = -1
        else:
            pos += 1
    return sig


def _compare_printf(base: PlaceholderSignature, tgt: PlaceholderSignature) -> list[str]:
    base_pos = [s for s in base.printf_specs if s[0] is not None]
    tgt_pos = [s for s in tgt.printf_specs if s[0] is not None]
    if bool(base_pos) != bool(tgt_pos):
        return ["printf style mismatch (positional vs sequential)"]
    if not base_pos:
        b_seq = [s[2] for s in base.printf_specs]
        t_seq = [s[2] for s in tgt.printf_specs]
        if b_seq != t_seq:
            b_raw = [s[1] for s in base.printf_specs]
            t_raw = [s[1] for s in tgt.printf_specs]
            return [f"printf mismatch: expected {b_raw}, got {t_raw}"]
        return []
    b_map = {s[0]: s[2] for s in base_pos}
    t_map = {s[0]: s[2] for s in tgt_pos}
    if b_map != t_map:
        return [f"positional printf mismatch: expected {b_map}, got {t_map}"]
    return []


def compare_placeholder_signatures(
    base: PlaceholderSignature, tgt: PlaceholderSignature
) -> list[str]:
    issues = _compare_printf(base, tgt)
    b_brace = Counter(idx for idx, _ in base.brace_specs)
    t_brace = Counter(idx for idx, _ in tgt.brace_specs)
    if b_brace != t_brace:
        issues.append(f"brace placeholder mismatch: expected {dict(b_brace)}, got {dict(t_brace)}")
    b_named = Counter(base.named_specs)
    t_named = Counter(tgt.named_specs)
    if b_named != t_named:
        issues.append(f"named placeholder mismatch: expected {dict(b_named)}, got {dict(t_named)}")
    return issues


def _validate_catalog_section(locale: str, sec_name: str, entry: Any) -> list[dict[str, str]]:
    key_prefix = f"locales.{locale}.{sec_name}"
    if not isinstance(entry, dict):
        return [_make_violation("catalog_metadata", locale, key_prefix, "missing or invalid section")]
    issues: list[dict[str, str]] = []
    name = entry.get("name")
    if not isinstance(name, str) or not name.strip():
        issues.append(_make_violation("catalog_metadata", locale, f"{key_prefix}.name", "invalid name"))
    size = entry.get("bytes")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        issues.append(_make_violation("catalog_metadata", locale, f"{key_prefix}.bytes", f"non-positive bytes: {size!r}"))
    digest = entry.get("sha256")
    if not isinstance(digest, str) or not SHA256_HEX_RE.match(digest):
        issues.append(_make_violation("catalog_metadata", locale, f"{key_prefix}.sha256", f"invalid sha256: {digest!r}"))
    return issues


def validate_language_catalog(catalog_path: Path) -> dict[str, Any]:
    violations: list[dict[str, str]] = []
    if not catalog_path.is_file():
        violations.append(_make_violation("catalog_metadata", "_catalog", str(catalog_path), "catalog file missing"))
        return {"checked_locales": 0, "violations": violations}
    raw = json.loads(catalog_path.read_text(encoding="utf-8"))
    locales_map = raw.get("locales") if isinstance(raw, dict) else None
    if not isinstance(locales_map, dict):
        violations.append(_make_violation("catalog_metadata", "_catalog", "locales", "missing locales map"))
        return {"checked_locales": 0, "violations": violations}
    present = set(locales_map.keys())
    for loc in sorted(EXPECTED_LOCALES - present):
        violations.append(_make_violation("catalog_metadata", loc, f"locales.{loc}", "missing expected locale"))
    for loc in sorted(present - EXPECTED_LOCALES):
        violations.append(_make_violation("catalog_metadata", loc, f"locales.{loc}", "unexpected locale"))
    for loc in sorted(present):
        loc_obj = locales_map.get(loc)
        if not isinstance(loc_obj, dict):
            violations.append(_make_violation("catalog_metadata", loc, f"locales.{loc}", "locale entry not object"))
            continue
        for sec in REQUIRED_CATALOG_SECTIONS:
            violations.extend(_validate_catalog_section(loc, sec, loc_obj.get(sec)))
    return {"checked_locales": len(present & EXPECTED_LOCALES), "violations": violations}


def parse_fontconfig_text(text: str) -> dict[str, str]:
    entries: dict[str, str] = {}
    for raw_line in text.lstrip("\ufeff").splitlines():
        if len(raw_line) < 8 or not raw_line.startswith("tr "):
            continue
        k_start = raw_line.find('"')
        k_end = raw_line.find('"', k_start + 1) if k_start >= 0 else -1
        eq_pos = raw_line.find("=", k_end) if k_end >= 0 else -1
        v_start = raw_line.find('"', eq_pos) if eq_pos >= 0 else -1
        v_end = raw_line.rfind('"')
        if k_start < 0 or k_end < 0 or eq_pos < 0 or v_start < 0 or v_end <= v_start:
            continue
        key = raw_line[k_start + 1:k_end]
        if not key:
            continue
        val = (
            raw_line[v_start + 1:v_end]
            .replace("\\n", "\n")
            .replace('\\"', '"')
            .replace("\\\\", "\\")
        )
        entries[key] = val
    return entries


def load_locale_dictionary(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        loaded = json.loads(text)
        if not isinstance(loaded, dict):
            raise ValueError(f"Expected JSON object in {path}")
        return {str(k): (v if isinstance(v, str) else "") for k, v in loaded.items()}
    return parse_fontconfig_text(text)


def load_locale_dir(directory: Path) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    for child in sorted(directory.iterdir()):
        if not child.is_file():
            continue
        name = child.name
        if name.startswith("FontConfig_") and name.endswith(".txt"):
            locale = name[len("FontConfig_"):-len(".txt")]
            result[locale] = load_locale_dictionary(child)
        elif child.suffix.lower() == ".json":
            result[child.stem] = load_locale_dictionary(child)
    return result


def check_text_value(
    locale: str, key: str, value: Any, *,
    allow_empty_deletion: bool = False, check_hangul: bool = True,
    strict_qmark: bool = True, check_qmark: bool = True,
) -> tuple[list[dict[str, str]], list[dict[str, str]], PlaceholderSignature]:
    violations: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    if not isinstance(value, str) or value.strip() == "":
        if not (allow_empty_deletion and value == ""):
            violations.append(_make_violation("empty_value", locale, key, "empty or whitespace-only translation"))
        return violations, warnings, PlaceholderSignature()
    if DEBUG_STUB_RE.search(value):
        violations.append(_make_violation("untranslated_placeholder", locale, key, f"untranslated marker in {value[:60]!r}"))
    if check_qmark and QMARK_STUB_RE.search(value):
        item = _make_violation("suspicious_qmark_stub", locale, key, f"standalone ??? stub in {value[:60]!r}")
        (violations if strict_qmark else warnings).append(item)
    if check_hangul and locale != "ko-KR" and HANGUL_RE.search(value):
        violations.append(_make_violation("hangul_residual", locale, key, f"residual Hangul in {value[:60]!r}"))
    sig = extract_placeholder_signature(value)
    for err in sig.errors:
        violations.append(_make_violation("placeholder_syntax_error", locale, key, err))
    return violations, warnings, sig


def _summarize_violations(violations: list[dict[str, str]]) -> dict[str, int]:
    return dict(sorted(Counter(item["category"] for item in violations).items()))


def audit_locale_dictionaries(
    dictionaries: dict[str, dict[str, str]], *,
    baseline_locale: str = "zh-Hans", strict_qmark: bool = True, check_hangul: bool = True,
) -> dict[str, Any]:
    if not dictionaries:
        return {"verdict": "FAIL", "baseline_locale": baseline_locale, "locales_checked": [], "summary": {"empty_input": 1}, "violations": [_make_violation("empty_input", "_all", "_all", "no locale dictionaries loaded")], "warnings": []}
    if baseline_locale not in dictionaries:
        baseline_locale = "ko-KR" if "ko-KR" in dictionaries else sorted(dictionaries)[0]
    base_dict = dictionaries[baseline_locale]
    base_keys = set(base_dict.keys())
    violations: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    base_sigs: dict[str, PlaceholderSignature] = {}
    for key, val in sorted(base_dict.items()):
        v_list, w_list, sig = check_text_value(baseline_locale, key, val, check_hangul=check_hangul, strict_qmark=strict_qmark)
        violations.extend(v_list)
        warnings.extend(w_list)
        base_sigs[key] = sig
    for locale in sorted(dictionaries):
        if locale != baseline_locale:
            _audit_target_locale(locale, dictionaries[locale], base_keys, base_sigs, violations, warnings, check_hangul=check_hangul, strict_qmark=strict_qmark)
    return {
        "verdict": "FAIL" if violations else "PASS", "baseline_locale": baseline_locale,
        "locales_checked": sorted(dictionaries), "summary": _summarize_violations(violations),
        "warning_summary": _summarize_violations(warnings), "violations": violations, "warnings": warnings,
    }


def _audit_target_locale(
    locale: str, target_dict: dict[str, str], base_keys: set[str],
    base_sigs: dict[str, PlaceholderSignature], violations: list[dict[str, str]],
    warnings: list[dict[str, str]], *, check_hangul: bool, strict_qmark: bool,
) -> None:
    target_keys = set(target_dict.keys())
    for key in sorted(base_keys - target_keys):
        violations.append(_make_violation("missing_key", locale, key, "key missing compared to baseline"))
    for key in sorted(target_keys - base_keys):
        violations.append(_make_violation("extra_key", locale, key, "unexpected extra key not in baseline"))
    for key in sorted(target_keys):
        v_list, w_list, sig = check_text_value(locale, key, target_dict[key], check_hangul=check_hangul, strict_qmark=strict_qmark)
        violations.extend(v_list)
        warnings.extend(w_list)
        if key in base_sigs:
            for msg in compare_placeholder_signatures(base_sigs[key], sig):
                violations.append(_make_violation("placeholder_mismatch", locale, key, msg))


def _load_static_polisher_entries(repo_root: Path) -> list[tuple[str, str, str, bool]]:
    root_str = str(repo_root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    from kritika_client_toolkit.localization_polisher import catalog, direct, labels

    entries: list[tuple[str, str, str, bool]] = []
    for key, edit in sorted(catalog.EDITS.items()):
        is_del = isinstance(edit.start, int) and isinstance(edit.stop, int) and 0 <= edit.start < edit.stop and edit.replacement == ""
        entries.append(("catalog.EDITS", key, edit.replacement, is_del))
    for source, mapping in (("direct.dictionary", direct.dictionary()), ("labels.NAMES", labels.NAMES), ("labels.DIRECT", labels.DIRECT)):
        for key, val in sorted(mapping.items()):
            entries.append((source, key, val, False))
    return entries


def audit_static_corpus(repo_root: Path | None = None, catalog_path: Path | None = None) -> dict[str, Any]:
    root = repo_root or _repo_root()
    cat_report = validate_language_catalog(catalog_path or (root / "config" / "p18_language_catalog.json"))
    violations = list(cat_report["violations"])
    entries = _load_static_polisher_entries(root)
    for source, key, val, is_del in entries:
        v_list, _, _ = check_text_value("zh-Hans", f"{source}:{key}", val, allow_empty_deletion=is_del)
        violations.extend(v_list)
    return {
        "verdict": "FAIL" if violations else "PASS", "catalog_locales_checked": cat_report["checked_locales"],
        "static_entries_checked": len(entries), "summary": _summarize_violations(violations), "violations": violations,
    }


def audit_server_locale_json(json_path: Path, *, locale: str = "zh-Hans", strict_qmark: bool = True) -> dict[str, Any]:
    data = load_locale_dictionary(json_path)
    violations: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    stats = {"printf_keys": 0, "brace_keys": 0, "named_keys": 0}
    for key, val in sorted(data.items()):
        v_list, w_list, sig = check_text_value(locale, key, val, strict_qmark=strict_qmark)
        violations.extend(v_list)
        warnings.extend(w_list)
        stats["printf_keys"] += int(bool(sig.printf_specs))
        stats["brace_keys"] += int(bool(sig.brace_specs))
        stats["named_keys"] += int(bool(sig.named_specs))
    return {
        "verdict": "FAIL" if violations else "PASS", "locale": locale, "entries_checked": len(data),
        "placeholder_stats": stats, "summary": _summarize_violations(violations),
        "warning_summary": _summarize_violations(warnings), "violations": violations, "warnings": warnings,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="L198 16-locale key diff & placeholder gate")
    parser.add_argument("--catalog", type=Path, default=None, help="Path to p18_language_catalog.json")
    parser.add_argument("--locale-dir", type=Path, default=None, help="Directory with <locale>.json or FontConfig_<locale>.txt")
    parser.add_argument("--locale-json", type=Path, default=None, help="Single JSON file mapping locale -> {key: text}")
    parser.add_argument("--baseline-locale", default="zh-Hans", help="Baseline locale for cross-locale diff")
    parser.add_argument("--server-locale-json", type=Path, default=None, help="External server single-locale JSON to audit")
    parser.add_argument("--server-locale", default="zh-Hans", help="Locale tag for --server-locale-json")
    parser.add_argument("--allow-qmark-stub", action="store_true", help="Downgrade standalone ??? stubs to warnings")
    parser.add_argument("--json-out", type=Path, default=None, help="Optional output path for JSON report")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    strict_qmark = not args.allow_qmark_stub
    if args.server_locale_json is not None:
        report = audit_server_locale_json(args.server_locale_json, locale=args.server_locale, strict_qmark=strict_qmark)
    elif args.locale_dir is not None or args.locale_json is not None:
        cat_res = validate_language_catalog(args.catalog or (_repo_root() / "config" / "p18_language_catalog.json"))
        dicts = load_locale_dir(args.locale_dir) if args.locale_dir is not None else json.loads(args.locale_json.read_text(encoding="utf-8-sig"))
        report = audit_locale_dictionaries(dicts, baseline_locale=args.baseline_locale, strict_qmark=strict_qmark)
        report["catalog_locales_checked"] = cat_res["checked_locales"]
        if cat_res["violations"]:
            report["violations"] = cat_res["violations"] + report["violations"]
            report["summary"] = _summarize_violations(report["violations"])
            report["verdict"] = "FAIL"
    else:
        report = audit_static_corpus(catalog_path=args.catalog)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
