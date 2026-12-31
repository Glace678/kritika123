#!/usr/bin/env python3
# 【模块职责】实现 L194 跨仓双模动作/技能契约规范化审计器、DBList 双向路径校验与只读基线锁。
# 【上游入口与下游输出】只读扫描客户端 fast_overlay_turbo 与可选服务端清单，输出 JSON/文本报告及零/非零退出码。
# 【线程模型与不变量】纯单线程只读，严禁修改任何存量 XML 或 overlay.sha256；基线锁仅豁免 7 项已知卫生偏差。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更基线或校验规则后须运行 test_l194_skill_action_crossref.py 与 L172 门禁。
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path
import sys
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from l194_contract_parser import (  # noqa: E402
    ContractFinding,
    NormalizedActionEntry,
    XmlTagCoord,
    audit_client_action_list,
    audit_server_action_list,
    audit_server_skill_list,
    parse_dblist_children_expat,
)

REPO_ROOT = TOOLS_DIR.parent
DEFAULT_CLIENT_DIR = REPO_ROOT / "kritika_test" / "fast_overlay_turbo"
DEFAULT_SERVER_DBLIST = REPO_ROOT.parent / "kritika_zero" / "resource-minimal" / "Common" / "Database" / "DBList.xml"

ACTION_CMD_REL = "Database/ActionCommandList_Turbo.xml"
OVERRIDE_CMD_REL = "Database/OverrideCommandList_Turbo.xml"
DBLIST_REL = "Database/DBList.xml"

REQUIRED_DBLIST_KEYS: tuple[str, ...] = (
    "ActionListFilePath",
    "ActionCommandListFilePath",
    "OverrideCommandListFilePath",
    "SkillListFilePath",
    "ClassListFilePath",
)

TURBO_FALLBACK_MAP: dict[str, str] = {
    "ActionListFilePath": ACTION_CMD_REL,
    "ActionCommandListFilePath": ACTION_CMD_REL,
    "OverrideCommandListFilePath": OVERRIDE_CMD_REL,
}

# Exact 7 documented historical client hygiene anomalies locked read-only.
# Logical failures (dangling overrides, duplicates, traversal, server violations) are NEVER exempted.
BASELINE_LOCK_FINGERPRINTS: frozenset[tuple[str, str, str]] = frozenset(
    {
        (ACTION_CMD_REL, "trailing_whitespace", "/Database/Action/Player/GalaxyLord.xml|GALAXYLORD"),
        (ACTION_CMD_REL, "trailing_whitespace", "/Database/Action/Player/BlackLord.xml|BLACKLORD"),
        (ACTION_CMD_REL, "trailing_whitespace", "/Database/Action/Player/Fighter.xml|FIGHTER"),
        (ACTION_CMD_REL, "trailing_whitespace", "/Database/Action/Projectile/NpcProjectile/BossNpc/Projectile_RgRd05_Ruchia.xml"),
        (OVERRIDE_CMD_REL, "trailing_whitespace", "/Database/Action/Projectile/NpcProjectile/BossNpc/Projectile_RgRd05_Ruchia.xml"),
        (DBLIST_REL, "dblist_duplicate_tag", "BattleExpTablePath:2"),
        (DBLIST_REL, "dblist_duplicate_tag", "PreventLeaveInfoPath:2"),
    }
)


def _resolve_client_target(client_dir: Path, key: str, value: str) -> dict[str, Any]:
    rel_target = value.lstrip("/")
    if (client_dir / rel_target).is_file():
        return {"key": key, "client_value": value, "resolution": "direct_exists", "resolved_file": rel_target}
    fallback_rel = TURBO_FALLBACK_MAP.get(key)
    if fallback_rel and (client_dir / fallback_rel).is_file():
        return {"key": key, "client_value": value, "resolution": "mapped_to_turbo_overlay", "resolved_file": fallback_rel}
    if value.endswith("_Turbo.xml"):
        return {"key": key, "client_value": value, "resolution": "missing_turbo_target", "resolved_file": rel_target}
    return {"key": key, "client_value": value, "resolution": "stock_external", "resolved_file": None}


