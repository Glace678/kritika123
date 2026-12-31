#!/usr/bin/env python3
# 【模块职责】执行客户端动作覆盖表、打击感配置与服务端动作/技能目录的零冲突跨仓双向审计。
# 【上游入口与下游输出】只读消费客户端 Database/config 与服务端源码/离线目录/SQLite，输出三张差分清表与退出码。
# 【线程模型与不变量】纯 Python 标准库无状态只读校验，不改写任何输入文件，仅使用 expat 精确定位节点。
# 【安全修改指南】修改规则后须运行 test_l194_skill_action_crossref.py 及真实仓库零误报自检。
"""Cross-repo skill & action reference auditor with CI blocking gate."""

from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import sqlite3
import sys
import xml.parsers.expat as expat

EXIT_OK = 0
EXIT_BLOCKING = 2
XML_DECL_RE = re.compile(r"^\s*<\?xml\b[^?]*\?>\s*", re.IGNORECASE | re.DOTALL)
P9_TIERS = ("light", "heavy", "break", "ex")
MAX_PLAY_TIME = Decimal("60.0")
MAX_SKILL_HITS = 256
LONG_MAX_SECONDS = Decimal("9223372036.854775807")


@dataclass(frozen=True)
class XmlNode:
    tag: str
    attrib: dict[str, str]
    line: int
    column: int
    item_index: int | None
    text: str = ""
    children: tuple["XmlNode", ...] = ()


@dataclass(frozen=True)
class Diagnostic:
    code: str
    severity: str
    category: str
    family: str
    file: str
    line: int
    column: int
    item_index: int | None
    action_name: str
    message: str


@dataclass(frozen=True)
class ActionRecord:
    action_id: str
    owner: str
    family: str
    file: str
    line: int
    column: int
    item_index: int | None
    parent_id: str = ""
    override_id: str = ""
    next_id: str = ""
    play_time: str = ""
    speed_dep: str = ""
    action_type: str = ""
    expected_hash: int | None = None


@dataclass
class ClientSnapshot:
    resources: dict[str, tuple[str, str, XmlNode]] = field(default_factory=dict)
    overrides: list[tuple[str, str, XmlNode]] = field(default_factory=list)
    actions: dict[str, ActionRecord] = field(default_factory=dict)
    basenames: set[str] = field(default_factory=set)
    diagnostics: list[Diagnostic] = field(default_factory=list)


@dataclass
class ServerSnapshot:
    source_label: str = "none"
    has_authoritative_actions: bool = False
    resources: dict[str, tuple[str, str, int, int | None]] = field(default_factory=dict)
    actions: dict[str, ActionRecord] = field(default_factory=dict)
    skills: dict[int, str] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)


def item_hash_32(key: str) -> int:
    """Compute signed 32-bit hash identical to org.jfzr.protocol.ItemHash.of(String)."""
    if not key:
        raise ValueError("Missing item definition id")
    number = 0
    for ch in key:
        code = ord(ch)
        if code == 0:
            break
        number = (number * 65599 + code) & 0xFFFFFFFF
    if number >= 0x80000000:
        return number - 0x100000000
    return number


def decode_xml_bytes(raw: bytes) -> str:
    if b"<!DOCTYPE" in raw.replace(b"\x00", b"").upper():
        raise ValueError("DTD declarations are forbidden in XML")
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def parse_xml_with_locations(raw: bytes) -> XmlNode:
    """Parse XML with expat hooks to capture exact line, column, and sibling item_index."""
    text = XML_DECL_RE.sub("", decode_xml_bytes(raw), count=1)
    parser = expat.ParserCreate()
    stack: list[list[object]] = []
    item_counters: list[int] = [0]
    root_holder: list[XmlNode] = []

    def start(name: str, attrs: dict[str, str]) -> None:
        idx = None
        if name == "item":
            idx = item_counters[-1]
            item_counters[-1] = idx + 1
        stack.append([name, dict(attrs), parser.CurrentLineNumber, parser.CurrentColumnNumber, idx, [], []])
        item_counters.append(0)

    def char_data(data: str) -> None:
        if stack:
            stack[-1][5].append(data)

    def end(_name: str) -> None:
        item_counters.pop()
        frame = stack.pop()
        node = XmlNode(
            tag=str(frame[0]), attrib=frame[1], line=int(frame[2]), column=int(frame[3]),
            item_index=frame[4], text="".join(frame[5]).strip(), children=tuple(frame[6]),
        )
        if stack:
            stack[-1][6].append(node)
        else:
            root_holder.append(node)

    parser.StartElementHandler = start
    parser.CharacterDataHandler = char_data
    parser.EndElementHandler = end
    parser.Parse(text.encode("utf-8"), True)
    if not root_holder:
        raise ValueError("Empty XML document")
    return root_holder[0]


def _children(node: XmlNode, tag: str) -> list[XmlNode]:
    return [child for child in node.children if child.tag == tag]


def _child_value(node: XmlNode, tag: str) -> str:
    found = _children(node, tag)
    if not found:
        return ""
    return (found[0].attrib.get("value") or found[0].text).strip()


def _infer_family(resource_path: str, class_tag: str) -> str:
    if class_tag:
        return class_tag.upper()
    parts = [p for p in resource_path.replace("\\", "/").split("/") if p]
    if "Player" in parts:
        return Path(resource_path).stem.upper()
    if "Servant" in parts:
        return "SERVANT"
    if "Vehicle" in parts:
        return "VEHICLE"
    if "MonsterTransformation" in parts:
        return "TRANSFORMATION"
    if "Projectile" in parts:
        return "PROJECTILE"
    return "COMMON"


