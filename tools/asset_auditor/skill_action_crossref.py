# 【模块职责】对动作清单、打击感配置、动作覆盖图谱与服务端技能契约执行确定性跨表审计。
# 【上游入口与下游输出】读取客户端 config/ 与 ActionCommandList_Turbo/OverrideCommandList_Turbo 及可选服务端目录；输出 JSON 报告与退出码。
# 【线程模型与不变量】纯只读解析与内存校验，无共享可变状态，不改写任何源配置或资源文件。
# 【安全修改指南】新增校验规则须同步补充 test_l194_skill_action_crossref.py 故障注入与真实基线回归。
"""Deterministic skill/action cross-reference, graph, and timing envelope auditor."""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import sys
from xml.parsers import expat

SERVER_MIN_MULTI_HIT_PULSE_MS = Decimal("50")
SERVER_GLOBAL_COOLDOWN_MS = Decimal("150")
SERVER_MAX_GLOBAL_LOCK_MS = Decimal("500")
MAX_HITSTOP_SECONDS = Decimal("0.080")
MAX_HITSTOP_MS = Decimal("80")
MAX_FX_MS = Decimal("500")
MAX_RETRIGGER_COOLDOWN_S = Decimal("0.10")
MAX_TAIL_GUARD_S = Decimal("0.50")
MAX_ATTACK_NUM = 256


@dataclass(frozen=True)
class XmlActionItem:
    file: str
    line: int
    item_index: int
    raw_value: str
    norm_path: str
    basename: str
    class_tag: str | None
    item_type: str | None


@dataclass(frozen=True)
class ActionNode:
    action_id: str
    src_file: str
    file: str
    line: int
    parent: str
    override: str
    next_action: str
    play_time: str | None
    speed_dependency: str | None


def _add(
    findings: list[dict], code: str, file_str: str, line: int,
    action_name: str, message: str, category: str = "crossref", item_index: int | None = None,
) -> None:
    item = {
        "code": code, "severity": "blocking", "file": file_str, "line": line,
        "action_name": action_name, "message": message, "category": category,
    }
    if item_index is not None:
        item["item_index"] = item_index
    findings.append(item)


def _parse_decimal(value) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        num = Decimal(text)
    except InvalidOperation:
        return None
    return num if num.is_finite() else None


def _find_json_line(text: str, key: str, start_line: int = 1, occurrence: int = 0) -> int:
    pattern = re.compile(rf'"{re.escape(key)}"\s*:')
    lines = text.splitlines()
    seen = 0
    for idx in range(max(0, start_line - 1), len(lines)):
        if pattern.search(lines[idx]):
            if seen == occurrence:
                return idx + 1
            seen += 1
    return max(1, start_line)


def parse_xml_action_list(path: Path) -> tuple[str, list[XmlActionItem]]:
    items: list[XmlActionItem] = []
    root_tag: list[str] = []
    parser = expat.ParserCreate()
    fstr = str(path)

    def on_start(name: str, attrs: dict[str, str]) -> None:
        if not root_tag:
            root_tag.append(name)
        if name != "item":
            return
        raw = attrs.get("value", "")
        parts = raw.split("|", 1)
        norm = parts[0].strip()
        cls = parts[1].strip() if len(parts) > 1 else None
        base = Path(norm).name if norm else ""
        items.append(
            XmlActionItem(fstr, parser.CurrentLineNumber, len(items), raw, norm, base, cls, attrs.get("type"))
        )

    parser.StartElementHandler = on_start
    parser.Parse(path.read_bytes(), True)
    return (root_tag[0] if root_tag else ""), items


def _check_decimal(
    findings: list[dict], value, low: Decimal | None, high: Decimal | None, strict_low: bool,
    fstr: str, line: int, act: str, label: str, category: str = "timing_bounds",
) -> Decimal | None:
    num = _parse_decimal(value)
    if num is None:
        _add(findings, "invalid_timing_value", fstr, line, act,
             f"{label} is not a finite decimal: {value!r}", category)
        return None
    below = low is not None and (num <= low if strict_low else num < low)
    above = high is not None and num > high
    if below or above:
        _add(findings, "timing_out_of_bounds", fstr, line, act,
             f"{label}={num} outside safe envelope [{low}, {high}]", category)
    return num