def _check_dblist_tag_values(rel_path: str, tags: list[XmlTagCoord], findings: list[ContractFinding]) -> None:
    for item in tags:
        raw_val = item.value
        stripped = raw_val.strip()
        if not stripped:
            findings.append(ContractFinding(
                rel_path, "dblist_empty_value", item.tag, item.tag,
                item.line, item.column, item.item_index, f"DBList child #{item.item_index} <{item.tag}> has empty value",
            ))
            continue
        if raw_val != stripped:
            findings.append(ContractFinding(
                rel_path, "dblist_whitespace_value", item.tag, item.tag,
                item.line, item.column, item.item_index,
                f"DBList child #{item.item_index} <{item.tag}> has leading/trailing whitespace: {raw_val!r}",
            ))
        if ".." in stripped:
            findings.append(ContractFinding(
                rel_path, "path_traversal", f"{item.tag}:{stripped}", item.tag,
                item.line, item.column, item.item_index,
                f"DBList child #{item.item_index} <{item.tag}> contains forbidden '..': {raw_val!r}",
            ))
        if not stripped.startswith("/Database/") or "\\" in stripped:
            findings.append(ContractFinding(
                rel_path, "dblist_invalid_path", f"{item.tag}:{stripped}", item.tag,
                item.line, item.column, item.item_index,
                f"DBList child #{item.item_index} <{item.tag}> invalid path: {raw_val!r}",
            ))


def _check_dblist_duplicates(
    rel_path: str, tags: list[XmlTagCoord], by_tag: dict[str, list[XmlTagCoord]], findings: list[ContractFinding]
) -> None:
    for tag, count in sorted(Counter(item.tag for item in tags).items()):
        if count <= 1:
            continue
        occs = by_tag[tag]
        second = occs[1]
        is_req = tag in REQUIRED_DBLIST_KEYS
        cat = "dblist_duplicate_required_key" if is_req else "dblist_duplicate_tag"
        fp_key = tag if is_req else f"{tag}:{count}"
        findings.append(ContractFinding(
            rel_path, cat, fp_key, tag, second.line, second.column, second.item_index,
            f"duplicate DBList tag <{tag}> ({count}x; items {[o.item_index for o in occs]})",
        ))


def _check_required_dblist_keys(
    rel_path: str, client_dir: Path, by_tag: dict[str, list[XmlTagCoord]], findings: list[ContractFinding]
) -> list[dict[str, Any]]:
    resolutions: list[dict[str, Any]] = []
    for key in REQUIRED_DBLIST_KEYS:
        occs = by_tag.get(key, [])
        if not occs:
            findings.append(ContractFinding(
                rel_path, "dblist_missing_required_key", key, key, 1, 0, 0, f"missing required DBList key <{key}>"
            ))
            continue
        info = _resolve_client_target(client_dir, key, occs[0].value.strip())
        resolutions.append(info)
        if info["resolution"] == "missing_turbo_target":
            findings.append(ContractFinding(
                rel_path, "dblist_missing_turbo_target", key, key,
                occs[0].line, occs[0].column, occs[0].item_index,
                f"DBList <{key}> points to missing Turbo file {occs[0].value!r}",
            ))
    return resolutions


def _compare_server_dblist(
    client_by_tag: dict[str, list[XmlTagCoord]], server_dblist_path: Path | None
) -> dict[str, Any]:
    if server_dblist_path is None or not server_dblist_path.is_file():
        return {"status": "not_provided", "server_dblist": str(server_dblist_path) if server_dblist_path else None}
    server_tags, parse_errors = parse_dblist_children_expat(str(server_dblist_path), server_dblist_path.read_bytes())
    if parse_errors:
        return {"status": "parse_error", "server_dblist": str(server_dblist_path), "errors": len(parse_errors)}
    server_map = {t.tag: t for t in server_tags}
    diffs: list[dict[str, Any]] = []
    for key in REQUIRED_DBLIST_KEYS:
        c_tag = client_by_tag.get(key, [None])[0]
        s_tag = server_map.get(key)
        c_val = c_tag.value.strip() if c_tag else None
        s_val = s_tag.value.strip() if s_tag else None
        c_type = c_tag.type_attr if c_tag else None
        s_type = s_tag.type_attr if s_tag else None
        if c_val != s_val or c_type != s_type:
            diffs.append({
                "key": key, "client_value": c_val, "server_value": s_val,
                "client_type": c_type, "server_type": s_type,
                "value_redirected": c_val != s_val, "type_mismatch": c_type != s_type,
            })
    return {
        "status": "compared", "server_dblist": str(server_dblist_path),
        "server_entry_count": len(server_tags), "diff_count": len(diffs), "diffs": diffs,
    }