def _parse_decimal(raw: object) -> Decimal | None:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        value = Decimal(str(raw).strip())
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _find_json_line(text: str, needle: str) -> int:
    for lineno, line in enumerate(text.splitlines(), start=1):
        if needle in line:
            return lineno
    return 1


def _diag(
    code: str, category: str, family: str, file_path: str,
    line: int, column: int, item_index: int | None, action_name: str, message: str,
    severity: str = "blocking",
) -> Diagnostic:
    return Diagnostic(code, severity, category, family, file_path, line, column, item_index, action_name, message)


def _split_resource_entry(raw_val: str) -> tuple[str, str]:
    if "|" in raw_val:
        path_part, class_part = raw_val.split("|", 1)
        return path_part.strip(), class_part.strip()
    return raw_val.strip(), ""


def _parse_action_list_xml(
    xml_path: Path, rel_file: str, diagnostics: list[Diagnostic], allow_pipe: bool
) -> tuple[dict[str, tuple[str, str, XmlNode]], list[tuple[str, str, XmlNode]]]:
    entries: dict[str, tuple[str, str, XmlNode]] = {}
    ordered: list[tuple[str, str, XmlNode]] = []
    try:
        root = parse_xml_with_locations(xml_path.read_bytes())
    except (expat.ExpatError, UnicodeDecodeError, ValueError, OSError) as exc:
        diagnostics.append(_diag("XML_PARSE_ERROR", "parameter_drift", "XML", rel_file, 1, 0, None, xml_path.name, str(exc)))
        return entries, ordered
    lists = _children(root, "ActionList")
    if not lists:
        diagnostics.append(_diag("MISSING_ACTION_LIST", "parameter_drift", "XML", rel_file, root.line, root.column, None, xml_path.name, "Missing <ActionList>"))
        return entries, ordered
    for item in _children(lists[0], "item"):
        res_path, cls_tag = _split_resource_entry(item.attrib.get("value", ""))
        family = _infer_family(res_path, cls_tag)
        if not res_path.startswith("/Database/Action/") or not res_path.endswith(".xml") or ".." in res_path or (not allow_pipe and cls_tag):
            diagnostics.append(_diag("INVALID_ACTION_PATH", "parameter_drift", family, rel_file, item.line, item.column, item.item_index, res_path or "<empty>", "Invalid action resource path"))
            continue
        ordered.append((res_path, family, item))
        if res_path in entries:
            diagnostics.append(_diag("DUPLICATE_ACTION_ID", "orphan_client_actions", family, rel_file, item.line, item.column, item.item_index, res_path, f"Duplicate action entry: {res_path}"))
            continue
        entries[res_path] = (res_path, family, item)
    return entries, ordered


def _audit_client_dblist(db_dir: Path, rel_prefix: str, diagnostics: list[Diagnostic]) -> None:
    dblist = db_dir / "DBList.xml"
    rel_file = f"{rel_prefix}/DBList.xml"
    if not dblist.is_file():
        return
    try:
        root = parse_xml_with_locations(dblist.read_bytes())
    except (expat.ExpatError, UnicodeDecodeError, ValueError, OSError) as exc:
        diagnostics.append(_diag("XML_PARSE_ERROR", "parameter_drift", "DBLIST", rel_file, 1, 0, None, "DBList.xml", str(exc)))
        return
    db_lists = _children(root, "DatabaseList")
    if not db_lists:
        return
    for tag in ("ActionCommandListFilePath", "OverrideCommandListFilePath"):
        nodes = _children(db_lists[0], tag)
        if not nodes:
            diagnostics.append(_diag("MISSING_DBLIST_ENTRY", "orphan_client_actions", "DBLIST", rel_file, root.line, root.column, None, tag, f"Missing <{tag}> in DBList.xml"))
            continue
        val = nodes[0].attrib.get("value", "").strip()
        target_name = Path(val).name
        if not val.startswith("/Database/") or ".." in val or not (db_dir / target_name).is_file():
            diagnostics.append(_diag("DANGLING_ACTION_REF", "orphan_client_actions", "DBLIST", rel_file, nodes[0].line, nodes[0].column, None, val or tag, f"DBList target missing: {val}"))


def _collect_client_action_xmls(db_dir: Path, rel_prefix: str, snapshot: ClientSnapshot) -> None:
    action_dir = db_dir / "Action"
    if not action_dir.is_dir():
        return
    for xml_file in sorted(action_dir.rglob("*.xml")):
        rel_file = f"{rel_prefix}/{xml_file.relative_to(db_dir).as_posix()}"
        owner = xml_file.stem
        family = _infer_family(f"/Database/{xml_file.relative_to(db_dir).as_posix()}", "")
        try:
            root = parse_xml_with_locations(xml_file.read_bytes())
        except (expat.ExpatError, UnicodeDecodeError, ValueError, OSError) as exc:
            snapshot.diagnostics.append(_diag("XML_PARSE_ERROR", "parameter_drift", family, rel_file, 1, 0, None, owner, str(exc)))
            continue
        _index_action_nodes(root, owner, family, rel_file, snapshot)


