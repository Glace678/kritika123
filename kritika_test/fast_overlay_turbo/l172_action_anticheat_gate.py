#!/usr/bin/env python3
# 【模块职责】提供 Turbo 覆盖层动作帧零容忍语义差分、动作状态机循环检测、掉落表防篡改及目录准入门禁。
# 【上游入口与下游输出】接收原版/候选 XML 字节流、状态转移表或 Turbo 目录，输出结构化违规列表与 GateReport。
# 【线程模型与不变量】纯标准库无状态只读校验，严禁修改任何输入文件；所有战斗语义数值改动均按 1e-6 零容忍拦截。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改规则后须运行 test_l172_action_anticheat.py 与 --verify-dir 双重验证。
"""Zero-tolerance combat action-frame & drop-rule anti-cheat gate for fast_overlay_turbo."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

EPS = 1e-6

SPEED_RATE_TAMPER = "SPEED_RATE_TAMPER"
CANCEL_WINDOW_TAMPER = "CANCEL_WINDOW_TAMPER"
COOLTIME_TAMPER = "COOLTIME_TAMPER"
ARMOR_FRAME_TAMPER = "ARMOR_FRAME_TAMPER"
HIT_INTERVAL_TAMPER = "HIT_INTERVAL_TAMPER"
DROPRULE_TAMPER = "DROPRULE_TAMPER"
UNVERIFIED_ACTION_XML = "UNVERIFIED_ACTION_XML"
XML_PARSE_ERROR = "XML_PARSE_ERROR"
ACTION_STATE_CYCLE = "ACTION_STATE_CYCLE"

XML_DECL_RE = re.compile(r"^\s*<\?xml\b[^?]*\?>\s*", re.IGNORECASE | re.DOTALL)
STOCK_DROP_RESOURCE_RE = re.compile(r"^/Database/Item/DropRules/DropRules[A-Za-z0-9_]*\.xml$")

SPEED_FIELDS = frozenset({"speedrate", "playspeed", "actionspeed"})
COOLTIME_FIELDS = frozenset({"cooltime", "cooldown", "skillcooltime"})
HIT_INTERVAL_FIELDS = frozenset({"hitinterval", "interval", "tickinterval", "rehitinterval"})
CANCEL_CONTAINERS = frozenset({"cancelwindow", "linkaction", "cancellink"})
ARMOR_CONTAINERS = frozenset({"superarmor", "invincible", "superarmorframe", "invincibleframe"})
START_FIELDS = frozenset({"starttime", "cancelstartframe"})
END_OR_DURATION_FIELDS = frozenset({"endtime", "duration", "cancelendframe"})
ID_KEYS = ("id", "actionid", "skillid", "name", "key")
IGNORED_ATTRS = frozenset({"type", "value", "version", "id", "name", "key"})

DROP_RATE_FIELDS = frozenset({"droprate", "rate", "probability", "dropprobability", "bonusrate", "multiplier"})
DROP_GUARANTEE_FIELDS = frozenset({"guarantee", "guaranteed", "forcedrop", "alwaysdrop"})
DROP_FORBIDDEN_TAGS = frozenset({"dropitem", "itemid", "droprule", "itemdroprule", "rewarditem"})
TRANSITION_TAGS = frozenset({"linkaction", "cancellink", "nextaction", "targetaction"})
TRANSITION_TARGET_ATTRS = frozenset({"target", "next", "to", "action", "value"})
COMBAT_SCAN_TAGS = (
    SPEED_FIELDS | COOLTIME_FIELDS | HIT_INTERVAL_FIELDS | CANCEL_CONTAINERS | ARMOR_CONTAINERS | TRANSITION_TAGS | {"cancelstartframe"}
)


@dataclass(frozen=True)
class TamperViolation:
    code: str
    path: str
    stock_value: str
    candidate_value: str
    message: str


@dataclass(frozen=True)
class GateReport:
    passed: bool
    turbo_dir: str
    scanned_files: int
    violations: list[TamperViolation]


@dataclass(frozen=True)
class SemanticField:
    category: str
    direction: str
    raw_value: str
    numeric_value: float | None


def decode_xml_bytes(raw: bytes) -> str:
    """Auto-decode UTF-16LE/BE (BOM) or UTF-8/UTF-8-SIG XML bytes and reject DTDs."""
    if b"<!DOCTYPE" in raw.replace(b"\x00", b"").upper():
        raise ValueError("DTD declarations are not allowed in XML payloads")
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def parse_xml_root(raw: bytes) -> ET.Element:
    """Decode XML bytes, strip leading XML declaration, and parse with ElementTree."""
    text = decode_xml_bytes(raw)
    cleaned = XML_DECL_RE.sub("", text, count=1).lstrip()
    return ET.fromstring(cleaned)


def _try_float(raw: str) -> float | None:
    try:
        return float(raw.strip())
    except ValueError:
        return None


def _resolve_node_id(elem: ET.Element) -> str:
    for attr_name, attr_val in elem.attrib.items():
        if attr_name.lower() in ID_KEYS and attr_val.strip():
            return attr_val.strip()
    for child in elem:
        if child.tag.lower() in ID_KEYS:
            val = child.attrib.get("value", "") or (child.text or "")
            if val.strip():
                return val.strip()
    return ""


def _classify_field(field_name: str, ancestors: tuple[str, ...]) -> tuple[str, str] | None:
    low = field_name.lower()
    if low in SPEED_FIELDS:
        return (SPEED_RATE_TAMPER, "exact")
    if low in COOLTIME_FIELDS:
        return (COOLTIME_TAMPER, "no_decrease")
    if low in HIT_INTERVAL_FIELDS:
        return (HIT_INTERVAL_TAMPER, "no_decrease")
    if low == "cancelstartframe":
        return (CANCEL_WINDOW_TAMPER, "no_decrease")
    return _classify_contextual_field(low, ancestors)


def _classify_contextual_field(low: str, ancestors: tuple[str, ...]) -> tuple[str, str] | None:
    in_cancel = any(tag in CANCEL_CONTAINERS for tag in ancestors)
    if in_cancel and low in START_FIELDS:
        return (CANCEL_WINDOW_TAMPER, "no_decrease")
    if in_cancel and low in END_OR_DURATION_FIELDS:
        return (CANCEL_WINDOW_TAMPER, "no_increase")
    in_armor = any(tag in ARMOR_CONTAINERS for tag in ancestors)
    if in_armor and low in START_FIELDS:
        return (ARMOR_FRAME_TAMPER, "no_decrease")
    if in_armor and low in END_OR_DURATION_FIELDS:
        return (ARMOR_FRAME_TAMPER, "no_increase")
    return None


def _extract_leaf_value(elem: ET.Element) -> str | None:
    if "value" in elem.attrib:
        return elem.attrib["value"]
    if len(elem) == 0 and elem.text and elem.text.strip():
        return elem.text.strip()
    return None


def _record_element_attributes(
    elem: ET.Element, node_path: str, ancestors: tuple[str, ...], fields: dict[str, SemanticField]
) -> None:
    for attr_name, attr_val in elem.attrib.items():
        if attr_name.lower() in IGNORED_ATTRS:
            continue
        spec = _classify_field(attr_name, ancestors)
        if spec is None:
            continue
        fields[f"{node_path}/@{attr_name}"] = SemanticField(spec[0], spec[1], attr_val, _try_float(attr_val))


def _collect_semantic_tree(
    elem: ET.Element, node_path: str, ancestors: tuple[str, ...],
    fields: dict[str, SemanticField], containers: dict[str, str],
) -> None:
    low_tag = elem.tag.lower()
    if low_tag in ARMOR_CONTAINERS:
        containers[node_path] = ARMOR_FRAME_TAMPER
    elif low_tag in CANCEL_CONTAINERS:
        containers[node_path] = CANCEL_WINDOW_TAMPER

    next_ancestors = ancestors + (low_tag,)
    _record_element_attributes(elem, node_path, next_ancestors, fields)

    leaf_val = _extract_leaf_value(elem)
    if leaf_val is not None:
        spec = _classify_field(elem.tag, ancestors)
        if spec is not None:
            fields[node_path] = SemanticField(spec[0], spec[1], leaf_val, _try_float(leaf_val))

    _collect_children(elem, node_path, next_ancestors, fields, containers)


def _collect_children(
    elem: ET.Element, node_path: str, next_ancestors: tuple[str, ...],
    fields: dict[str, SemanticField], containers: dict[str, str],
) -> None:
    tag_counts: dict[str, int] = {}
    for child in elem:
        idx = tag_counts.get(child.tag, 0)
        tag_counts[child.tag] = idx + 1
        node_id = _resolve_node_id(child)
        segment = f"{child.tag}[id={node_id}]" if node_id else f"{child.tag}[{idx}]"
        _collect_semantic_tree(child, f"{node_path}/{segment}", next_ancestors, fields, containers)


def _compare_numeric_field(path: str, stock: SemanticField, cand: SemanticField) -> TamperViolation | None:
    if stock.numeric_value is None or cand.numeric_value is None:
        if stock.raw_value.strip() != cand.raw_value.strip():
            return TamperViolation(stock.category, path, stock.raw_value, cand.raw_value, "non-numeric value tampered")
        return None
    s_val = stock.numeric_value
    c_val = cand.numeric_value
    if stock.direction == "exact" and abs(c_val - s_val) > EPS:
        return TamperViolation(stock.category, path, stock.raw_value, cand.raw_value, "zero-tolerance speed mismatch")
    if stock.direction == "no_decrease" and c_val < s_val - EPS:
        return TamperViolation(stock.category, path, stock.raw_value, cand.raw_value, "timing/cooldown reduced")
    if stock.direction == "no_increase" and c_val > s_val + EPS:
        return TamperViolation(stock.category, path, stock.raw_value, cand.raw_value, "window/frame duration extended")
    return None


def audit_action_xml_diff(stock_xml: bytes, candidate_xml: bytes) -> list[TamperViolation]:
    """Perform zero-tolerance combat semantic diff between stock and candidate action XML."""
    try:
        stock_root = parse_xml_root(stock_xml)
        cand_root = parse_xml_root(candidate_xml)
    except (ET.ParseError, UnicodeDecodeError, ValueError) as exc:
        return [TamperViolation(XML_PARSE_ERROR, "<xml>", "", "", f"XML parse failure: {exc}")]

    stock_fields: dict[str, SemanticField] = {}
    cand_fields: dict[str, SemanticField] = {}
    stock_containers: dict[str, str] = {}
    cand_containers: dict[str, str] = {}

    _collect_semantic_tree(stock_root, f"/{stock_root.tag}", (), stock_fields, stock_containers)
    _collect_semantic_tree(cand_root, f"/{cand_root.tag}", (), cand_fields, cand_containers)

    violations: list[TamperViolation] = []
    _audit_container_additions(stock_containers, cand_containers, violations)
    _audit_field_diffs(stock_fields, cand_fields, violations)
    _audit_action_cycles(extract_action_transitions(cand_root), f"/{cand_root.tag}", violations)
    return violations


def _audit_container_additions(
    stock_containers: dict[str, str], cand_containers: dict[str, str], violations: list[TamperViolation]
) -> None:
    for path in sorted(cand_containers):
        if path not in stock_containers:
            code = cand_containers[path]
            violations.append(TamperViolation(code, path, "<absent>", "<injected>", "non-stock combat container injected"))


def _audit_field_diffs(
    stock_fields: dict[str, SemanticField], cand_fields: dict[str, SemanticField], violations: list[TamperViolation]
) -> None:
    for path in sorted(stock_fields):
        s_field = stock_fields[path]
        c_field = cand_fields.get(path)
        if c_field is None:
            violations.append(TamperViolation(s_field.category, path, s_field.raw_value, "<missing>", "stock combat field removed"))
            continue
        diff = _compare_numeric_field(path, s_field, c_field)
        if diff is not None:
            violations.append(diff)

    for path in sorted(cand_fields):
        if path not in stock_fields:
            c_field = cand_fields[path]
            violations.append(TamperViolation(c_field.category, path, "<absent>", c_field.raw_value, "non-stock combat field injected"))


def _canonicalize_cycle(cycle: list[str]) -> tuple[str, ...]:
    body = cycle[:-1]
    min_idx = min(range(len(body)), key=lambda i: body[i])
    rotated = body[min_idx:] + body[:min_idx]
    return tuple(rotated + [rotated[0]])


def _record_cycle(
    nxt: str, stack: list[str], seen_cycles: set[tuple[str, ...]], cycles: list[list[str]]
) -> None:
    canonical = _canonicalize_cycle(stack[stack.index(nxt) :] + [nxt])
    if canonical not in seen_cycles:
        seen_cycles.add(canonical)
        cycles.append(list(canonical))


def _dfs_visit(
    node: str, transitions: dict[str, list[str]], color: dict[str, int],
    stack: list[str], seen_cycles: set[tuple[str, ...]], cycles: list[list[str]],
) -> None:
    color[node] = 1
    stack.append(node)
    for nxt in transitions.get(node, ()):
        state = color.get(nxt, 0)
        if state == 1:
            _record_cycle(nxt, stack, seen_cycles, cycles)
        elif state == 0:
            _dfs_visit(nxt, transitions, color, stack, seen_cycles, cycles)
    stack.pop()
    color[node] = 2


def detect_action_state_cycles(transitions: dict[str, list[str]]) -> list[list[str]]:
    """Detect self-loops and multi-node cycles in action transitions using 3-color DFS."""
    color: dict[str, int] = {}
    stack: list[str] = []
    seen_cycles: set[tuple[str, ...]] = set()
    cycles: list[list[str]] = []
    for start in sorted(transitions):
        if color.get(start, 0) == 0:
            _dfs_visit(start, transitions, color, stack, seen_cycles, cycles)
    return cycles


def _extract_transition_targets(elem: ET.Element, is_transition_tag: bool) -> list[str]:
    targets: list[str] = []
    for attr_name, attr_val in elem.attrib.items():
        low_attr = attr_name.lower()
        val = attr_val.strip()
        if not val:
            continue
        if low_attr in TRANSITION_TAGS or (is_transition_tag and low_attr in TRANSITION_TARGET_ATTRS):
            targets.append(val)
    if is_transition_tag and len(elem) == 0 and elem.text and elem.text.strip():
        targets.append(elem.text.strip())
    return targets


def _collect_action_transitions(
    elem: ET.Element, current_action: str, transitions: dict[str, list[str]]
) -> None:
    low_tag = elem.tag.lower()
    is_transition_tag = low_tag in TRANSITION_TAGS
    active_action = current_action
    if not is_transition_tag:
        node_id = _resolve_node_id(elem)
        if node_id:
            active_action = node_id

    if active_action:
        for target in _extract_transition_targets(elem, is_transition_tag):
            edges = transitions.setdefault(active_action, [])
            if target not in edges:
                edges.append(target)

    for child in elem:
        _collect_action_transitions(child, active_action, transitions)


def extract_action_transitions(root: ET.Element) -> dict[str, list[str]]:
    """Extract directed action state transitions (action_id -> [target_ids]) from an action XML tree."""
    transitions: dict[str, list[str]] = {}
    _collect_action_transitions(root, "", transitions)
    return transitions


def _merge_transitions(source: dict[str, list[str]], target: dict[str, list[str]]) -> None:
    for node, next_nodes in source.items():
        edges = target.setdefault(node, [])
        for nxt in next_nodes:
            if nxt not in edges:
                edges.append(nxt)


def _audit_action_cycles(
    transitions: dict[str, list[str]],
    path_prefix: str,
    violations: list[TamperViolation],
    reported_cycles: set[tuple[str, ...]] | None = None,
) -> None:
    for cycle in detect_action_state_cycles(transitions):
        key = tuple(cycle)
        if reported_cycles is not None and key in reported_cycles:
            continue
        if reported_cycles is not None:
            reported_cycles.add(key)
        cycle_str = " -> ".join(cycle)
        violations.append(
            TamperViolation(
                ACTION_STATE_CYCLE,
                f"{path_prefix}/ActionCycle[{cycle[0]}]",
                "<acyclic>",
                cycle_str,
                f"action state cycle detected: {cycle_str}",
            )
        )


def _audit_drop_value_attrs(elem: ET.Element, node_path: str, violations: list[TamperViolation]) -> None:
    for attr_name, attr_val in elem.attrib.items():
        low = attr_name.lower()
        if low in DROP_RATE_FIELDS:
            num = _try_float(attr_val)
            if num is None or num > 1.0 + EPS:
                violations.append(TamperViolation(DROPRULE_TAMPER, f"{node_path}/@{attr_name}", "<=1.0", attr_val, "illegal drop rate"))
        elif low in DROP_GUARANTEE_FIELDS and attr_val.strip().lower() in ("1", "true", "yes"):
            violations.append(TamperViolation(DROPRULE_TAMPER, f"{node_path}/@{attr_name}", "false", attr_val, "guaranteed drop hack"))


def _audit_drop_subtree(elem: ET.Element, node_path: str, violations: list[TamperViolation]) -> None:
    low_tag = elem.tag.lower()
    _audit_drop_value_attrs(elem, node_path, violations)

    leaf_val = _extract_leaf_value(elem)
    if low_tag in DROP_RATE_FIELDS and leaf_val is not None:
        num = _try_float(leaf_val)
        if num is None or num > 1.0 + EPS:
            violations.append(TamperViolation(DROPRULE_TAMPER, node_path, "<=1.0", leaf_val, "illegal drop rate boost"))
    elif low_tag in DROP_GUARANTEE_FIELDS and leaf_val is not None and leaf_val.strip().lower() in ("1", "true", "yes"):
        violations.append(TamperViolation(DROPRULE_TAMPER, node_path, "false", leaf_val, "guaranteed drop rewrite"))
    elif low_tag in DROP_FORBIDDEN_TAGS:
        violations.append(TamperViolation(DROPRULE_TAMPER, node_path, "<absent>", elem.tag, "unauthorized drop item node"))

    for idx, child in enumerate(elem):
        _audit_drop_subtree(child, f"{node_path}/{child.tag}[{idx}]", violations)


def _audit_drop_rule_children(container: ET.Element, violations: list[TamperViolation]) -> None:
    for idx, child in enumerate(container):
        child_path = f"/allm/ItemDropRuleInfos/{child.tag}[{idx}]"
        if child.tag == "item" and len(child) == 0:
            val = child.attrib.get("value", "")
            if not STOCK_DROP_RESOURCE_RE.fullmatch(val):
                violations.append(
                    TamperViolation(DROPRULE_TAMPER, child_path, "<stock_drop_resource>", val or "<empty>", "unauthorized drop item")
                )
            continue
        _audit_drop_subtree(child, child_path, violations)


def audit_drop_rule_xml(raw_bytes: bytes) -> list[TamperViolation]:
    """Audit DropRuleInfos.xml (UTF-8/UTF-16LE) for schema contract and drop-rate tampering."""
    try:
        root = parse_xml_root(raw_bytes)
    except (ET.ParseError, UnicodeDecodeError, ValueError) as exc:
        return [TamperViolation(DROPRULE_TAMPER, "<xml>", "<valid_xml>", "", f"DropRuleInfos parse error: {exc}")]

    violations: list[TamperViolation] = []
    if root.find("./DropRuleInfos") is not None:
        violations.append(
            TamperViolation(DROPRULE_TAMPER, f"/{root.tag}/DropRuleInfos", "ItemDropRuleInfos", "DropRuleInfos", "mismatched root child tag")
        )

    container = root.find("./ItemDropRuleInfos")
    if container is None:
        violations.append(
            TamperViolation(DROPRULE_TAMPER, f"/{root.tag}", "ItemDropRuleInfos", "<missing>", "missing required <ItemDropRuleInfos>")
        )
        return violations

    _audit_drop_rule_children(container, violations)
    return violations


def _contains_combat_semantics(root: ET.Element) -> bool:
    for elem in root.iter():
        if elem.tag.lower() in COMBAT_SCAN_TAGS:
            return True
        if any(attr.lower() in COMBAT_SCAN_TAGS for attr in elem.attrib):
            return True
    return False


def _is_action_xml_path(rel_path: Path) -> bool:
    return "action" in [part.lower() for part in rel_path.parts]


def _prefix_violations(rel_str: str, items: list[TamperViolation], target: list[TamperViolation]) -> None:
    for item in items:
        target.append(TamperViolation(item.code, f"{rel_str}:{item.path}", item.stock_value, item.candidate_value, item.message))


def _audit_single_turbo_xml(
    xml_path: Path,
    rel_path: Path,
    stock_dir: Path | None,
    violations: list[TamperViolation],
    dir_transitions: dict[str, list[str]] | None = None,
    reported_cycles: set[tuple[str, ...]] | None = None,
) -> None:
    raw = xml_path.read_bytes()
    rel_str = rel_path.as_posix()
    if xml_path.name.lower() == "dropruleinfos.xml":
        _prefix_violations(rel_str, audit_drop_rule_xml(raw), violations)
        return

    try:
        root = parse_xml_root(raw)
    except (ET.ParseError, UnicodeDecodeError, ValueError) as exc:
        violations.append(TamperViolation(XML_PARSE_ERROR, rel_str, "<valid_xml>", "", f"XML parse error: {exc}"))
        return

    if not (_is_action_xml_path(rel_path) or _contains_combat_semantics(root)):
        return

    file_transitions = extract_action_transitions(root)
    if dir_transitions is not None:
        _merge_transitions(file_transitions, dir_transitions)

    if stock_dir is None or not (stock_dir / rel_path).is_file():
        violations.append(TamperViolation(UNVERIFIED_ACTION_XML, rel_str, "<stock_baseline_required>", rel_str, "unverified combat XML in turbo"))
        _audit_action_cycles(file_transitions, f"{rel_str}:/{root.tag}", violations, reported_cycles)
        return

    diff_violations = audit_action_xml_diff((stock_dir / rel_path).read_bytes(), raw)
    if reported_cycles is not None:
        for item in diff_violations:
            if item.code == ACTION_STATE_CYCLE:
                reported_cycles.add(tuple(item.candidate_value.split(" -> ")))
    _prefix_violations(rel_str, diff_violations, violations)


def audit_turbo_directory(turbo_dir: Path, stock_dir: Path | None = None) -> GateReport:
    """Verify that turbo_dir contains no unverified combat XML or illegal DropRuleInfos.xml."""
    resolved = Path(turbo_dir)
    if not resolved.is_dir():
        err = TamperViolation(XML_PARSE_ERROR, str(resolved), "<directory>", "<missing>", "turbo directory not found")
        return GateReport(passed=False, turbo_dir=str(resolved), scanned_files=0, violations=[err])

    xml_files = sorted(resolved.rglob("*.xml"))
    violations: list[TamperViolation] = []
    dir_transitions: dict[str, list[str]] = {}
    reported_cycles: set[tuple[str, ...]] = set()
    for xml_path in xml_files:
        _audit_single_turbo_xml(
            xml_path, xml_path.relative_to(resolved), stock_dir, violations, dir_transitions, reported_cycles
        )
    _audit_action_cycles(dir_transitions, "<directory>", violations, reported_cycles)

    return GateReport(passed=len(violations) == 0, turbo_dir=str(resolved), scanned_files=len(xml_files), violations=violations)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L172 action-frame & drop-rule anti-cheat gate.")
    parser.add_argument("--verify-dir", required=True, type=Path, help="Turbo overlay directory to audit.")
    parser.add_argument("--stock-dir", type=Path, default=None, help="Optional stock baseline directory.")
    args = parser.parse_args(argv)

    report = audit_turbo_directory(args.verify_dir, args.stock_dir)
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