def audit_client_dblist(
    rel_path: str, raw: bytes, client_dir: Path, server_dblist_path: Path | None
) -> tuple[dict[str, Any], list[ContractFinding]]:
    tags, findings = parse_dblist_children_expat(rel_path, raw)
    _check_dblist_tag_values(rel_path, tags, findings)
    by_tag: dict[str, list[XmlTagCoord]] = {}
    for item in tags:
        by_tag.setdefault(item.tag, []).append(item)
    _check_dblist_duplicates(rel_path, tags, by_tag, findings)
    resolutions = _check_required_dblist_keys(rel_path, client_dir, by_tag, findings)
    meta = {
        "entry_count": len(tags),
        "required_key_resolutions": resolutions,
        "server_diff": _compare_server_dblist(by_tag, server_dblist_path),
    }
    return meta, findings


def audit_override_references(
    action_entries: list[NormalizedActionEntry], override_entries: list[NormalizedActionEntry]
) -> list[ContractFinding]:
    action_paths = {entry.canonical_path.lower() for entry in action_entries}
    findings: list[ContractFinding] = []
    for entry in override_entries:
        if entry.canonical_path.lower() not in action_paths:
            findings.append(ContractFinding(
                entry.file, "dangling_override", entry.canonical_path, entry.action_name,
                entry.line, entry.column, entry.item_index,
                f"override item #{entry.item_index} ({entry.action_name}) not declared in ActionCommandList_Turbo.xml",
            ))
    return findings


def evaluate_findings(
    findings: list[ContractFinding], *, strict: bool
) -> tuple[bool, list[ContractFinding], list[ContractFinding]]:
    if strict:
        blocking = [f.with_severity("blocking") for f in findings]
        return len(blocking) == 0, [], blocking
    baseline_known: list[ContractFinding] = []
    blocking: list[ContractFinding] = []
    for item in findings:
        if item.fingerprint() in BASELINE_LOCK_FINGERPRINTS:
            baseline_known.append(item.with_severity("baseline_known"))
        else:
            blocking.append(item.with_severity("blocking"))
    return len(blocking) == 0, baseline_known, blocking


def _load_required_client_file(client_dir: Path, rel_path: str, findings: list[ContractFinding]) -> bytes | None:
    path = client_dir / rel_path
    if not path.is_file():
        findings.append(ContractFinding(
            rel_path, "missing_required_file", rel_path, rel_path, 1, 0, 0, f"missing file: {rel_path}"
        ))
        return None
    return path.read_bytes()


def _audit_optional_server_lists(
    server_action_list: Path | None, server_skill_list: Path | None, findings: list[ContractFinding]
) -> tuple[int, int]:
    action_count = 0
    skill_count = 0
    if server_action_list is not None:
        sa_entries, sa_findings = audit_server_action_list(str(server_action_list), server_action_list.read_bytes())
        action_count = len(sa_entries)
        findings.extend(sa_findings)
    if server_skill_list is not None:
        ss_entries, ss_findings = audit_server_skill_list(str(server_skill_list), server_skill_list.read_bytes())
        skill_count = len(ss_entries)
        findings.extend(ss_findings)
    return action_count, skill_count


def _build_report_payload(
    client_dir: Path,
    strict: bool,
    counts: dict[str, int],
    missing_type_counts: dict[str, int],
    class_mappings: dict[str, str],
    dblist_meta: dict[str, Any],
    baseline_known: list[ContractFinding],
    blocking: list[ContractFinding],
) -> dict[str, Any]:
    return {
        "mode": "strict" if strict else "baseline-lock",
        "passed": len(blocking) == 0,
        "client_dir": str(client_dir),
        "summary": {
            **counts,
            "player_class_mappings_count": len(class_mappings),
            "baseline_known_count": len(baseline_known),
            "baseline_expected_count": len(BASELINE_LOCK_FINGERPRINTS),
            "blocking_count": len(blocking),
            "total_findings": len(baseline_known) + len(blocking),
        },
        "metadata": {
            "missing_type_resource_counts": missing_type_counts,
            "player_class_mappings": class_mappings,
            "dblist_crossref": dblist_meta,
        },
        "baseline_known_findings": [asdict(f) for f in baseline_known],
        "blocking_findings": [asdict(f) for f in blocking],
    }