def _index_action_nodes(root: XmlNode, owner: str, family: str, rel_file: str, snapshot: ClientSnapshot) -> None:
    nodes = [n for n in _walk_nodes(root) if n.tag in ("ActionInfo", "Action")]
    for idx, node in enumerate(nodes):
        action_id = (node.attrib.get("Id") or node.attrib.get("id") or _child_value(node, "Id")).strip()
        if not action_id:
            continue
        key = f"{owner}:{action_id}"
        rec = ActionRecord(
            action_id=action_id, owner=owner, family=family, file=rel_file,
            line=node.line, column=node.column, item_index=node.item_index if node.item_index is not None else idx,
            parent_id=(node.attrib.get("ParentActionId") or _child_value(node, "ParentActionId") or _child_value(node, "Parent")),
            override_id=(node.attrib.get("OverrideActionId") or _child_value(node, "OverrideActionId") or _child_value(node, "Override")),
            next_id=(node.attrib.get("NextActionId") or _child_value(node, "NextActionId")),
            play_time=(node.attrib.get("PlayTime") or _child_value(node, "PlayTime")),
            speed_dep=(node.attrib.get("SpeedDependency") or _child_value(node, "SpeedDependency")),
            action_type=(node.attrib.get("ActionType") or _child_value(node, "ActionType")),
        )
        if key in snapshot.actions:
            snapshot.diagnostics.append(_diag("DUPLICATE_ACTION_ID", "orphan_client_actions", family, rel_file, rec.line, rec.column, rec.item_index, action_id, f"Duplicate Action ID '{action_id}' in {owner}"))
            continue
        snapshot.actions[key] = rec


def _walk_nodes(node: XmlNode) -> list[XmlNode]:
    out = [node]
    for child in node.children:
        out.extend(_walk_nodes(child))
    return out


def _validate_client_action_graph(snapshot: ClientSnapshot) -> None:
    by_owner: dict[str, dict[str, ActionRecord]] = {}
    for rec in snapshot.actions.values():
        by_owner.setdefault(rec.owner, {})[rec.action_id] = rec
    for owner, table in by_owner.items():
        _check_action_refs_and_timing(owner, table, snapshot.diagnostics)
        _check_override_cycles(owner, table, snapshot.diagnostics)


def _check_action_refs_and_timing(owner: str, table: dict[str, ActionRecord], diagnostics: list[Diagnostic]) -> None:
    for rec in table.values():
        if rec.parent_id and rec.parent_id not in table:
            diagnostics.append(_diag("MISSING_PARENT_ACTION", "orphan_client_actions", rec.family, rec.file, rec.line, rec.column, rec.item_index, rec.action_id, f"Missing parent action '{rec.parent_id}' in {owner}"))
        for ref_kind, target in (("override", rec.override_id), ("next", rec.next_id)):
            if target and target not in table:
                diagnostics.append(_diag("DANGLING_ACTION_REF", "orphan_client_actions", rec.family, rec.file, rec.line, rec.column, rec.item_index, rec.action_id, f"Dangling {ref_kind} action '{target}' in {owner}"))
        if rec.play_time:
            val = _parse_decimal(rec.play_time)
            if val is None or val <= 0 or val > MAX_PLAY_TIME:
                diagnostics.append(_diag("ILLEGAL_TIMING_PARAM", "parameter_drift", rec.family, rec.file, rec.line, rec.column, rec.item_index, rec.action_id, f"Illegal PlayTime '{rec.play_time}'"))


def _trace_override_cycle(start_id: str, table: dict[str, ActionRecord]) -> str | None:
    seen: list[str] = []
    curr = start_id
    while curr and curr in table:
        if curr in seen:
            body = seen[seen.index(curr):]
            min_idx = min(range(len(body)), key=lambda i: body[i])
            rotated = body[min_idx:] + body[:min_idx]
            return " -> ".join(rotated + [rotated[0]])
        seen.append(curr)
        curr = table[curr].override_id
    return None


def _check_override_cycles(owner: str, table: dict[str, ActionRecord], diagnostics: list[Diagnostic]) -> None:
    reported: set[str] = set()
    for start_id, start_rec in table.items():
        if not start_rec.override_id:
            continue
        cycle = _trace_override_cycle(start_id, table)
        if cycle and cycle not in reported:
            reported.add(cycle)
            diagnostics.append(_diag("CYCLIC_OVERRIDE_CHAIN", "orphan_client_actions", start_rec.family, start_rec.file, start_rec.line, start_rec.column, start_rec.item_index, start_id, f"Cyclic override chain in {owner}: {cycle}"))


def _audit_combat_feel_configs(client_root: Path, basenames: set[str], diagnostics: list[Diagnostic]) -> None:
    cfg_dir = client_root / "config"
    if not cfg_dir.is_dir():
        return
    _audit_combat_feel_rules(cfg_dir / "combat-feel-rules.json", "config/combat-feel-rules.json", basenames, diagnostics)
    _audit_p6_rules(cfg_dir / "p6-combat-feel-rules.json", "config/p6-combat-feel-rules.json", diagnostics)
    _audit_p9_matrix(cfg_dir / "p9-combat-impact-matrix.json", "config/p9-combat-impact-matrix.json", diagnostics)


def _load_json_with_text(path: Path, rel_file: str, diagnostics: list[Diagnostic]) -> tuple[dict | None, str]:
    if not path.is_file():
        return None, ""
    try:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
    except (OSError, json.JSONDecodeError) as exc:
        diagnostics.append(_diag("JSON_PARSE_ERROR", "parameter_drift", "COMBAT_FEEL", rel_file, 1, 0, None, path.name, str(exc)))
        return None, ""
    return (data if isinstance(data, dict) else None), text


