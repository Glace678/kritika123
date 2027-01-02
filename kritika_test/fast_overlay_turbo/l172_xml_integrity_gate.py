#!/usr/bin/env python3
# 【模块职责】对 fast_overlay_turbo 全部 7 个 XML 执行编码、拓扑、路径卫生与重复键静态门禁审计。
# 【上游入口与下游输出】只读扫描目标目录 XML，输出基线锁定或严格模式报告并返回零/非零退出码。
# 【线程模型与不变量】纯单线程只读，绝不修改任何 XML、turbo_manifest.json 或 overlay.sha256。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更规则后同步更新基线集合并运行单元测试与 sha256sum 校验。
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

try:
    import l172_fs_guard as fs_guard
except ImportError:
    from . import l172_fs_guard as fs_guard

UTF8_BOM = b"\xef\xbb\xbf"
COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)

EXPECTED_XML_FILES: tuple[str, ...] = (
    "Database/ActionCommandList_Turbo.xml",
    "Database/DBList.xml",
    "Database/OverrideCommandList_Turbo.xml",
    "DefaultHigh.xml",
    "DefaultLow.xml",
    "DefaultMedium.xml",
    "PerformanceStateReferenceTable.xml",
)

ACTION_LIST_FILES: tuple[str, ...] = (
    "Database/ActionCommandList_Turbo.xml",
    "Database/OverrideCommandList_Turbo.xml",
)

PERF_GROUPS: tuple[str, ...] = ("Nvidia", "AMD", "Etc")

# 10 documented historical anomalies locked as read-only baseline exemptions.
HISTORICAL_BASELINE: frozenset[tuple[str, str, str]] = frozenset(
    {
        ("DefaultHigh.xml", "header_contract", "utf8_bom+first_byte_not_lt+xml_comment"),
        ("DefaultLow.xml", "header_contract", "utf8_bom+first_byte_not_lt+xml_comment"),
        ("DefaultMedium.xml", "header_contract", "utf8_bom+first_byte_not_lt+xml_comment"),
        (
            "Database/ActionCommandList_Turbo.xml",
            "action_list_whitespace",
            "/Database/Action/Player/GalaxyLord.xml|GALAXYLORD",
        ),
        (
            "Database/ActionCommandList_Turbo.xml",
            "action_list_whitespace",
            "/Database/Action/Player/BlackLord.xml|BLACKLORD",
        ),
        (
            "Database/ActionCommandList_Turbo.xml",
            "action_list_whitespace",
            "/Database/Action/Player/Fighter.xml|FIGHTER",
        ),
        (
            "Database/ActionCommandList_Turbo.xml",
            "action_list_whitespace",
            "/Database/Action/Projectile/NpcProjectile/BossNpc/Projectile_RgRd05_Ruchia.xml",
        ),
        (
            "Database/OverrideCommandList_Turbo.xml",
            "action_list_whitespace",
            "/Database/Action/Projectile/NpcProjectile/BossNpc/Projectile_RgRd05_Ruchia.xml",
        ),
        ("Database/DBList.xml", "dblist_duplicate_tag", "BattleExpTablePath"),
        ("Database/DBList.xml", "dblist_duplicate_tag", "PreventLeaveInfoPath"),
    }
)


@dataclass(frozen=True)
class Finding:
    file: str
    category: str
    key: str
    detail: str

    def fingerprint(self) -> tuple[str, str, str]:
        return (self.file, self.category, self.key)


def check_encoding_and_header(rel_path: str, raw: bytes) -> tuple[list[Finding], ET.Element | None]:
    findings: list[Finding] = []
    flags: list[str] = []
    has_bom = raw.startswith(UTF8_BOM)
    if has_bom:
        flags.append("utf8_bom")
    if not raw.startswith(b"<"):
        flags.append("first_byte_not_lt")

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        flags.append("utf8_invalid")
        findings.append(Finding(rel_path, "header_contract", "+".join(flags), f"invalid UTF-8: {exc}"))
        return findings, None

    if COMMENT_RE.search(text) or "<!--" in text:
        flags.append("xml_comment")
    if flags:
        findings.append(
            Finding(rel_path, "header_contract", "+".join(flags), f"header contract flags: {', '.join(flags)}")
        )

    parse_text = text[1:] if has_bom else text
    try:
        root = ET.fromstring(parse_text)
    except ET.ParseError as exc:
        findings.append(Finding(rel_path, "xml_syntax", "parse_error", f"XML syntax error: {exc}"))
        return findings, None
    return findings, root