def _audit_combat_feel_rules(
    rules_path: Path, action_paths: set[str], action_basenames: set[str], findings: list[dict],
) -> None:
    text = rules_path.read_text("utf-8")
    rules = json.loads(text)
    fstr = str(rules_path)
    c_start = _find_json_line(text, "cancel")
    for idx, entry in enumerate(rules.get("cancel", [])):
        ref = str(entry.get("file", "")).strip()
        act = str(entry.get("action", "") or ref)
        if ref not in action_paths and Path(ref).name not in action_basenames:
            _add(findings, "dangling_action_ref", fstr, _find_json_line(text, "file", c_start, idx), act,
                 f"cancel[{idx}].file={ref!r} not found in ActionCommandList_Turbo.xml")
        l_old = _find_json_line(text, "oldSeconds", c_start, idx)
        l_new = _find_json_line(text, "newSeconds", c_start, idx)
        old_s = _check_decimal(findings, entry.get("oldSeconds"), Decimal("0"), None, True,
                               fstr, l_old, act, f"cancel[{idx}].oldSeconds")
        new_s = _check_decimal(findings, entry.get("newSeconds"), Decimal("0"), None, True,
                               fstr, l_new, act, f"cancel[{idx}].newSeconds")
        if old_s is not None and new_s is not None and new_s > old_s:
            _add(findings, "timing_out_of_bounds", fstr, l_new, act,
                 f"cancel[{idx}].newSeconds ({new_s}) exceeds oldSeconds ({old_s})", "timing_bounds")
    _audit_freeze_section(rules.get("freeze", {}), text, fstr, findings)


def _audit_freeze_section(freeze: dict, text: str, fstr: str, findings: list[dict]) -> None:
    f_start = _find_json_line(text, "freeze")
    _check_decimal(findings, freeze.get("maxRetriggerCooldownSeconds"), Decimal("0"), MAX_RETRIGGER_COOLDOWN_S,
                   False, fstr, _find_json_line(text, "maxRetriggerCooldownSeconds", f_start),
                   "freeze.maxRetriggerCooldownSeconds", "freeze.maxRetriggerCooldownSeconds")
    _check_decimal(findings, freeze.get("minimumPlaySpeed"), Decimal("0"), Decimal("1"), True,
                   fstr, _find_json_line(text, "minimumPlaySpeed", f_start),
                   "freeze.minimumPlaySpeed", "freeze.minimumPlaySpeed")
    caps_line = _find_json_line(text, "durationCaps", f_start)
    for idx, pair in enumerate(freeze.get("durationCaps", [])):
        if not isinstance(pair, list) or len(pair) != 2:
            _add(findings, "invalid_timing_value", fstr, caps_line, f"freeze.durationCaps[{idx}]",
                 "durationCaps entry must be [threshold, cap]", "timing_bounds")
            continue
        thresh = _check_decimal(findings, pair[0], Decimal("0"), None, True, fstr, caps_line,
                                f"freeze.durationCaps[{idx}].threshold", f"freeze.durationCaps[{idx}].threshold")
        cap = _check_decimal(findings, pair[1], Decimal("0"), MAX_HITSTOP_SECONDS, False, fstr, caps_line,
                             f"freeze.durationCaps[{idx}].cap", f"freeze.durationCaps[{idx}].cap")
        if thresh is not None and cap is not None and cap > thresh:
            _add(findings, "timing_out_of_bounds", fstr, caps_line, f"freeze.durationCaps[{idx}]",
                 f"cap ({cap}) exceeds threshold ({thresh})", "timing_bounds")


def audit_combat_feel_configs(
    config_dir: Path, paths: set[str], bases: set[str], findings: list[dict],
) -> None:
    for name, fn in (
        ("combat-feel-rules.json", lambda p: _audit_combat_feel_rules(p, paths, bases, findings)),
        ("p6-combat-feel-rules.json", lambda p: _audit_p6_rules(p, findings)),
        ("p9-combat-impact-matrix.json", lambda p: _audit_p9_matrix(p, findings)),
    ):
        target = config_dir / name
        if target.is_file():
            fn(target)