def _audit_combat_feel_rules(path: Path, rel_file: str, basenames: set[str], diagnostics: list[Diagnostic]) -> None:
    data, text = _load_json_with_text(path, rel_file, diagnostics)
    if data is None:
        return
    freeze = data.get("freeze", {})
    _check_bound(freeze.get("maxRetriggerCooldownSeconds"), Decimal("0.02"), Decimal("0.10"), rel_file, text, "maxRetriggerCooldownSeconds", diagnostics)
    _check_bound(freeze.get("minimumPlaySpeed"), Decimal("0.03"), Decimal("0.15"), rel_file, text, "minimumPlaySpeed", diagnostics)
    prev_t, prev_c = Decimal(0), Decimal(0)
    for idx, pair in enumerate(freeze.get("durationCaps", [])):
        t_val = _parse_decimal(pair[0]) if isinstance(pair, list) and len(pair) == 2 else None
        c_val = _parse_decimal(pair[1]) if isinstance(pair, list) and len(pair) == 2 else None
        if t_val is None or c_val is None or not (Decimal("0.015") <= c_val <= Decimal("0.090")) or c_val > t_val or t_val <= prev_t or c_val <= prev_c:
            diagnostics.append(_diag("ILLEGAL_TIMING_PARAM", "parameter_drift", "COMBAT_FEEL", rel_file, _find_json_line(text, "durationCaps"), 0, idx, f"freeze.durationCaps[{idx}]", f"Illegal durationCaps pair: {pair}"))
            continue
        prev_t, prev_c = t_val, c_val
    for idx, item in enumerate(data.get("cancel", [])):
        if not isinstance(item, dict):
            continue
        target_file = str(item.get("file", "")).strip()
        act_name = str(item.get("action", "")).strip() or target_file
        line = _find_json_line(text, act_name)
        if basenames and target_file and target_file not in basenames:
            diagnostics.append(_diag("DANGLING_ACTION_REF", "orphan_client_actions", Path(target_file).stem.upper(), rel_file, line, 0, idx, act_name, f"Cancel target file '{target_file}' not in ActionCommandList_Turbo.xml"))
        old_s, new_s = _parse_decimal(item.get("oldSeconds")), _parse_decimal(item.get("newSeconds"))
        if old_s is None or new_s is None or not (0 < new_s < old_s) or (old_s - new_s) > Decimal("0.05") or (old_s - new_s) / old_s > Decimal("0.10"):
            diagnostics.append(_diag("ILLEGAL_TIMING_PARAM", "parameter_drift", Path(target_file).stem.upper() or "COMBAT_FEEL", rel_file, line, 0, idx, act_name, f"Illegal cancel timing: old={old_s}, new={new_s}"))


def _audit_p6_rules(path: Path, rel_file: str, diagnostics: list[Diagnostic]) -> None:
    data, text = _load_json_with_text(path, rel_file, diagnostics)
    if data is None:
        return
    _check_bound(data.get("tailGuardSeconds"), Decimal("0.06"), Decimal("0.50"), rel_file, text, "tailGuardSeconds", diagnostics)
    _check_bound(data.get("earliestFraction"), Decimal("0.55"), Decimal("0.90"), rel_file, text, "earliestFraction", diagnostics)
    for tier, raw in (data.get("cancelAdvanceByTierSeconds") or {}).items():
        _check_bound(raw, Decimal("0.010"), Decimal("0.045"), rel_file, text, tier, diagnostics)


def _audit_p9_matrix(path: Path, rel_file: str, diagnostics: list[Diagnostic]) -> None:
    data, text = _load_json_with_text(path, rel_file, diagnostics)
    if data is None:
        return
    _check_bound(data.get("minimumGapMs"), Decimal("50"), Decimal("500"), rel_file, text, "minimumGapMs", diagnostics)
    _check_bound(data.get("decay"), Decimal("0.5"), Decimal("10.0"), rel_file, text, "decay", diagnostics)
    _check_bound(data.get("lateralRatio"), Decimal("0.0001"), Decimal("1.0"), rel_file, text, "lateralRatio", diagnostics)
    layers = data.get("layers") or {}
    prev_stop = Decimal(0)
    for idx, tier in enumerate(P9_TIERS):
        row = layers.get(tier)
        if not isinstance(row, dict):
            continue
        stop = _parse_decimal(row.get("hitStopMs"))
        line = _find_json_line(text, f'"{tier}"')
        if stop is None or not (Decimal("10") <= stop <= Decimal("80")) or stop <= prev_stop:
            diagnostics.append(_diag("ILLEGAL_TIMING_PARAM", "parameter_drift", "COMBAT_FEEL", rel_file, line, 0, idx, f"layers.{tier}.hitStopMs", f"Illegal hitStopMs={row.get('hitStopMs')}"))
        else:
            prev_stop = stop
        _check_bound(row.get("shakeMs"), Decimal("1"), Decimal("500"), rel_file, text, f'"{tier}"', diagnostics, label=f"layers.{tier}.shakeMs")
        _check_bound(row.get("flashMs"), Decimal("1"), Decimal("500"), rel_file, text, f'"{tier}"', diagnostics, label=f"layers.{tier}.flashMs")


def _check_bound(
    raw: object, low: Decimal, high: Decimal, rel_file: str, text: str,
    needle: str, diagnostics: list[Diagnostic], label: str | None = None,
) -> None:
    val = _parse_decimal(raw)
    if val is None or not (low <= val <= high):
        diagnostics.append(_diag("ILLEGAL_TIMING_PARAM", "parameter_drift", "COMBAT_FEEL", rel_file, _find_json_line(text, needle), 0, None, label or needle, f"{label or needle}={raw} outside [{low}, {high}]"))