def _validate_action_item(rel_path: str, idx: int, val: str, findings: list[Finding]) -> None:
    stripped = val.strip()
    if not stripped:
        findings.append(Finding(rel_path, "action_list_empty_path", f"item[{idx}]", f"item[{idx}] has empty path"))
        return
    if val != stripped:
        findings.append(
            Finding(
                rel_path,
                "action_list_whitespace",
                stripped,
                f"item[{idx}] has leading/trailing whitespace: {val!r}",
            )
        )
    if "\\" in val:
        findings.append(
            Finding(rel_path, "action_list_backslash", stripped, f"item[{idx}] contains backslash: {val!r}")
        )
    if "|" not in stripped:
        return
    parts = stripped.split("|")
    if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
        findings.append(
            Finding(rel_path, "action_list_invalid_pipe", stripped, f"item[{idx}] has invalid pipe syntax: {val!r}")
        )


def check_action_command_list(rel_path: str, root: ET.Element) -> list[Finding]:
    findings: list[Finding] = []
    action_list = root.find("ActionList")
    if action_list is None:
        return [Finding(rel_path, "action_list_structure", "missing_ActionList", "missing <ActionList> element")]

    seen: Counter[str] = Counter()
    canonical: dict[str, str] = {}
    for idx, elem in enumerate(action_list.findall("item")):
        val = elem.attrib.get("value", "")
        _validate_action_item(rel_path, idx, val, findings)
        stripped = val.strip()
        if not stripped:
            continue
        low = stripped.lower()
        seen[low] += 1
        canonical.setdefault(low, stripped)

    for low, count in sorted(seen.items()):
        if count > 1:
            findings.append(
                Finding(
                    rel_path,
                    "action_list_duplicate",
                    canonical[low],
                    f"duplicate action entry ({count}x): {canonical[low]}",
                )
            )
    return findings


def check_db_list(rel_path: str, root: ET.Element) -> list[Finding]:
    findings: list[Finding] = []
    db_list = root.find("DatabaseList")
    if db_list is None:
        return [Finding(rel_path, "dblist_structure", "missing_DatabaseList", "missing <DatabaseList> element")]

    tag_counts: Counter[str] = Counter()
    for idx, child in enumerate(db_list):
        tag_counts[child.tag] += 1
        val = child.attrib.get("value", "")
        stripped = val.strip()
        if not stripped:
            findings.append(
                Finding(rel_path, "dblist_empty_value", child.tag, f"child[{idx}] <{child.tag}> has empty value")
            )
            continue
        if val != stripped:
            findings.append(
                Finding(
                    rel_path,
                    "dblist_whitespace_value",
                    child.tag,
                    f"child[{idx}] <{child.tag}> has leading/trailing whitespace: {val!r}",
                )
            )
        if not stripped.startswith("/Database/") or "\\" in stripped:
            findings.append(
                Finding(
                    rel_path,
                    "dblist_invalid_path",
                    f"{child.tag}:{stripped}",
                    f"child[{idx}] <{child.tag}> invalid relative path: {val!r}",
                )
            )

    for tag, count in sorted(tag_counts.items()):
        if count > 1:
            findings.append(
                Finding(rel_path, "dblist_duplicate_tag", tag, f"duplicate DBList tag <{tag}> ({count}x)")
            )
    return findings


def _parse_perf_score(
    rel_path: str, group_name: str, idx: int, key: str, raw_val: str, findings: list[Finding]
) -> int | None:
    try:
        score = int(raw_val.strip())
    except ValueError:
        findings.append(
            Finding(
                rel_path,
                "perf_invalid_score",
                f"{group_name}:{key}",
                f"{group_name}[{idx}] non-integer score {raw_val!r} for {key!r}",
            )
        )
        return None
    if score <= 0:
        findings.append(
            Finding(
                rel_path,
                "perf_invalid_score",
                f"{group_name}:{key}",
                f"{group_name}[{idx}] non-positive score {score} for {key!r}",
            )
        )
    return score


def _check_perf_item(
    rel_path: str,
    group_name: str,
    idx: int,
    item: ET.Element,
    seen_keys: dict[str, tuple[str, int | None]],
    findings: list[Finding],
) -> None:
    key_el = item.find("key")
    val_el = item.find("value")
    raw_key = key_el.attrib.get("value", "") if key_el is not None else ""
    raw_val = val_el.attrib.get("value", "") if val_el is not None else ""
    key = raw_key.strip()
    if not key:
        findings.append(Finding(rel_path, "perf_empty_key", f"{group_name}[{idx}]", f"{group_name}[{idx}] empty key"))
        return

    score = _parse_perf_score(rel_path, group_name, idx, key, raw_val, findings)
    low_key = key.lower()
    if low_key not in seen_keys:
        seen_keys[low_key] = (group_name, score)
        return

    prev_group, prev_score = seen_keys[low_key]
    findings.append(
        Finding(
            rel_path,
            "perf_duplicate_key",
            key,
            f"duplicate GPU key {key!r} in {group_name} (first seen in {prev_group})",
        )
    )
    if score is not None and prev_score is not None and score != prev_score:
        findings.append(
            Finding(
                rel_path,
                "perf_score_conflict",
                key,
                f"conflicting scores for {key!r}: {prev_score} ({prev_group}) vs {score} ({group_name})",
            )
        )