def _audit_p6_rules(p6_path: Path, findings: list[dict]) -> None:
    text = p6_path.read_text("utf-8")
    p6 = json.loads(text)
    fstr = str(p6_path)
    specs = (
        ("tailGuardSeconds", Decimal("0"), MAX_TAIL_GUARD_S, False),
        ("earliestFraction", Decimal("0"), Decimal("1"), True),
        ("heavyPerHitPercent", Decimal("0"), None, True),
    )
    for key, lo, hi, strict in specs:
        _check_decimal(findings, p6.get(key), lo, hi, strict, fstr,
                       _find_json_line(text, key), f"p6.{key}", key)
    t_start = _find_json_line(text, "cancelAdvanceByTierSeconds")
    for tier, val in p6.get("cancelAdvanceByTierSeconds", {}).items():
        _check_decimal(findings, val, Decimal("0"), MAX_HITSTOP_SECONDS, False, fstr,
                       _find_json_line(text, tier, t_start), f"p6.cancelAdvanceByTierSeconds.{tier}",
                       f"cancelAdvanceByTierSeconds.{tier}")


def _audit_p9_matrix(p9_path: Path, findings: list[dict]) -> None:
    text = p9_path.read_text("utf-8")
    p9 = json.loads(text)
    fstr = str(p9_path)
    _check_decimal(findings, p9.get("minimumGapMs"), Decimal("0"), SERVER_MAX_GLOBAL_LOCK_MS, False,
                   fstr, _find_json_line(text, "minimumGapMs"), "p9.minimumGapMs", "minimumGapMs")
    l_start = _find_json_line(text, "layers")
    bounds = (("hitStopMs", MAX_HITSTOP_MS), ("shakeMs", MAX_FX_MS), ("flashMs", MAX_FX_MS))
    for tier, row in p9.get("layers", {}).items():
        t_line = _find_json_line(text, tier, l_start)
        for field, upper in bounds:
            _check_decimal(findings, row.get(field), Decimal("0"), upper, False, fstr,
                           _find_json_line(text, field, t_line), f"p9.layers.{tier}.{field}",
                           f"layers.{tier}.{field}")


def audit_action_and_override_lists(
    action_items: list[XmlActionItem], override_items: list[XmlActionItem], findings: list[dict],
) -> tuple[set[str], set[str]]:
    seen_actions: dict[str, XmlActionItem] = {}
    basenames: set[str] = set()
    for item in action_items:
        basenames.add(item.basename)
        if item.norm_path in seen_actions:
            _add(findings, "duplicate_action_id", item.file, item.line, item.norm_path,
                 f"Duplicate action path {item.norm_path!r} in ActionCommandList",
                 "action_graph", item.item_index)
        seen_actions[item.norm_path] = item
    seen_overrides: set[str] = set()
    for item in override_items:
        if item.norm_path in seen_overrides:
            _add(findings, "duplicate_action_id", item.file, item.line, item.norm_path,
                 f"Duplicate override path {item.norm_path!r} in OverrideCommandList",
                 "action_graph", item.item_index)
        seen_overrides.add(item.norm_path)
        if item.norm_path not in seen_actions:
            _add(findings, "dangling_action_ref", item.file, item.line, item.norm_path,
                 f"Override target {item.norm_path!r} not found in ActionCommandList",
                 "action_graph", item.item_index)
    return set(seen_actions.keys()), basenames


def _node_from_mapping(row: dict, fstr: str, line: int) -> ActionNode:
    aid = str(row.get("id") or row.get("Id") or row.get("action") or row.get("name") or "").strip()
    pt_raw = row.get("play_time") if "play_time" in row else row.get("PlayTime")
    sd_raw = row.get("speed_dependency") if "speed_dependency" in row else row.get("SpeedDependency")
    ovr = row.get("override") or row.get("OverrideActionId") or row.get("override_target") or ""
    par = row.get("parent") or row.get("ParentActionId") or row.get("parent_action") or ""
    nxt = row.get("next") or row.get("NextActionId") or row.get("next_action") or ""
    pt = None if pt_raw in (None, "") else str(pt_raw)
    sd = None if sd_raw in (None, "") else str(sd_raw)
    return ActionNode(
        aid, str(row.get("src_file") or row.get("file") or "").strip(), fstr, line,
        str(par).strip(), str(ovr).strip(), str(nxt).strip(), pt, sd,
    )