def _audit_client_database_dir(db_dir: Path, db_rel: str, snap: ClientSnapshot) -> None:
    _audit_client_dblist(db_dir, db_rel, snap.diagnostics)
    cmd_xml = db_dir / "ActionCommandList_Turbo.xml"
    ovr_xml = db_dir / "OverrideCommandList_Turbo.xml"
    if cmd_xml.is_file():
        snap.resources, _ = _parse_action_list_xml(cmd_xml, f"{db_rel}/ActionCommandList_Turbo.xml", snap.diagnostics, allow_pipe=True)
        snap.basenames = {Path(p).name for p in snap.resources}
    if ovr_xml.is_file():
        _, snap.overrides = _parse_action_list_xml(ovr_xml, f"{db_rel}/OverrideCommandList_Turbo.xml", snap.diagnostics, allow_pipe=True)
        for res_path, family, item in snap.overrides:
            if res_path not in snap.resources:
                snap.diagnostics.append(_diag("DANGLING_ACTION_REF", "orphan_client_actions", family, f"{db_rel}/OverrideCommandList_Turbo.xml", item.line, item.column, item.item_index, res_path, f"Override target missing from ActionCommandList_Turbo.xml: {res_path}"))
    _collect_client_action_xmls(db_dir, db_rel, snap)
    _validate_client_action_graph(snap)


def audit_client_assets(client_root: Path) -> ClientSnapshot:
    """Audit client Database XML manifests, optional action XMLs, and combat feel JSON configs."""
    snap = ClientSnapshot()
    db_rel = "kritika_test/fast_overlay_turbo/Database"
    db_dir = client_root / db_rel
    if db_dir.is_dir():
        _audit_client_database_dir(db_dir, db_rel, snap)
    _audit_combat_feel_configs(client_root, snap.basenames, snap.diagnostics)
    return snap


def _register_hash_check(
    hash_owners: dict[int, set[str]], key: str, expected_hash: int | None,
    family: str, file_path: str, line: int, item_index: int | None, action_name: str,
    diagnostics: list[Diagnostic],
) -> int:
    computed = item_hash_32(key)
    if expected_hash is not None and expected_hash != computed:
        diagnostics.append(_diag("ITEM_HASH_MISMATCH", "parameter_drift", family, file_path, line, 0, item_index, action_name, f"ItemHash mismatch for '{key}': expected={expected_hash}, computed={computed}"))
    seen = hash_owners.setdefault(computed, set())
    if seen and key not in seen:
        diagnostics.append(_diag("ITEM_HASH_COLLISION", "parameter_drift", family, file_path, line, 0, item_index, action_name, f"32-bit ItemHash collision ({computed}) between {sorted(seen)} and '{key}'"))
    seen.add(key)
    return computed


def _validate_skill_bounds(
    skill_id: str, family: str, file_path: str, line: int, item_index: int | None,
    fields: dict[str, object], diagnostics: list[Diagnostic],
) -> bool:
    hits = _parse_decimal(fields.get("AttackNum", 1))
    max_lv = _parse_decimal(fields.get("MaxLevel", 1))
    power = _parse_decimal(fields.get("AttackPowerRate", 100))
    growth = _parse_decimal(fields.get("AttackPowerRatePerLevel", 0))
    mp = _parse_decimal(fields.get("ConsumeMp", 0))
    cd = _parse_decimal(fields.get("Cooldown", 0))
    bad = (
        hits is None or max_lv is None or power is None or growth is None or mp is None or cd is None
        or max_lv < 1 or hits < 1 or hits > MAX_SKILL_HITS or power <= 0 or growth < 0 or mp < 0 or cd < 0
        or cd >= LONG_MAX_SECONDS
    )
    if bad:
        diagnostics.append(_diag("SERVER_SKILL_BOUNDS_DRIFT", "parameter_drift", family, file_path, line, 0, item_index, skill_id, f"Skill '{skill_id}' violates RegisteredSkillCatalog numeric bounds"))
        return False
    return True


def load_server_catalog(catalog_path: Path) -> ServerSnapshot:
    """Load offline authoritative server catalog from JSON or CSV."""
    snap = ServerSnapshot(source_label=str(catalog_path), has_authoritative_actions=True)
    rel_file = catalog_path.name
    rows = _read_catalog_rows(catalog_path, rel_file, snap.diagnostics)
    hash_owners: dict[int, set[str]] = {}
    seen_skills: dict[int, tuple[str, dict[str, object]]] = {}
    for idx, (line, entry) in enumerate(rows):
        kind = str(entry.get("kind", "action")).strip().lower()
        family = str(entry.get("family") or entry.get("owner") or "SERVER").strip().upper()
        raw_hash = entry.get("hash")
        exp_hash = int(raw_hash) if raw_hash not in (None, "") else None
        if kind == "skill":
            skill_id = str(entry.get("skill_id") or entry.get("id") or "").strip()
            if not skill_id:
                continue
            h_val = _register_hash_check(hash_owners, skill_id, exp_hash, family, rel_file, line, idx, skill_id, snap.diagnostics)
            if not _validate_skill_bounds(skill_id, family, rel_file, line, idx, entry, snap.diagnostics):
                continue
            if h_val in seen_skills and seen_skills[h_val] != (skill_id, entry):
                snap.diagnostics.append(_diag("AMBIGUOUS_SERVER_SKILL", "parameter_drift", family, rel_file, line, 0, idx, skill_id, f"Ambiguous duplicate skill definition: {skill_id}"))
                snap.skills.pop(h_val, None)
            else:
                seen_skills[h_val] = (skill_id, entry)
                snap.skills[h_val] = skill_id
            continue
        _ingest_catalog_action(entry, idx, line, family, rel_file, exp_hash, hash_owners, snap)
    return snap


