#!/usr/bin/env python3
# 【模块职责】基于 expat 解析双端动作与技能清单 XML，提取精确行列/序号坐标并执行双模契约校验。
# 【上游入口与下游输出】供 l194_skill_action_crossref.py 调用，输出规范化条目列表与结构化契约告警。
# 【线程模型与不变量】纯标准库无状态只读解析；严禁修改输入文件，规范化保留原版大小写语义。
# 【安全修改指南（供人类与轻量 AI 阅读）】调整规则须同步对照 StageActionCatalog.java、SkillManifest.java 并跑通单元测试。
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Literal
import xml.parsers.expat as expat

UTF8_BOM = b"\xef\xbb\xbf"
ACTION_PREFIX = "/Database/Action/"
SKILL_PREFIX = "/Database/Skill/"
Severity = Literal["blocking", "baseline_known"]


@dataclass(frozen=True)
class XmlItemCoord:
    item_index: int
    line: int
    column: int
    value: str
    type_attr: str | None


@dataclass(frozen=True)
class XmlTagCoord:
    item_index: int
    line: int
    column: int
    tag: str
    value: str
    type_attr: str | None


@dataclass(frozen=True)
class NormalizedActionEntry:
    file: str
    item_index: int
    line: int
    column: int
    raw_value: str
    canonical_path: str
    action_name: str
    class_tag: str | None
    type_attr: str | None


@dataclass(frozen=True)
class ContractFinding:
    file: str
    category: str
    key: str
    action_name: str
    line: int
    column: int
    item_index: int
    detail: str
    severity: Severity = "blocking"

    def fingerprint(self) -> tuple[str, str, str]:
        return (self.file, self.category, self.key)

    def with_severity(self, severity: Severity) -> ContractFinding:
        return ContractFinding(
            self.file, self.category, self.key, self.action_name,
            self.line, self.column, self.item_index, self.detail, severity,
        )


def extract_action_name(path_str: str, item_index: int) -> str:
    cleaned = path_str.strip().rstrip("/")
    if not cleaned:
        return f"item[{item_index}]"
    base = cleaned.rsplit("/", 1)[-1]
    return base[:-4] if base.endswith(".xml") and len(base) > 4 else base


def _prepare_xml_bytes(rel_path: str, raw: bytes) -> tuple[bytes | None, ContractFinding | None]:
    if b"<!DOCTYPE" in raw.replace(b"\x00", b"").upper():
        err = ContractFinding(rel_path, "xml_dtd_forbidden", "doctype", "xml", 1, 0, 0, "DTD declaration is forbidden")
        return None, err
    cleaned = raw[len(UTF8_BOM) :] if raw.startswith(UTF8_BOM) else raw
    try:
        cleaned.decode("utf-8")
    except UnicodeDecodeError as exc:
        err = ContractFinding(rel_path, "xml_encoding_error", "utf8", "xml", 1, 0, 0, f"invalid UTF-8: {exc}")
        return None, err
    return cleaned, None


def _run_expat(
    rel_path: str,
    raw: bytes,
    on_element: Callable[[expat.XMLParserType, str, str, dict[str, str]], None],
) -> list[ContractFinding]:
    payload, prep_err = _prepare_xml_bytes(rel_path, raw)
    if prep_err is not None or payload is None:
        return [prep_err] if prep_err else []
    stack: list[str] = []
    parser = expat.ParserCreate()

    def on_start(tag: str, attrs: dict[str, str]) -> None:
        parent = stack[-1] if stack else ""
        on_element(parser, parent, tag, attrs)
        stack.append(tag)

    def on_end(_tag: str) -> None:
        if stack:
            stack.pop()

    parser.StartElementHandler = on_start
    parser.EndElementHandler = on_end
    try:
        parser.Parse(payload, True)
    except expat.ExpatError as exc:
        return [ContractFinding(rel_path, "xml_parse_error", "parse_error", "xml", exc.lineno, exc.offset, 0, f"XML syntax error: {exc}")]
    return []


