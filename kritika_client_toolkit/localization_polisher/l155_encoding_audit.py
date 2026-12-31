# 【模块职责】提供静态词表健康审计、编码洁净度校验与中/韩/英三语词表双向对账机读证据表。
# 【上游入口与下游输出】只读扫描静态 words_*.py 与 catalog.EDITS，或接收多语种键值映射，输出确定性 JSON 字典。
# 【线程模型与不变量】纯函数只读计算，不修改任何输入字典或游戏资源；只报告确凿差异，绝不猜测或补全缺失译文。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改规则后须运行 test_*.py 与 tests/test_l155_*.py，保持 688 词表零误报。

import re
import unicodedata

from . import (
    catalog,
    words_descriptions,
    words_fixture_equipment,
    words_fixture_events,
    words_fixture_teams,
    words_world,
)
from .l155_encoding_audit_pr65 import collect_placeholder_parity_issues
from .polish import HANGUL

SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
QUESTION_RUN = re.compile(r"\?{3}")
UNRESOLVED_UI = re.compile(r"\bUI_STRING_KEY_[A-Za-z0-9_]+")
PLACEHOLDER_TOKEN = re.compile(
    r"%[A-Za-z][A-Za-z0-9_]*%"
    r"|%(?:\d+\$)?[+-]?\d*(?:\.\d+)?[sdifuxX]"
    r"|\{[A-Za-z0-9_]+\}"
    r"|<[^>]+>"
)
EXPECTED_STATIC_WORD_COUNT = 688

STATIC_WORD_MODULES = (
    ("words_world", words_world.WORDS),
    ("words_fixture_equipment", words_fixture_equipment.WORDS),
    ("words_fixture_teams", words_fixture_teams.WORDS),
    ("words_fixture_events", words_fixture_events.WORDS),
    ("words_descriptions", words_descriptions.WORDS),
)


def _is_blank(value):
    return not isinstance(value, str) or not value.strip()


def _is_punctuation_only(value):
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if not stripped:
        return False
    return all(unicodedata.category(ch)[0] in ("P", "S") for ch in stripped if not ch.isspace())


def placeholder_signature(text):
    if not isinstance(text, str):
        return []
    return sorted(PLACEHOLDER_TOKEN.findall(text))


def find_encoding_violations(value, *, forbid_quote=False):
    if not isinstance(value, str):
        return ["non_string_value"]
    reasons = []
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        reasons.append("invalid_utf8_surrogate")
    if "\ufffd" in value:
        reasons.append("replacement_char")
    if "\u25a1" in value:
        reasons.append("tofu_box")
    if "\ufeff" in value:
        reasons.append("embedded_bom")
    if any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in value):
        reasons.append("control_character")
    if forbid_quote and '"' in value:
        reasons.append("unescaped_quote")
    return reasons


def _has_untranslated_placeholder(value):
    if not isinstance(value, str):
        return False
    return bool(QUESTION_RUN.search(value) or UNRESOLVED_UI.search(value))


def _audit_key_order(key):
    return type(key).__name__, str(key)


def _audit_catalog_edits(edits, source_sha256):
    issues = []
    for key, edit in sorted(edits.items(), key=lambda item: _audit_key_order(item[0])):
        findings, _ = catalog.inspect_edit(key, edit)
        reasons = dict.fromkeys(code for code, _ in findings)
        if isinstance(edit, catalog.Edit) and isinstance(edit.replacement, str):
            text = edit.replacement
            if HANGUL.search(text):
                reasons["hangul_residual"] = None
            if QUESTION_RUN.search(text):
                reasons["untranslated_placeholder"] = None
            reasons.update(dict.fromkeys(find_encoding_violations(text)))
        if reasons:
            issues.append({"key": key, "reasons": list(reasons)})
    return catalog.is_sha256_hex(source_sha256), issues


def _scan_word_module(module_name, words, seen_by_key, findings):
    for key in sorted(words, key=_audit_key_order):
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


def audit_static_words_corpus(modules=None, edits=None, source_sha256=None):
    module_list = STATIC_WORD_MODULES if modules is None else modules
    edit_map = catalog.EDITS if edits is None else edits
    src_sha = catalog.SOURCE_SHA256 if source_sha256 is None else source_sha256

    seen_by_key = {}
    by_module = {}
    findings = {
        "invalid_sha256_keys": [],
        "blank_values": [],
        "hangul_residuals": [],
        "encoding_violations": [],
        "untranslated_placeholders": [],
        "punctuation_only_values": [],
    }
    for module_name, words in module_list:
        by_module[module_name] = len(words)
        _scan_word_module(module_name, words, seen_by_key, findings)

    duplicate_keys = [
        {"key": key, "modules": mods}
        for key, mods in sorted(seen_by_key.items(), key=lambda item: _audit_key_order(item[0]))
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


def _placeholder_mismatch(texts):
    # Preserve markup and literal marker reports, then validate typed arguments in calling order.
    signatures = {locale: placeholder_signature(value) for locale, value in texts.items()}
    values = iter(signatures.values())
    first = next(values)
    if any(tokens != first for tokens in values):
        return signatures
    reference, *translations = texts.values()
    if not isinstance(reference, str):
        return None
    for value in translations:
        if not isinstance(value, str) or value == reference:
            continue
        issues, _, _ = collect_placeholder_parity_issues(reference, value)
        if issues:
            return {**signatures, "reasons": issues}
    return None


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
        mismatch = _placeholder_mismatch({"source": source_map[key], "target": target_map[key]})
        if mismatch is not None:
            placeholder_mismatch.append({"key": key, **mismatch})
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
    locales = (("ko", ko_map), ("en", en_map), ("zh", zh_map))
    mismatches = []
    for key in sorted(set(ko_map) | set(en_map) | set(zh_map)):
        present = {locale: mapping[key] for locale, mapping in locales if key in mapping}
        if len(present) < 2:
            continue
        mismatch = _placeholder_mismatch(present)
        if mismatch is not None:
            mismatches.append({"key": key, "ko": None, "en": None, "zh": None, **mismatch})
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