def _ingest_catalog_action(
    entry: dict[str, object], idx: int, line: int, family: str, rel_file: str,
    exp_hash: int | None, hash_owners: dict[int, set[str]], snap: ServerSnapshot,
) -> None:
    res_path = str(entry.get("resource") or entry.get("path") or "").strip()
    if res_path:
        snap.resources[res_path] = (res_path, _infer_family(res_path, family if family != "SERVER" else ""), line, idx)
    action_id = str(entry.get("action_id") or entry.get("action") or entry.get("id") or "").strip()
    owner = str(entry.get("owner") or "").strip()
    if not action_id:
        return
    hash_key = f"{owner}{action_id}" if owner else action_id
    _register_hash_check(hash_owners, hash_key, exp_hash, family, rel_file, line, idx, action_id, snap.diagnostics)
    key = f"{owner}:{action_id}" if owner else action_id
    snap.actions[key] = ActionRecord(
        action_id=action_id, owner=owner, family=family, file=rel_file, line=line, column=0, item_index=idx,
        next_id=str(entry.get("next_action") or entry.get("NextActionId") or "").strip(),
        play_time=str(entry.get("play_time") or entry.get("PlayTime") or "").strip(),
        speed_dep=str(entry.get("speed_dependency") or entry.get("SpeedDependency") or "").strip(),
        action_type=str(entry.get("action_type") or entry.get("ActionType") or "").strip(),
        expected_hash=exp_hash,
    )


def _flatten_json_catalog(raw: object) -> list[dict[str, object]]:
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if not isinstance(raw, dict):
        return []
    items: list[dict[str, object]] = []
    for section, kind in (("actions", "action"), ("skills", "skill")):
        for entry in raw.get(section, []):
            if isinstance(entry, dict):
                items.append({"kind": kind, **entry})
    return items


def _read_catalog_rows(path: Path, rel_file: str, diagnostics: list[Diagnostic]) -> list[tuple[int, dict[str, object]]]:
    try:
        if path.suffix.lower() == ".csv":
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                return [(idx + 2, dict(row)) for idx, row in enumerate(csv.DictReader(handle))]
        text = path.read_text(encoding="utf-8-sig")
        raw = json.loads(text)
    except (OSError, json.JSONDecodeError, csv.Error) as exc:
        diagnostics.append(_diag("CATALOG_PARSE_ERROR", "parameter_drift", "SERVER", rel_file, 1, 0, None, rel_file, str(exc)))
        return []
    items = _flatten_json_catalog(raw)
    return [(_find_json_line(text, str(item.get("action_id") or item.get("skill_id") or item.get("resource") or item.get("id") or "")), item) for item in items]


def load_server_sqlite(db_path: Path) -> ServerSnapshot:
    """Inspect read-only SQLite static tables (ActionInfo / ActionList) per StageActionCatalog contract."""
    snap = ServerSnapshot(source_label=str(db_path), has_authoritative_actions=True)
    rel_file = db_path.name
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        snap.diagnostics.append(_diag("SQLITE_OPEN_ERROR", "parameter_drift", "SERVER", rel_file, 1, 0, None, rel_file, str(exc)))
        return snap
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "ActionInfo" in tables:
            _read_sqlite_action_info(conn, rel_file, snap)
        if "ActionList" in tables:
            _verify_sqlite_action_list(conn, rel_file, snap)
    finally:
        conn.close()
    return snap


def _read_sqlite_action_info(conn: sqlite3.Connection, rel_file: str, snap: ServerSnapshot) -> None:
    sql = "SELECT row_id, Id, src_file, ActionType, SpeedDependency, PlayTime, NextActionId FROM ActionInfo"
    for row_id, act_id, src_file, act_type, speed_dep, play_time, next_id in conn.execute(sql):
        owner = Path(str(src_file)).stem
        family = _infer_family(f"/Database/{src_file}", "")
        rec = ActionRecord(
            action_id=str(act_id), owner=owner, family=family, file=rel_file, line=int(row_id), column=0,
            item_index=int(row_id), next_id=str(next_id or ""), play_time=str(play_time or ""),
            speed_dep=str(speed_dep or ""), action_type=str(act_type or ""),
        )
        snap.actions[f"{owner}:{act_id}"] = rec
        val = _parse_decimal(rec.play_time)
        if val is None or val <= 0 or (rec.action_id == "SelfDestroy" and (rec.action_type != "PASSIVE" or rec.next_id != "")):
            snap.diagnostics.append(_diag("ILLEGAL_TIMING_PARAM", "parameter_drift", family, rel_file, int(row_id), 0, int(row_id), rec.action_id, f"Invalid ActionInfo row_id={row_id} for {owner}:{act_id}"))


def _verify_sqlite_action_list(conn: sqlite3.Connection, rel_file: str, snap: ServerSnapshot) -> None:
    known_hashes = {item_hash_32(rec.owner + rec.action_id): rec for rec in snap.actions.values()}
    for idx, (hash_val, class_id) in enumerate(conn.execute("SELECT Hash, ClassId FROM ActionList"), start=1):
        rec = known_hashes.get(int(hash_val))
        if rec is not None and rec.owner != str(class_id):
            snap.diagnostics.append(_diag("ITEM_HASH_MISMATCH", "parameter_drift", rec.family, rel_file, idx, 0, idx, rec.action_id, f"ActionList ClassId '{class_id}' != owner '{rec.owner}' for hash {hash_val}"))


def load_server_source_tree(server_root: Path) -> ServerSnapshot:
    """Read server ActionList.xml and SkillList.xml (if present) from kritika_zero tree."""
    snap = ServerSnapshot(source_label=str(server_root))
    db_candidates = [server_root / "Common/Database", server_root / "resource-minimal/Common/Database"]
    for db_dir in db_candidates:
        action_list = db_dir / "ActionList.xml"
        if action_list.is_file():
            snap.has_authoritative_actions = True
            rel = action_list.relative_to(server_root).as_posix()
            parsed, _ = _parse_action_list_xml(action_list, rel, snap.diagnostics, allow_pipe=False)
            for res_path, (_, family, node) in parsed.items():
                snap.resources[res_path] = (res_path, family, node.line, node.item_index)
        skill_list = db_dir / "SkillList.xml"
        if skill_list.is_file():
            _load_server_skill_manifest(server_root, db_dir, skill_list, snap)
    return snap