def load_action_graph(path: Path) -> list[ActionNode]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        text = path.read_text("utf-8")
        raw = json.loads(text)
        entries = raw.get("actions", raw) if isinstance(raw, dict) else raw
        return [
            _node_from_mapping(row, str(path), _find_json_line(text, "id" if "id" in row else "action", 1, i))
            for i, row in enumerate(entries)
        ]
    if suffix == ".csv":
        with path.open("r", encoding="utf-8", newline="") as handle:
            return [_node_from_mapping(r, str(path), i) for i, r in enumerate(csv.DictReader(handle), start=2)]
    nodes: list[ActionNode] = []
    parser = expat.ParserCreate()

    def on_start(name: str, attrs: dict[str, str]) -> None:
        if name not in {"action", "ActionInfo", "item"}:
            return
        node = _node_from_mapping(attrs, str(path), parser.CurrentLineNumber)
        if node.action_id:
            nodes.append(node)

    parser.StartElementHandler = on_start
    parser.Parse(path.read_bytes(), True)
    return nodes


def audit_action_graph(nodes: list[ActionNode], findings: list[dict]) -> None:
    by_id: dict[str, ActionNode] = {}
    for node in nodes:
        key = f"{node.src_file}:{node.action_id}" if node.src_file else node.action_id
        if key in by_id:
            _add(findings, "duplicate_action_id", node.file, node.line, node.action_id,
                 f"Duplicate Action ID {node.action_id!r}", "action_graph")
        by_id[key] = node
        if node.play_time is not None:
            _check_decimal(findings, node.play_time, Decimal("0"), None, True,
                           node.file, node.line, node.action_id, "PlayTime", "parameter_drift")
        if node.speed_dependency is not None and node.speed_dependency != "NONE":
            _add(findings, "parameter_drift", node.file, node.line, node.action_id,
                 f"SpeedDependency={node.speed_dependency!r} violates StageActionCatalog NONE contract",
                 "parameter_drift")
    _audit_graph_edges(nodes, findings)


def _audit_graph_edges(nodes: list[ActionNode], findings: list[dict]) -> None:
    defined_ids = {n.action_id for n in nodes}
    edges: dict[str, list[tuple[str, str, ActionNode]]] = {n.action_id: [] for n in nodes}
    for node in nodes:
        if node.parent and node.parent not in defined_ids:
            _add(findings, "missing_parent_action", node.file, node.line, node.action_id,
                 f"Parent action {node.parent!r} does not exist", "action_graph")
        if node.override and node.override not in defined_ids:
            _add(findings, "dangling_action_ref", node.file, node.line, node.action_id,
                 f"Override target {node.override!r} does not exist", "action_graph")
        elif node.override:
            edges[node.action_id].append((node.override, "override", node))
        if node.next_action and node.next_action in defined_ids:
            edges[node.action_id].append((node.next_action, "next", node))
    _detect_graph_cycles(nodes, edges, findings)


def _detect_graph_cycles(
    nodes: list[ActionNode], edges: dict[str, list[tuple[str, str, ActionNode]]], findings: list[dict],
) -> None:
    color: dict[str, int] = {n.action_id: 0 for n in nodes}
    reported: set[tuple[str, str]] = set()

    def dfs(curr: str, stack: list[str]) -> None:
        color[curr] = 1
        for nxt, kind, src in edges.get(curr, []):
            if color.get(nxt, 0) == 1 and (curr, nxt) not in reported:
                reported.add((curr, nxt))
                cycle = " -> ".join(stack[stack.index(nxt) :] + [nxt])
                _add(findings, "override_cycle", src.file, src.line, src.action_id,
                     f"Cycle detected via {kind}: {cycle}", "action_graph")
            elif color.get(nxt, 0) == 0:
                dfs(nxt, stack + [nxt])
        color[curr] = 2

    for node in nodes:
        if color[node.action_id] == 0:
            dfs(node.action_id, [node.action_id])