def run_audit(
    client_dir: Path,
    *,
    strict: bool = False,
    server_action_list: Path | None = None,
    server_skill_list: Path | None = None,
    server_dblist: Path | None = None,
) -> dict[str, Any]:
    raw_findings: list[ContractFinding] = []
    action_entries: list[NormalizedActionEntry] = []
    override_entries: list[NormalizedActionEntry] = []
    missing_type_counts: dict[str, int] = {}

    action_bytes = _load_required_client_file(client_dir, ACTION_CMD_REL, raw_findings)
    if action_bytes is not None:
        action_entries, ac_findings, missing_type_counts[ACTION_CMD_REL] = audit_client_action_list(ACTION_CMD_REL, action_bytes)
        raw_findings.extend(ac_findings)

    override_bytes = _load_required_client_file(client_dir, OVERRIDE_CMD_REL, raw_findings)
    if override_bytes is not None:
        override_entries, ov_findings, missing_type_counts[OVERRIDE_CMD_REL] = audit_client_action_list(OVERRIDE_CMD_REL, override_bytes)
        raw_findings.extend(ov_findings)

    if action_entries and override_entries:
        raw_findings.extend(audit_override_references(action_entries, override_entries))

    eff_srv_db = server_dblist
    if eff_srv_db is None and DEFAULT_SERVER_DBLIST.is_file():
        eff_srv_db = DEFAULT_SERVER_DBLIST
    dblist_meta: dict[str, Any] = {"entry_count": 0, "required_key_resolutions": [], "server_diff": {"status": "skipped"}}
    dblist_bytes = _load_required_client_file(client_dir, DBLIST_REL, raw_findings)
    if dblist_bytes is not None:
        dblist_meta, db_findings = audit_client_dblist(DBLIST_REL, dblist_bytes, client_dir, eff_srv_db)
        raw_findings.extend(db_findings)

    srv_actions, srv_skills = _audit_optional_server_lists(server_action_list, server_skill_list, raw_findings)
    _, baseline_known, blocking = evaluate_findings(raw_findings, strict=strict)
    class_mappings = {e.canonical_path: e.class_tag for e in (*action_entries, *override_entries) if e.class_tag}
    counts = {
        "action_command_count": len(action_entries),
        "override_command_count": len(override_entries),
        "dblist_entry_count": dblist_meta["entry_count"],
        "server_action_count": srv_actions,
        "server_skill_count": srv_skills,
    }
    return _build_report_payload(client_dir, strict, counts, missing_type_counts, class_mappings, dblist_meta, baseline_known, blocking)


def format_text_report(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        f"[L194 CrossRef] mode={report['mode']} client_dir={report['client_dir']}",
        (
            f"[L194 CrossRef] actions={s['action_command_count']} overrides={s['override_command_count']} "
            f"dblist={s['dblist_entry_count']} player_class_mappings={s['player_class_mappings_count']} "
            f"baseline_known={s['baseline_known_count']}/{s['baseline_expected_count']} "
            f"blocking={s['blocking_count']} status={'PASS' if report['passed'] else 'FAIL'}"
        ),
    ]
    for idx, item in enumerate(report["blocking_findings"], start=1):
        lines.append(
            f"  {idx}. [{item['severity']}:{item['category']}] {item['file']}:{item['line']}:{item['column']} "
            f"(item #{item['item_index']}, action={item['action_name']}) -> {item['detail']}"
        )
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="L194 dual-mode cross-repo skill/action contract normalizer and read-only baseline lock auditor."
    )
    parser.add_argument("--client-dir", type=Path, default=DEFAULT_CLIENT_DIR)
    parser.add_argument("--server-action-list", type=Path, default=None)
    parser.add_argument("--server-skill-list", type=Path, default=None)
    parser.add_argument("--server-dblist", type=Path, default=None)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--baseline-lock", action="store_true", help="Default mode: lock 7 historical hygiene items.")
    mode.add_argument("--strict", action="store_true", help="Strict mode: block all anomalies including baseline.")
    parser.add_argument("--json", action="store_true", help="Emit JSON report to stdout.")
    parser.add_argument("--output", type=Path, default=None, help="Optional path to write JSON report.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = run_audit(
        args.client_dir.resolve(),
        strict=args.strict,
        server_action_list=args.server_action_list.resolve() if args.server_action_list else None,
        server_skill_list=args.server_skill_list.resolve() if args.server_skill_list else None,
        server_dblist=args.server_dblist.resolve() if args.server_dblist else None,
    )
    if args.output is not None:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else format_text_report(report))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