def _load_server_skill_manifest(server_root: Path, db_dir: Path, skill_list: Path, snap: ServerSnapshot) -> None:
    rel = skill_list.relative_to(server_root).as_posix()
    try:
        root = parse_xml_with_locations(skill_list.read_bytes())
    except (expat.ExpatError, UnicodeDecodeError, ValueError, OSError) as exc:
        snap.diagnostics.append(_diag("XML_PARSE_ERROR", "parameter_drift", "SKILL", rel, 1, 0, None, "SkillList.xml", str(exc)))
        return
    lists = _children(root, "SkillList")
    if len(lists) != 1:
        return
    hash_owners: dict[int, set[str]] = {}
    seen_defs: dict[int, tuple[str, tuple[str, ...]]] = {}
    for item in _children(lists[0], "item"):
        val = item.attrib.get("value", "").strip()
        if not val.startswith("/Database/Skill/") or not val.endswith(".xml") or ".." in val:
            snap.diagnostics.append(_diag("INVALID_SKILL_PATH", "parameter_drift", "SKILL", rel, item.line, item.column, item.item_index, val or "<empty>", "Invalid skill resource path"))
            continue
        skill_file = db_dir / "Skill" / val[len("/Database/Skill/"):]
        if not skill_file.is_file():
            snap.diagnostics.append(_diag("DANGLING_ACTION_REF", "orphan_server_actions", "SKILL", rel, item.line, item.column, item.item_index, val, f"Missing skill XML: {val}"))
            continue
        _parse_skill_xml(skill_file, skill_file.relative_to(server_root).as_posix(), hash_owners, seen_defs, snap)


def _parse_skill_xml(
    skill_file: Path, rel_file: str, hash_owners: dict[int, set[str]],
    seen_defs: dict[int, tuple[str, tuple[str, ...]]], snap: ServerSnapshot,
) -> None:
    try:
        root = parse_xml_with_locations(skill_file.read_bytes())
    except (expat.ExpatError, UnicodeDecodeError, ValueError, OSError) as exc:
        snap.diagnostics.append(_diag("XML_PARSE_ERROR", "parameter_drift", "SKILL", rel_file, 1, 0, None, skill_file.name, str(exc)))
        return
    for skills_node in _children(root, "Skills"):
        for item in _children(skills_node, "item"):
            if _child_value(item, "SkillType") != "ACTIVE":
                continue
            skill_id = _child_value(item, "Id")
            if not skill_id:
                continue
            family = (_child_value(item, "OwnerClassType") or "SKILL").upper()
            h_val = _register_hash_check(hash_owners, skill_id, None, family, rel_file, item.line, item.item_index, skill_id, snap.diagnostics)
            details = _children(item, "SkillDetailInfo")
            if len(details) != 1:
                snap.diagnostics.append(_diag("AMBIGUOUS_SERVER_SKILL", "parameter_drift", family, rel_file, item.line, item.column, item.item_index, skill_id, f"Missing/duplicate SkillDetailInfo for {skill_id}"))
                continue
            keys = ("AttackNum", "MaxLevel", "AttackPowerRate", "AttackPowerRatePerLevel", "ConsumeMp", "Cooldown")
            fields = {k: _child_value(details[0], k) for k in keys}
            if not _validate_skill_bounds(skill_id, family, rel_file, item.line, item.item_index, fields, snap.diagnostics):
                continue
            sig = (skill_id, tuple(fields[k] for k in keys))
            if h_val in seen_defs and seen_defs[h_val] != sig:
                snap.diagnostics.append(_diag("AMBIGUOUS_SERVER_SKILL", "parameter_drift", family, rel_file, item.line, item.column, item.item_index, skill_id, f"Conflicting duplicate active skill '{skill_id}'"))
                snap.skills.pop(h_val, None)
            else:
                seen_defs[h_val] = sig
                snap.skills[h_val] = skill_id


def cross_reference(client: ClientSnapshot, server: ServerSnapshot) -> list[Diagnostic]:
    """Perform bidirectional reconciliation between client and server action/resource catalogs."""
    findings = list(client.diagnostics) + list(server.diagnostics)
    if not server.has_authoritative_actions:
        return findings
    if server.resources:
        for res_path, (_, family, node) in client.resources.items():
            if res_path not in server.resources:
                findings.append(_diag("ORPHAN_CLIENT_ACTION", "orphan_client_actions", family, "kritika_test/fast_overlay_turbo/Database/ActionCommandList_Turbo.xml", node.line, node.column, node.item_index, res_path, f"Client action resource absent from server catalog: {res_path}"))
        for res_path, (_, family, line, idx) in server.resources.items():
            if res_path not in client.resources:
                findings.append(_diag("ORPHAN_SERVER_ACTION", "orphan_server_actions", family, server.source_label, line, 0, idx, res_path, f"Server action resource absent from client manifest: {res_path}"))
    if client.actions and server.actions:
        _diff_action_records(client.actions, server.actions, findings)
    return findings