def audit_server_manifest(
    manifest_path: Path, client_actions: dict[str, XmlActionItem], findings: list[dict],
) -> None:
    root_tag, server_items = parse_xml_action_list(manifest_path)
    if root_tag != "ActionList":
        _add(findings, "server_manifest_contract", str(manifest_path), 1, root_tag or "root",
             f"Server ActionList root must be 'ActionList', got {root_tag!r}", "server_contract")
    server_paths: set[str] = set()
    for item in server_items:
        raw = item.raw_value
        bad = (
            item.item_type != "resource" or not raw.startswith("/Database/Action/")
            or not raw.endswith(".xml") or ".." in raw or "|" in raw
        )
        if bad:
            _add(findings, "server_manifest_contract", item.file, item.line, raw or item.norm_path,
                 f"StageActionCatalog contract violation: type={item.item_type!r}, value={raw!r}",
                 "server_contract", item.item_index)
        if item.norm_path:
            server_paths.add(item.norm_path)
    for cpath in sorted(set(client_actions.keys()) - server_paths):
        ci = client_actions[cpath]
        _add(findings, "orphan_client_action", ci.file, ci.line, cpath,
             f"Client action {cpath!r} missing from server ActionList.xml", "crossref", ci.item_index)
    for item in server_items:
        if item.norm_path and item.norm_path not in client_actions:
            _add(findings, "orphan_server_action", item.file, item.line, item.norm_path,
                 f"Server action {item.norm_path!r} missing from client ActionCommandList",
                 "crossref", item.item_index)


def _permits_class(owner: str, usable: set[str], class_id: str) -> bool:
    if not owner and not usable:
        return True
    return bool(class_id) and (class_id == owner or class_id in usable)


def audit_skill_contracts(
    server_skills_path: Path | None, client_skills_path: Path | None, findings: list[dict],
) -> None:
    if server_skills_path is None or not server_skills_path.is_file():
        return
    stext = server_skills_path.read_text("utf-8")
    server_map: dict[str, tuple[dict, int]] = {}
    for idx, skill in enumerate(json.loads(stext).get("skills", [])):
        sid = str(skill.get("id", "")).strip()
        line = _find_json_line(stext, "id", 1, idx)
        server_map[sid] = (skill, line)
        _validate_server_skill_bounds(skill, sid, str(server_skills_path), line, findings)
    if client_skills_path is None or not client_skills_path.is_file():
        return
    ctext = client_skills_path.read_text("utf-8")
    slot_owners: dict[tuple[str, str], str] = {}
    for idx, cskill in enumerate(json.loads(ctext).get("skills", [])):
        _reconcile_client_skill(cskill, idx, ctext, str(client_skills_path), server_map, slot_owners, findings)


def _validate_server_skill_bounds(
    skill: dict, sid: str, fstr: str, line: int, findings: list[dict],
) -> None:
    atk = _parse_decimal(skill.get("attack_num", 1))
    if atk is None or atk < 1 or atk > MAX_ATTACK_NUM or atk != int(atk):
        _add(findings, "parameter_drift", fstr, line, sid,
             f"AttackNum={skill.get('attack_num')!r} outside [1, {MAX_ATTACK_NUM}]", "parameter_drift")
    _check_decimal(findings, skill.get("cooldown", 0), Decimal("0"), None, False,
                   fstr, line, sid, "Cooldown", "parameter_drift")
    _check_decimal(findings, skill.get("consume_mp", 0), Decimal("0"), None, False,
                   fstr, line, sid, "ConsumeMp", "parameter_drift")
    if "pulse_ms" in skill:
        _check_decimal(findings, skill.get("pulse_ms"), SERVER_MIN_MULTI_HIT_PULSE_MS,
                       SERVER_MAX_GLOBAL_LOCK_MS, False, fstr, line, sid, "pulse_ms", "parameter_drift")