def parse_list_items_expat(
    rel_path: str,
    raw: bytes,
    container_tag: str,
    *,
    require_array_type: bool = False,
) -> tuple[list[XmlItemCoord], list[ContractFinding]]:
    items: list[XmlItemCoord] = []
    findings: list[ContractFinding] = []
    container_seen = False

    def handle(parser: expat.XMLParserType, parent: str, tag: str, attrs: dict[str, str]) -> None:
        nonlocal container_seen
        if tag == container_tag:
            container_seen = True
            if require_array_type and attrs.get("type") != "array":
                findings.append(ContractFinding(
                    rel_path, "invalid_container_type", container_tag, container_tag,
                    parser.CurrentLineNumber, parser.CurrentColumnNumber, 0,
                    f"<{container_tag}> must declare type='array'",
                ))
        elif tag == "item" and parent == container_tag:
            items.append(XmlItemCoord(
                len(items) + 1, parser.CurrentLineNumber, parser.CurrentColumnNumber,
                attrs.get("value", ""), attrs.get("type"),
            ))

    parse_errors = _run_expat(rel_path, raw, handle)
    if parse_errors:
        return [], parse_errors
    if not container_seen:
        findings.append(ContractFinding(
            rel_path, "missing_container", container_tag, container_tag, 1, 0, 0, f"missing <{container_tag}> element"
        ))
    return items, findings


def parse_dblist_children_expat(rel_path: str, raw: bytes) -> tuple[list[XmlTagCoord], list[ContractFinding]]:
    tags: list[XmlTagCoord] = []
    db_seen = False

    def handle(parser: expat.XMLParserType, parent: str, tag: str, attrs: dict[str, str]) -> None:
        nonlocal db_seen
        if tag == "DatabaseList":
            db_seen = True
        elif parent == "DatabaseList":
            tags.append(XmlTagCoord(
                len(tags) + 1, parser.CurrentLineNumber, parser.CurrentColumnNumber,
                tag, attrs.get("value", ""), attrs.get("type"),
            ))

    parse_errors = _run_expat(rel_path, raw, handle)
    if parse_errors:
        return [], parse_errors
    if not db_seen:
        return [], [ContractFinding(rel_path, "missing_container", "DatabaseList", "DatabaseList", 1, 0, 0, "missing <DatabaseList> element")]
    return tags, []


def _check_common_path_guards(
    rel_path: str,
    item: XmlItemCoord,
    canonical_path: str,
    prefix: str,
    action_name: str,
    findings: list[ContractFinding],
) -> None:
    if "\\" in canonical_path:
        findings.append(ContractFinding(
            rel_path, "invalid_backslash", canonical_path, action_name,
            item.line, item.column, item.item_index, f"item #{item.item_index} contains backslash: {item.value!r}",
        ))
    if ".." in canonical_path:
        findings.append(ContractFinding(
            rel_path, "path_traversal", canonical_path, action_name,
            item.line, item.column, item.item_index, f"item #{item.item_index} contains forbidden '..' traversal: {item.value!r}",
        ))
    if not canonical_path.startswith(prefix) or not canonical_path.endswith(".xml"):
        findings.append(ContractFinding(
            rel_path, "invalid_resource_path", canonical_path, action_name,
            item.line, item.column, item.item_index,
            f"item #{item.item_index} must start with {prefix!r} and end with '.xml': {item.value!r}",
        ))


def _normalize_client_item(
    rel_path: str, item: XmlItemCoord, findings: list[ContractFinding]
) -> NormalizedActionEntry | None:
    raw_val = item.value
    stripped = raw_val.strip()
    if not stripped:
        key = f"item[{item.item_index}]"
        findings.append(ContractFinding(
            rel_path, "empty_action_value", key, key, item.line, item.column, item.item_index,
            f"item #{item.item_index} has empty value attribute",
        ))
        return None

    parts = stripped.split("|", 1)
    canonical_path = parts[0].strip()
    class_tag = parts[1].strip() if len(parts) == 2 else None
    action_name = extract_action_name(canonical_path, item.item_index)

    if raw_val != stripped:
        findings.append(ContractFinding(
            rel_path, "trailing_whitespace", stripped, action_name,
            item.line, item.column, item.item_index,
            f"item #{item.item_index} ({action_name}) has leading/trailing whitespace: {raw_val!r}",
        ))
    if len(parts) == 2 and (not canonical_path or not class_tag or "|" in parts[1]):
        findings.append(ContractFinding(
            rel_path, "invalid_pipe_syntax", stripped, action_name,
            item.line, item.column, item.item_index,
            f"item #{item.item_index} ({action_name}) has malformed '|' syntax: {raw_val!r}",
        ))
    _check_common_path_guards(rel_path, item, canonical_path, ACTION_PREFIX, action_name, findings)
    return NormalizedActionEntry(
        rel_path, item.item_index, item.line, item.column, raw_val,
        canonical_path, action_name, class_tag or None, item.type_attr,
    )


def _check_duplicate_entry(
    rel_path: str,
    entry: NormalizedActionEntry,
    seen_paths: dict[str, NormalizedActionEntry],
    category: str,
    findings: list[ContractFinding],
) -> None:
    low_path = entry.canonical_path.lower()
    prev = seen_paths.get(low_path)
    if prev is not None:
        findings.append(ContractFinding(
            rel_path, category, entry.canonical_path, entry.action_name,
            entry.line, entry.column, entry.item_index,
            f"duplicate entry {entry.canonical_path!r} (first at item #{prev.item_index})",
        ))
        return
    seen_paths[low_path] = entry