def _diff_action_records(
    client_actions: dict[str, ActionRecord], server_actions: dict[str, ActionRecord], findings: list[Diagnostic]
) -> None:
    for key, c_rec in client_actions.items():
        s_rec = server_actions.get(key)
        if s_rec is None:
            findings.append(_diag("ORPHAN_CLIENT_ACTION", "orphan_client_actions", c_rec.family, c_rec.file, c_rec.line, c_rec.column, c_rec.item_index, c_rec.action_id, f"Client action '{key}' absent from server"))
            continue
        if c_rec.play_time and s_rec.play_time:
            c_pt, s_pt = _parse_decimal(c_rec.play_time), _parse_decimal(s_rec.play_time)
            if c_pt is not None and s_pt is not None and abs(c_pt - s_pt) > Decimal("1e-6"):
                findings.append(_diag("PARAMETER_DRIFT", "parameter_drift", c_rec.family, c_rec.file, c_rec.line, c_rec.column, c_rec.item_index, c_rec.action_id, f"PlayTime drift for '{key}': client={c_pt} vs server={s_pt}"))
        if c_rec.next_id and s_rec.next_id and c_rec.next_id != s_rec.next_id:
            findings.append(_diag("PARAMETER_DRIFT", "parameter_drift", c_rec.family, c_rec.file, c_rec.line, c_rec.column, c_rec.item_index, c_rec.action_id, f"NextActionId drift for '{key}': client={c_rec.next_id} vs server={s_rec.next_id}"))
    for key, s_rec in server_actions.items():
        if key not in client_actions:
            findings.append(_diag("ORPHAN_SERVER_ACTION", "orphan_server_actions", s_rec.family, s_rec.file, s_rec.line, s_rec.column, s_rec.item_index, s_rec.action_id, f"Server action '{key}' absent from client"))


def build_report(client_root: Path, client: ClientSnapshot, server: ServerSnapshot, findings: list[Diagnostic]) -> dict[str, object]:
    orphan_client = [asdict(d) for d in findings if d.category == "orphan_client_actions"]
    orphan_server = [asdict(d) for d in findings if d.category == "orphan_server_actions"]
    param_drift = [asdict(d) for d in findings if d.category == "parameter_drift"]
    grouped: dict[str, dict[str, list[dict[str, object]]]] = {}
    for diag in findings:
        bucket = grouped.setdefault(diag.family, {"orphan_client_actions": [], "orphan_server_actions": [], "parameter_drift": []})
        bucket[diag.category].append(asdict(diag))
    blocking = sum(1 for d in findings if d.severity == "blocking")
    exit_code = EXIT_BLOCKING if blocking > 0 else EXIT_OK
    return {
        "status": "FAIL" if blocking > 0 else "PASS",
        "exit_code": exit_code,
        "client_root": str(client_root),
        "server_source": server.source_label,
        "summary": {
            "client_action_resources": len(client.resources),
            "client_override_resources": len(client.overrides),
            "client_actions": len(client.actions),
            "server_actions": len(server.actions) + len(server.resources),
            "server_skills": len(server.skills),
            "orphan_client_count": len(orphan_client),
            "orphan_server_count": len(orphan_server),
            "parameter_drift_count": len(param_drift),
            "blocking_count": blocking,
            "warning_count": len(findings) - blocking,
        },
        "orphan_client_actions": orphan_client,
        "orphan_server_actions": orphan_server,
        "parameter_drift": param_drift,
        "grouped_by_family": grouped,
    }


def _resolve_server_snapshot(
    server_root: Path | None, server_catalog: Path | None, server_sqlite: Path | None
) -> ServerSnapshot:
    if server_catalog is not None:
        return load_server_catalog(server_catalog)
    if server_sqlite is not None:
        return load_server_sqlite(server_sqlite)
    if server_root is None:
        return ServerSnapshot()
    suffix = server_root.suffix.lower()
    if server_root.is_file() and suffix in (".json", ".csv"):
        return load_server_catalog(server_root)
    if server_root.is_file() and suffix in (".db", ".sqlite", ".sqlite3"):
        return load_server_sqlite(server_root)
    return load_server_source_tree(server_root)


def run_audit(
    client_root: Path, server_root: Path | None = None,
    server_catalog: Path | None = None, server_sqlite: Path | None = None,
) -> dict[str, object]:
    client = audit_client_assets(client_root)
    server = _resolve_server_snapshot(server_root, server_catalog, server_sqlite)
    findings = cross_reference(client, server)
    return build_report(client_root, client, server, findings)


def _format_summary(report: dict[str, object]) -> str:
    s = report["summary"]
    lines = [
        f"[L194 Cross-Ref Audit] status={report['status']} exit_code={report['exit_code']} server={report['server_source']}",
        f"  client_resources={s['client_action_resources']} overrides={s['client_override_resources']} server_actions={s['server_actions']} server_skills={s['server_skills']}",
        f"  orphan_client={s['orphan_client_count']} orphan_server={s['orphan_server_count']} parameter_drift={s['parameter_drift_count']} blocking={s['blocking_count']}",
    ]
    for family, groups in sorted(report["grouped_by_family"].items()):
        lines.append(f"  [{family}]")
        for table in ("orphan_client_actions", "orphan_server_actions", "parameter_drift"):
            for item in groups[table]:
                idx_tag = f" item#{item['item_index']}" if item["item_index"] is not None else ""
                lines.append(f"    - {item['code']} {item['file']}:{item['line']}{idx_tag} ({item['action_name']}): {item['message']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cross-repo skill & action reference auditor.")
    parser.add_argument("--client-root", type=Path, default=Path("."), help="Client repository root.")
    parser.add_argument("--server-root", type=Path, default=None, help="Server repository root or offline catalog.")
    parser.add_argument("--server-catalog", type=Path, default=None, help="Offline authoritative JSON/CSV catalog.")
    parser.add_argument("--server-sqlite", type=Path, default=None, help="Read-only SQLite static database.")
    parser.add_argument("--json-out", type=Path, default=None, help="Optional path to export JSON report.")
    args = parser.parse_args(argv)
    report = run_audit(args.client_root, args.server_root, args.server_catalog, args.server_sqlite)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(_format_summary(report))
    return int(report["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