def _reconcile_client_skill(
    cskill: dict, idx: int, ctext: str, fstr: str,
    server_map: dict[str, tuple[dict, int]], slot_owners: dict[tuple[str, str], str], findings: list[dict],
) -> None:
    sid = str(cskill.get("id", "")).strip()
    line = _find_json_line(ctext, "id", 1, idx)
    c_class = str(cskill.get("class_id", "")).strip()
    slot = str(cskill.get("slot", "")).strip()
    if slot and (c_class, slot) in slot_owners:
        _add(findings, "parameter_drift", fstr, line, sid,
             f"Skill slot conflict on ({c_class}, {slot}) with {slot_owners[(c_class, slot)]}", "parameter_drift")
    if slot:
        slot_owners[(c_class, slot)] = sid
    if sid not in server_map:
        _add(findings, "orphan_client_action", fstr, line, sid,
             f"Client skill {sid!r} missing from server skill catalog", "parameter_drift")
        return
    sskill, _ = server_map[sid]
    owner = str(sskill.get("owner_class", "")).strip()
    usable = {str(x).strip() for x in sskill.get("usable_classes", []) if str(x).strip()}
    if not _permits_class(owner, usable, c_class):
        _add(findings, "parameter_drift", fstr, line, sid,
             f"Class {c_class!r} not permitted by server owner={owner!r}, usable={sorted(usable)}",
             "parameter_drift")
    c_cd = _parse_decimal(cskill.get("cooldown", sskill.get("cooldown", 0)))
    s_cd = _parse_decimal(sskill.get("cooldown", 0))
    if c_cd is not None and s_cd is not None and c_cd != s_cd:
        _add(findings, "parameter_drift", fstr, line, sid,
             f"Cooldown drift: client={c_cd}s vs server={s_cd}s", "parameter_drift")
    if "hit_stop_ms" in cskill:
        _check_decimal(findings, cskill.get("hit_stop_ms"), Decimal("0"), MAX_HITSTOP_MS, False,
                       fstr, line, sid, "hit_stop_ms", "parameter_drift")
    if "global_cooldown_ms" in cskill:
        _check_decimal(findings, cskill.get("global_cooldown_ms"), SERVER_GLOBAL_COOLDOWN_MS,
                       SERVER_MAX_GLOBAL_LOCK_MS, False, fstr, line, sid, "global_cooldown_ms", "parameter_drift")


def run_audit(
    repo_root: Path, config_dir: Path | None = None, action_list: Path | None = None,
    override_list: Path | None = None, action_graph: Path | None = None,
    server_manifest: Path | None = None, server_skills: Path | None = None,
    client_skills: Path | None = None,
) -> dict:
    findings: list[dict] = []
    cfg_dir = config_dir or (repo_root / "config")
    db_dir = repo_root / "kritika_test" / "fast_overlay_turbo" / "Database"
    act_path = action_list or (db_dir / "ActionCommandList_Turbo.xml")
    ovr_path = override_list or (db_dir / "OverrideCommandList_Turbo.xml")

    _, action_items = parse_xml_action_list(act_path)
    _, override_items = parse_xml_action_list(ovr_path) if ovr_path.is_file() else ("", [])
    action_paths, basenames = audit_action_and_override_lists(action_items, override_items, findings)
    audit_combat_feel_configs(cfg_dir, action_paths, basenames, findings)
    if action_graph is not None and action_graph.is_file():
        audit_action_graph(load_action_graph(action_graph), findings)

    has_server = bool(
        (server_manifest and server_manifest.is_file()) or (server_skills and server_skills.is_file())
    )
    if server_manifest is not None and server_manifest.is_file():
        audit_server_manifest(server_manifest, {i.norm_path: i for i in action_items if i.norm_path}, findings)
    audit_skill_contracts(server_skills, client_skills, findings)

    drift = [d for d in findings if d["category"] == "parameter_drift"]
    blocking = sum(1 for d in findings if d["severity"] == "blocking")
    mode = "dual_side_verified" if has_server else "client_only_server_skipped"
    return {
        "status": "pass" if blocking == 0 else "fail", "server_reconciliation_mode": mode,
        "blocking_count": blocking, "findings": findings, "parameter_drift": drift,
        "summary": {
            "actions_indexed": len(action_items), "overrides_indexed": len(override_items),
            "total_findings": len(findings), "parameter_drift_count": len(drift),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Skill/Action cross-reference & timing envelope auditor")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    for flag in ("--config-dir", "--action-list", "--override-list", "--action-graph",
                 "--server-manifest", "--server-skills", "--client-skills", "--json-out"):
        parser.add_argument(flag, type=Path, default=None)
    args = parser.parse_args(argv)
    report = run_audit(
        args.repo_root, args.config_dir, args.action_list, args.override_list,
        args.action_graph, args.server_manifest, args.server_skills, args.client_skills,
    )
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out is not None:
        args.json_out.write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)
    return 0 if report["blocking_count"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