def check_performance_table(rel_path: str, root: ET.Element) -> list[Finding]:
    findings: list[Finding] = []
    table = root.find("PerformanceStateReferenceTable")
    if table is None:
        return [
            Finding(
                rel_path,
                "perf_structure",
                "missing_PerformanceStateReferenceTable",
                "missing <PerformanceStateReferenceTable> element",
            )
        ]

    seen_keys: dict[str, tuple[str, int | None]] = {}
    for group_name in PERF_GROUPS:
        group = table.find(group_name)
        if group is None:
            findings.append(
                Finding(rel_path, "perf_missing_group", group_name, f"missing <{group_name}> section")
            )
            continue
        for idx, item in enumerate(group.findall("item")):
            _check_perf_item(rel_path, group_name, idx, item, seen_keys, findings)
    return findings


SEMANTIC_CHECKERS = {
    "Database/ActionCommandList_Turbo.xml": check_action_command_list,
    "Database/OverrideCommandList_Turbo.xml": check_action_command_list,
    "Database/DBList.xml": check_db_list,
    "PerformanceStateReferenceTable.xml": check_performance_table,
}


def audit_directory(target_dir: Path) -> list[Finding]:
    findings: list[Finding] = []
    walk = fs_guard.safe_walk_directory(target_dir)
    for entry in walk.symlinks:
        findings.append(
            Finding(entry.rel_path, "symlink_rejected", entry.entry_type, fs_guard.format_symlink_message(entry))
        )
    for rel_err, err_msg in walk.walk_errors:
        findings.append(Finding(rel_err, "file_read_error", "walk_error", f"failed to scan directory: {err_msg}"))

    discovered = [p.relative_to(target_dir).as_posix() for p in walk.files if p.name.lower().endswith(".xml")]
    discovered_set = set(discovered)
    for expected in EXPECTED_XML_FILES:
        if expected not in discovered_set:
            findings.append(Finding(expected, "missing_xml", expected, f"required XML file missing: {expected}"))

    for rel_path in discovered:
        try:
            raw = (target_dir / rel_path).read_bytes()
        except OSError as exc:
            findings.append(Finding(rel_path, "file_read_error", "read_error", f"failed to read XML file: {exc}"))
            continue
        header_findings, root = check_encoding_and_header(rel_path, raw)
        findings.extend(header_findings)
        checker = SEMANTIC_CHECKERS.get(rel_path)
        if root is not None and checker is not None:
            findings.extend(checker(rel_path, root))
    return findings


def evaluate_findings(findings: list[Finding], strict: bool) -> tuple[bool, list[Finding], list[Finding]]:
    if strict:
        return len(findings) == 0, [], list(findings)
    matched: list[Finding] = []
    unexpected: list[Finding] = []
    for item in findings:
        if item.fingerprint() in HISTORICAL_BASELINE:
            matched.append(item)
        else:
            unexpected.append(item)
    return len(unexpected) == 0, matched, unexpected


def _format_report(
    target_dir: Path,
    strict: bool,
    findings: list[Finding],
    matched: list[Finding],
    unexpected: list[Finding],
    as_json: bool,
) -> str:
    mode = "strict" if strict else "baseline-lock"
    passed = len(unexpected) == 0 if not strict else len(findings) == 0
    if as_json:
        payload = {
            "target_dir": str(target_dir),
            "mode": mode,
            "passed": passed,
            "total_findings": len(findings),
            "baseline_matched": len(matched),
            "baseline_expected": len(HISTORICAL_BASELINE),
            "unexpected_count": len(unexpected),
            "findings": [asdict(f) for f in findings],
            "unexpected": [asdict(f) for f in unexpected],
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    lines = [
        f"[L172 XML Gate] mode={mode} target={target_dir}",
        f"[L172 XML Gate] total={len(findings)} baseline_matched={len(matched)}/{len(HISTORICAL_BASELINE)} "
        f"blocking={len(unexpected)} status={'PASS' if passed else 'FAIL'}",
    ]
    shown = findings if strict else unexpected
    for idx, item in enumerate(shown, start=1):
        lines.append(f"  {idx}. [{item.category}] {item.file} :: {item.key} -> {item.detail}")
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Static XML topology, encoding, and duplicate-key integrity gate for fast_overlay_turbo."
    )
    parser.add_argument(
        "--target-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="Directory containing the fast_overlay_turbo XML files.",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--baseline-lock",
        action="store_true",
        help="Allow only the 10 documented historical anomalies and block any new anomaly (default).",
    )
    mode_group.add_argument(
        "--strict",
        action="store_true",
        help="Require zero anomalies across all XML files.",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    target_dir = args.target_dir.resolve()
    findings = audit_directory(target_dir)
    passed, matched, unexpected = evaluate_findings(findings, strict=args.strict)
    print(_format_report(target_dir, args.strict, findings, matched, unexpected, args.json))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