def audit_client_action_list(
    rel_path: str, raw: bytes
) -> tuple[list[NormalizedActionEntry], list[ContractFinding], int]:
    items, findings = parse_list_items_expat(rel_path, raw, "ActionList")
    entries: list[NormalizedActionEntry] = []
    seen_paths: dict[str, NormalizedActionEntry] = {}
    missing_type_count = 0

    for item in items:
        if item.type_attr != "resource":
            missing_type_count += 1
        entry = _normalize_client_item(rel_path, item, findings)
        if entry is None:
            continue
        entries.append(entry)
        _check_duplicate_entry(rel_path, entry, seen_paths, "duplicate_action_path", findings)
    return entries, findings, missing_type_count


def _validate_server_item(
    rel_path: str, item: XmlItemCoord, prefix: str, findings: list[ContractFinding]
) -> NormalizedActionEntry | None:
    raw_val = item.value
    stripped = raw_val.strip()
    action_name = extract_action_name(stripped.split("|", 1)[0], item.item_index)
    if not stripped:
        findings.append(ContractFinding(
            rel_path, "empty_resource_value", f"item[{item.item_index}]", action_name,
            item.line, item.column, item.item_index, f"item #{item.item_index} has empty value attribute",
        ))
        return None
    if raw_val != stripped:
        findings.append(ContractFinding(
            rel_path, "trailing_whitespace", stripped, action_name,
            item.line, item.column, item.item_index,
            f"item #{item.item_index} ({action_name}) has leading/trailing whitespace: {raw_val!r}",
        ))
    if item.type_attr != "resource":
        findings.append(ContractFinding(
            rel_path, "server_missing_resource_type", stripped, action_name,
            item.line, item.column, item.item_index,
            f"item #{item.item_index} ({action_name}) missing required type='resource'",
        ))
    if "|" in raw_val:
        findings.append(ContractFinding(
            rel_path, "server_forbidden_pipe", stripped, action_name,
            item.line, item.column, item.item_index,
            f"item #{item.item_index} ({action_name}) contains forbidden '|' in server manifest: {raw_val!r}",
        ))
    _check_common_path_guards(rel_path, item, stripped, prefix, action_name, findings)
    return NormalizedActionEntry(
        rel_path, item.item_index, item.line, item.column, raw_val,
        stripped, action_name, None, item.type_attr,
    )


def audit_server_action_list(
    rel_path: str, raw: bytes
) -> tuple[list[NormalizedActionEntry], list[ContractFinding]]:
    items, findings = parse_list_items_expat(rel_path, raw, "ActionList")
    entries: list[NormalizedActionEntry] = []
    seen_paths: dict[str, NormalizedActionEntry] = {}
    seen_ids: dict[str, NormalizedActionEntry] = {}

    for item in items:
        entry = _validate_server_item(rel_path, item, ACTION_PREFIX, findings)
        if entry is None:
            continue
        entries.append(entry)
        _check_duplicate_entry(rel_path, entry, seen_paths, "duplicate_action_path", findings)
        prev_id = seen_ids.get(entry.action_name)
        if prev_id is not None:
            findings.append(ContractFinding(
                rel_path, "duplicate_action_id", entry.action_name, entry.action_name,
                entry.line, entry.column, entry.item_index,
                f"duplicate server action ID {entry.action_name!r} (first at item #{prev_id.item_index})",
            ))
        else:
            seen_ids[entry.action_name] = entry
    return entries, findings


def audit_server_skill_list(
    rel_path: str, raw: bytes
) -> tuple[list[NormalizedActionEntry], list[ContractFinding]]:
    items, findings = parse_list_items_expat(rel_path, raw, "SkillList", require_array_type=True)
    if not items and not findings:
        findings.append(ContractFinding(
            rel_path, "empty_skill_manifest", "SkillList", "SkillList", 1, 0, 0,
            "server SkillList.xml contains zero <item> entries",
        ))
        return [], findings

    entries: list[NormalizedActionEntry] = []
    seen_paths: dict[str, NormalizedActionEntry] = {}
    for item in items:
        entry = _validate_server_item(rel_path, item, SKILL_PREFIX, findings)
        if entry is None:
            continue
        entries.append(entry)
        _check_duplicate_entry(rel_path, entry, seen_paths, "duplicate_skill_entry", findings)
    return entries, findings
