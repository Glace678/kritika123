# 【模块职责】提供覆盖层 XML/Lua/JSON/SBF4 四类资产的只读语义级高危外挂静态审计引擎。
# 【上游入口与下游输出】接收文件字节流、目录或仓库路径及可选基线/哈希表，输出结构化 AuditFinding 与 AuditReport。
# 【线程模型与不变量】纯标准库零外部依赖且无共享可变状态，严禁修改任何原版资产或导入 Astra 禁区模块。
# 【安全修改指南】修改规则或阈值后运行 python3 -m unittest discover -s tools/client_security_lab -p 'test_*.py' -v 验证。
"""Read-only semantic static audit engine for Kritika overlay XML/Lua/JSON/SBF4 assets."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from pathlib import Path

EPS, SBF4_MAGIC, SBF4_MIN_SIZE, SPEED_MAX, DAMAGE_RATE_MAX = 1e-6, 0x000FE126, 16, 2.5, 10.0

CHEAT_COOLTIME_ZERO = "CHEAT_COOLTIME_ZERO"
CHEAT_SPEED_OR_CANCEL_TAMPER = "CHEAT_SPEED_OR_CANCEL_TAMPER"
CHEAT_DAMAGE_OR_MP_TAMPER = "CHEAT_DAMAGE_OR_MP_TAMPER"
CHEAT_DROP_RULE_TAMPER = "CHEAT_DROP_RULE_TAMPER"
CHEAT_LUA_FORMULA_SHORTCIRCUIT = "CHEAT_LUA_FORMULA_SHORTCIRCUIT"
CHEAT_LUA_DYNAMIC_INJECTION = "CHEAT_LUA_DYNAMIC_INJECTION"
CHEAT_JSON_BOUNDS_VIOLATION = "CHEAT_JSON_BOUNDS_VIOLATION"
CHEAT_SBF_TAMPER = "CHEAT_SBF_TAMPER"

XML_DECL_RE = re.compile(r"^\s*<\?xml\b[^?]*\?>\s*", re.IGNORECASE | re.DOTALL)
STOCK_DROP_RES_RE = re.compile(r"^/Database/Item/DropRules/DropRules[A-Za-z0-9_]*\.xml$")
STOCK_ACTION_RES_RE = re.compile(r"^/Database/Action/[^\s]+\.xml(?:\|[A-Za-z0-9_]+)?$")
COOLTIME_KEYS = frozenset({"cooltime", "cooldown", "skillcooltime", "reusetime"})
SPEED_KEYS = frozenset({"playspeed", "attackspeed", "movespeed", "speedrate"})
CANCEL_KEYS = frozenset({"canceltime", "hitfreeze", "cancelstartframe"})
CANCEL_CONTAINERS = frozenset({"cancelwindow", "cancellink", "linkaction"})
DAMAGE_KEYS = frozenset({"attackpowerrate", "damagerate", "skilldamagerate"})
MP_KEYS = frozenset({"mpcost", "usemp", "consumemp"})
DROP_RATE_KEYS = frozenset({"droprate", "rate", "probability", "dropprobability", "bonusrate", "multiplier"})
DROP_GUARANTEE_KEYS = frozenset({"guarantee", "guaranteed", "forcedrop", "alwaysdrop"})
DROP_FORBIDDEN_TAGS = frozenset({"dropitem", "itemid", "droprule", "itemdroprule", "rewarditem"})
ID_KEYS = ("id", "actionid", "skillid", "name", "key")
IGNORED_ATTRS = frozenset({"type", "value", "version", "id", "name", "key"})

LUA_REQUIRED_FUNCS: dict[str, tuple[str, ...]] = {
    "enhance.lua": ("GetEnhanceFee", "GetLightEnhanceFee", "SoloZenithEnhanceChance"),
    "getprice.lua": ("GetSellPrice",),
    "getdisassemblefee.lua": ("GetDisassembleFee",),
}
LUA_GUARDED_FUNCS = frozenset({
    "GetEnhanceFee", "GetLightEnhanceFee", "SoloZenithEnhanceChance",
    "SoloZenithEnhanceCharge", "SoloEnhanceChanceBasisPoints", "GetSellPrice", "GetDisassembleFee",
})
LUA_DANGEROUS_CALL_RE = re.compile(
    r"\b(?:loadstring|load|loadfile|dofile)\s*[\(\"'\[]|"
    r"\b(?:os\.execute|os\.popen|io\.open|io\.popen|debug\.setupvalue|debug\.setlocal|debug\.sethook)\b"
)
LUA_CONST_EXPR_RE = re.compile(
    r"^(?:nil|true|false|[+\-]?\d+(?:\.\d+)?(?:[eE][+\-]?\d+)?(?:\s*[+\-*/%^]\s*[+\-]?\d+(?:\.\d+)?)*)$"
)
LUA_FUNC_HEAD_RE = re.compile(r"^\s*(?:local\s+)?function\s+([A-Za-z_][A-Za-z0-9_.:]*)\s*\([^)]*\)")
LUA_WORD_RE = re.compile(r"\b(?:function|if|for|while|repeat|end|until)\b")
LUA_OPEN_WORDS = frozenset({"function", "if", "for", "while", "repeat"})
JSON_GENERIC_BOUNDS: dict[str, tuple[float, float]] = {
    "minimumplayspeed": (0.03, 0.15), "hitfreeze": (0.001, 0.5),
    "hitstopms": (10.0, 80.0), "duration": (0.001, 10.0), "scale": (0.001, 2.5),
}


@dataclass(frozen=True)
class AuditFinding:
    rule: str
    file_path: str
    node_path: str
    observed_value: str
    expected: str
    message: str


@dataclass(frozen=True)
class AuditReport:
    passed: bool
    scanned_files: int
    findings: list[AuditFinding]


def _try_float(raw: str) -> float | None:
    try:
        return float(raw.strip())
    except (ValueError, AttributeError):
        return None


def _to_finite_float(val: object) -> float | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val) if math.isfinite(val) else None
    if isinstance(val, str):
        num = _try_float(val)
        return num if num is not None and math.isfinite(num) else None
    return None


def _decode_xml_bytes(raw: bytes) -> str:
    collapsed = raw.replace(b"\x00", b"").upper()
    if b"<!DOCTYPE" in collapsed or b"<!ENTITY" in collapsed:
        raise ValueError("DTD/ENTITY declarations are forbidden (XXE defense)")
    text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8-sig")
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValueError("DTD/ENTITY declarations are forbidden (XXE defense)")
    return text


def _parse_xml_root(raw: bytes) -> ET.Element:
    return ET.fromstring(XML_DECL_RE.sub("", _decode_xml_bytes(raw), count=1).lstrip())


def _extract_leaf_value(elem: ET.Element) -> str | None:
    if "value" in elem.attrib:
        return elem.attrib["value"]
    if len(elem) == 0 and elem.text and elem.text.strip():
        return elem.text.strip()
    return None


def _collect_xml_values(
    elem: ET.Element, node_path: str, values: dict[str, tuple[str, str]], containers: set[str]
) -> None:
    low_tag = elem.tag.lower()
    if low_tag in CANCEL_CONTAINERS:
        containers.add(node_path)
    for attr_name, attr_val in elem.attrib.items():
        if attr_name.lower() not in IGNORED_ATTRS:
            values[f"{node_path}/@{attr_name}"] = (attr_name.lower(), attr_val)
    leaf = _extract_leaf_value(elem)
    if leaf is not None:
        values[node_path] = (low_tag, leaf)
    counts: dict[str, int] = {}
    for child in elem:
        idx = counts.get(child.tag, 0)
        counts[child.tag] = idx + 1
        nid = next((v.strip() for k, v in child.attrib.items() if k.lower() in ID_KEYS and v.strip()), "")
        seg = f"{child.tag}[id={nid}]" if nid else f"{child.tag}[{idx}]"
        _collect_xml_values(child, f"{node_path}/{seg}", values, containers)


def _check_min_gt_zero(rule: str, fp: str, path: str, raw: str, base: str | None, msg: str) -> AuditFinding | None:
    num = _to_finite_float(raw)
    if num is None or num <= 0.0:
        return AuditFinding(rule, fp, path, raw, "> 0", msg)
    base_num = _to_finite_float(base) if base is not None else None
    if base_num is not None and num < base_num - EPS:
        return AuditFinding(rule, fp, path, raw, base or "", f"{msg} (reduced below stock)")
    return None


def _check_max_bound(rule: str, fp: str, path: str, raw: str, limit: float, base: str | None, msg: str) -> AuditFinding | None:
    num = _to_finite_float(raw)
    if num is None or num <= 0.0 or num > limit + EPS:
        return AuditFinding(rule, fp, path, raw, f"(0, {limit}]", msg)
    base_num = _to_finite_float(base) if base is not None else None
    if base_num is not None and num > base_num + EPS:
        return AuditFinding(rule, fp, path, raw, base or "", f"{msg} (increased above stock)")
    return None


class XmlCheatAuditor:
    """Read-only XML action/skill/drop-rule semantic auditor."""

    def audit_bytes(self, file_path: str, raw: bytes, baseline_xml: bytes | None = None) -> list[AuditFinding]:
        name_low = Path(file_path).name.lower()
        try:
            root = _parse_xml_root(raw)
        except (ET.ParseError, UnicodeDecodeError, ValueError) as exc:
            rule = CHEAT_DROP_RULE_TAMPER if name_low == "dropruleinfos.xml" else CHEAT_SPEED_OR_CANCEL_TAMPER
            return [AuditFinding(rule, file_path, "<xml>", "<invalid>", "<valid_xml>", str(exc))]
        if name_low == "dropruleinfos.xml":
            return self._audit_drop_rule(file_path, root)
        findings: list[AuditFinding] = []
        if "actioncommandlist" in name_low or "overridecommandlist" in name_low:
            for idx, item in enumerate(root.findall(".//ActionList/item")):
                val = item.attrib.get("value", "").strip()
                if not STOCK_ACTION_RES_RE.fullmatch(val):
                    findings.append(AuditFinding(CHEAT_SPEED_OR_CANCEL_TAMPER, file_path, f"/{root.tag}/ActionList/item[{idx}]/@value", val or "<empty>", "/Database/Action/*.xml", "non-stock action command entry"))
        self._audit_combat_tree(file_path, root, baseline_xml, findings)
        return findings

    def _audit_drop_rule(self, fp: str, root: ET.Element) -> list[AuditFinding]:
        findings: list[AuditFinding] = []
        if root.find("./DropRuleInfos") is not None:
            findings.append(AuditFinding(CHEAT_DROP_RULE_TAMPER, fp, f"/{root.tag}/DropRuleInfos", "DropRuleInfos", "ItemDropRuleInfos", "unexpected DropRuleInfos tag"))
        container = root.find("./ItemDropRuleInfos")
        if container is None:
            findings.append(AuditFinding(CHEAT_DROP_RULE_TAMPER, fp, f"/{root.tag}", "<missing>", "ItemDropRuleInfos", "missing ItemDropRuleInfos"))
            return findings
        for idx, child in enumerate(container):
            path = f"/{root.tag}/ItemDropRuleInfos/{child.tag}[{idx}]"
            if child.tag == "item" and len(child) == 0:
                val = child.attrib.get("value", "")
                if not STOCK_DROP_RES_RE.fullmatch(val):
                    findings.append(AuditFinding(CHEAT_DROP_RULE_TAMPER, fp, path, val or "<empty>", "<stock_drop_resource>", "unauthorized drop rule path"))
                continue
            self._audit_drop_node(fp, child, path, findings)
        return findings

    def _audit_drop_node(self, fp: str, elem: ET.Element, path: str, findings: list[AuditFinding]) -> None:
        tag_low = elem.tag.lower()
        if tag_low in DROP_FORBIDDEN_TAGS:
            findings.append(AuditFinding(CHEAT_DROP_RULE_TAMPER, fp, path, elem.tag, "<absent>", "injected drop node"))
        for attr_k, attr_v in elem.attrib.items():
            self._check_drop_kv(fp, f"{path}/@{attr_k}", attr_k.lower(), attr_v, findings)
        leaf = _extract_leaf_value(elem)
        if leaf is not None:
            self._check_drop_kv(fp, path, tag_low, leaf, findings)
        for idx, child in enumerate(elem):
            self._audit_drop_node(fp, child, f"{path}/{child.tag}[{idx}]", findings)

    def _check_drop_kv(self, fp: str, path: str, key: str, val: str, findings: list[AuditFinding]) -> None:
        if key in DROP_RATE_KEYS:
            num = _to_finite_float(val)
            if num is None or num > 1.0 + EPS:
                findings.append(AuditFinding(CHEAT_DROP_RULE_TAMPER, fp, path, val, "<= 1.0", "illegal drop rate boost"))
            return
        if key in DROP_GUARANTEE_KEYS and val.strip().lower() in ("1", "true", "yes"):
            findings.append(AuditFinding(CHEAT_DROP_RULE_TAMPER, fp, path, val, "false", "guaranteed drop tamper"))

    def _audit_combat_tree(self, fp: str, root: ET.Element, baseline_xml: bytes | None, findings: list[AuditFinding]) -> None:
        values: dict[str, tuple[str, str]] = {}
        containers: set[str] = set()
        _collect_xml_values(root, f"/{root.tag}", values, containers)
        base_vals: dict[str, tuple[str, str]] = {}
        base_ctrs: set[str] = set()
        if baseline_xml is not None:
            base_root = _parse_xml_root(baseline_xml)
            _collect_xml_values(base_root, f"/{base_root.tag}", base_vals, base_ctrs)
            for path in sorted(containers - base_ctrs):
                findings.append(AuditFinding(CHEAT_SPEED_OR_CANCEL_TAMPER, fp, path, "<injected>", "<absent>", "non-stock cancel chain injected"))
        for path, (key, raw_val) in sorted(values.items()):
            hit = self._check_combat_field(fp, path, key, raw_val, base_vals[path][1] if path in base_vals else None)
            if hit is not None:
                findings.append(hit)

    def _check_combat_field(self, fp: str, path: str, key: str, val: str, base: str | None) -> AuditFinding | None:
        if key in COOLTIME_KEYS:
            return _check_min_gt_zero(CHEAT_COOLTIME_ZERO, fp, path, val, base, "skill cooltime zeroed")
        if key in SPEED_KEYS:
            return _check_max_bound(CHEAT_SPEED_OR_CANCEL_TAMPER, fp, path, val, SPEED_MAX, base, "speed multiplier out of bounds")
        if key in CANCEL_KEYS:
            return _check_min_gt_zero(CHEAT_SPEED_OR_CANCEL_TAMPER, fp, path, val, base, "cancel/hitfreeze zeroed")
        if key in DAMAGE_KEYS:
            return _check_max_bound(CHEAT_DAMAGE_OR_MP_TAMPER, fp, path, val, DAMAGE_RATE_MAX, base, "damage multiplier inflated")
        if key in MP_KEYS:
            return _check_min_gt_zero(CHEAT_DAMAGE_OR_MP_TAMPER, fp, path, val, base, "MP cost zeroed")
        return None


def _match_long_bracket(src: str, pos: int) -> int:
    if pos >= len(src) or src[pos] != "[":
        return -1
    idx = pos + 1
    while idx < len(src) and src[idx] == "=":
        idx += 1
    return (idx - pos - 1) if idx < len(src) and src[idx] == "[" else -1


def _skip_quoted(src: str, pos: int, out: list[str], mask: bool) -> int:
    quote, idx = src[pos], pos + 1
    out.append(quote)
    while idx < len(src):
        ch = src[idx]
        if ch == "\\" and idx + 1 < len(src):
            out.append("" if mask else src[idx : idx + 2])
            idx += 2
            continue
        if ch == quote:
            out.append(quote)
            return idx + 1
        out.append("" if mask else ch)
        idx += 1
    return idx


def _skip_long_bracket(src: str, pos: int, level: int, out: list[str], keep: bool) -> int:
    close = "]" + ("=" * level) + "]"
    end = src.find(close, pos + level + 2)
    stop = len(src) if end == -1 else end + len(close)
    seg = src[pos:stop]
    out.append(seg if keep else "\n" * seg.count("\n"))
    return stop


def _skip_lua_comment(src: str, pos: int, out: list[str]) -> int:
    lvl = _match_long_bracket(src, pos + 2)
    if lvl >= 0:
        return _skip_long_bracket(src, pos + 2, lvl, out, keep=False)
    nl = src.find("\n", pos + 2)
    return len(src) if nl == -1 else nl


def strip_lua_comments(source: str, mask_strings: bool = False) -> str:
    """Strip Lua -- and --[[...]] comments while respecting string literals."""
    out: list[str] = []
    idx, total = 0, len(source)
    while idx < total:
        ch = source[idx]
        if ch in ("'", '"'):
            idx = _skip_quoted(source, idx, out, mask_strings)
            continue
        if ch == "-" and idx + 1 < total and source[idx + 1] == "-":
            idx = _skip_lua_comment(source, idx, out)
            continue
        lvl = _match_long_bracket(source, idx)
        if lvl >= 0:
            idx = _skip_long_bracket(source, idx, lvl, out, keep=not mask_strings)
            continue
        out.append(ch)
        idx += 1
    return "".join(out)


def _extract_lua_functions(cleaned: str, masked: str) -> dict[str, str]:
    funcs: dict[str, str] = {}
    c_lines, m_lines = cleaned.splitlines(), masked.splitlines()
    idx, total = 0, len(c_lines)
    while idx < total:
        match = LUA_FUNC_HEAD_RE.match(m_lines[idx])
        if not match:
            idx += 1
            continue
        name = match.group(1)
        tail_m, tail_c = m_lines[idx][match.end() :], c_lines[idx][match.end() :]
        depth = 1 + sum(1 if w in LUA_OPEN_WORDS else -1 for w in LUA_WORD_RE.findall(tail_m))
        body = [re.sub(r"\bend\s*$", "", tail_c).strip()] if tail_c.strip() else []
        idx += 1
        while idx < total and depth > 0:
            depth += sum(1 if w in LUA_OPEN_WORDS else -1 for w in LUA_WORD_RE.findall(m_lines[idx]))
            if depth > 0:
                body.append(c_lines[idx])
            idx += 1
        funcs[name] = "\n".join(body)
    return funcs


def _first_lua_statement(body: str) -> str:
    for line in body.splitlines():
        for stmt in line.split(";"):
            if stmt.strip():
                return stmt.strip()
    return ""


class LuaFormulaAuditor:
    """Read-only Lua formula & combat-feel semantic auditor."""

    def audit_text(self, file_path: str, source: str) -> list[AuditFinding]:
        findings: list[AuditFinding] = []
        cleaned, masked = strip_lua_comments(source, False), strip_lua_comments(source, True)
        for match in LUA_DANGEROUS_CALL_RE.finditer(masked):
            tok = match.group(0).strip()
            findings.append(AuditFinding(CHEAT_LUA_DYNAMIC_INJECTION, file_path, f"<lua:{tok}>", tok, "<forbidden_api>", f"dangerous Lua API: {tok}"))
        funcs, name_low = _extract_lua_functions(cleaned, masked), Path(file_path).name.lower()
        for req in LUA_REQUIRED_FUNCS.get(name_low, ()):
            if req not in funcs:
                findings.append(AuditFinding(CHEAT_LUA_FORMULA_SHORTCIRCUIT, file_path, f"function:{req}", "<missing>", req, f"required function {req} missing"))
        for fname, body in funcs.items():
            if fname in LUA_GUARDED_FUNCS:
                self._check_shortcircuit(file_path, fname, body, findings)
            elif fname == "GetIncreaseLightEnhanceSuccessRate":
                self._check_light_rate(file_path, fname, body, findings)
        self._audit_combat_feel_lua(file_path, name_low, funcs, findings)
        return findings

    def _check_light_rate(self, fp: str, fname: str, body: str, findings: list[AuditFinding]) -> None:
        first = _first_lua_statement(body)
        val = _to_finite_float(first[7:]) if first.startswith("return ") else None
        if val is not None and val > 0.0:
            findings.append(AuditFinding(CHEAT_LUA_FORMULA_SHORTCIRCUIT, fp, f"function:{fname}", first, "return 0", "light enhance rate boosted"))

    def _check_shortcircuit(self, fp: str, fname: str, body: str, findings: list[AuditFinding]) -> None:
        first = _first_lua_statement(body)
        if not first:
            findings.append(AuditFinding(CHEAT_LUA_FORMULA_SHORTCIRCUIT, fp, f"function:{fname}", "<empty>", "<formula_body>", f"empty body in {fname}"))
            return
        uncond = re.match(r"^if\s+true\s+then\s+(return\b.*)$", first)
        target = uncond.group(1).strip() if uncond else first
        if target == "return" or (target.startswith("return ") and LUA_CONST_EXPR_RE.fullmatch(target[7:].strip())):
            findings.append(AuditFinding(CHEAT_LUA_FORMULA_SHORTCIRCUIT, fp, f"function:{fname}", target, "<non_constant_formula>", f"constant short-circuit in {fname}"))

    def _audit_combat_feel_lua(self, fp: str, name_low: str, funcs: dict[str, str], findings: list[AuditFinding]) -> None:
        if name_low == "combat-feel-hit-freeze.lua":
            self._require_guards(fp, "HitFreezeForProjectile_OnUpdate", funcs, ("rawSpeed <= 0", "duration <= 0", "math.max", "math.min", "PassedTime"), findings)
        elif name_low == "p9-hit-response.lua":
            self._require_guards(fp, "Impact.confirmed", funcs, ("hold[tier]", "isLocallyVisible", "gate[target]", "presentationHold"), findings)

    def _require_guards(self, fp: str, fname: str, funcs: dict[str, str], tokens: tuple[str, ...], findings: list[AuditFinding]) -> None:
        body = funcs.get(fname)
        if body is None:
            findings.append(AuditFinding(CHEAT_LUA_FORMULA_SHORTCIRCUIT, fp, f"function:{fname}", "<missing>", fname, f"guard function {fname} missing"))
            return
        first = _first_lua_statement(body)
        if first == "return" or first.startswith("return "):
            findings.append(AuditFinding(CHEAT_LUA_FORMULA_SHORTCIRCUIT, fp, f"function:{fname}", first, "<guard_branches>", f"guard function {fname} short-circuited"))
            return
        for tok in tokens:
            if tok not in body:
                findings.append(AuditFinding(CHEAT_LUA_FORMULA_SHORTCIRCUIT, fp, f"function:{fname}", f"<missing:{tok}>", tok, f"guard branch '{tok}' removed"))


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"non-standard JSON numeric constant forbidden: {token}")


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, val in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key forbidden: {key}")
        result[key] = val
    return result


class JsonRulesAuditor:
    """Read-only strict JSON syntax & combat-feel numeric bounds auditor."""

    def audit_text(self, file_path: str, raw_text: str) -> list[AuditFinding]:
        try:
            data = json.loads(raw_text, parse_constant=_reject_json_constant, object_pairs_hook=_reject_duplicate_keys)
        except (json.JSONDecodeError, ValueError) as exc:
            return [AuditFinding(CHEAT_JSON_BOUNDS_VIOLATION, file_path, "<json>", "<invalid>", "<strict_json>", str(exc))]
        if not isinstance(data, dict):
            return [AuditFinding(CHEAT_JSON_BOUNDS_VIOLATION, file_path, "<json>", type(data).__name__, "object", "JSON root must be an object")]
        findings: list[AuditFinding] = []
        dispatch = {
            "combat-feel-rules.json": self._audit_combat_feel_rules,
            "p6-combat-feel-rules.json": self._audit_p6_rules,
            "p9-combat-impact-matrix.json": self._audit_p9_matrix,
            "turbo_manifest.json": self._audit_turbo_manifest,
        }
        handler = dispatch.get(Path(file_path).name.lower())
        if handler is not None:
            handler(file_path, data, findings)
        else:
            self._audit_generic_json(file_path, data, "", findings)
        return findings

    def _check_bound(self, fp: str, path: str, raw_val: object, low: float, high: float, findings: list[AuditFinding]) -> float | None:
        num = _to_finite_float(raw_val)
        if num is None or not (low - EPS <= num <= high + EPS):
            findings.append(AuditFinding(CHEAT_JSON_BOUNDS_VIOLATION, fp, path, str(raw_val), f"[{low}, {high}]", f"{path} outside safe bounds"))
            return None
        return num

    def _audit_duration_caps(self, fp: str, caps: object, findings: list[AuditFinding]) -> None:
        if not isinstance(caps, list):
            return
        for idx, pair in enumerate(caps):
            if not (isinstance(pair, list) and len(pair) == 2):
                continue
            t_val = self._check_bound(fp, f"freeze.durationCaps[{idx}][0]", pair[0], 0.02, 10.0, findings)
            c_val = self._check_bound(fp, f"freeze.durationCaps[{idx}][1]", pair[1], 0.015, 0.090, findings)
            if t_val is not None and c_val is not None and c_val > t_val + EPS:
                findings.append(AuditFinding(CHEAT_JSON_BOUNDS_VIOLATION, fp, f"freeze.durationCaps[{idx}]", str(pair), "cap <= threshold", "cap exceeds threshold"))

    def _audit_combat_feel_rules(self, fp: str, data: dict[str, object], findings: list[AuditFinding]) -> None:
        freeze = data.get("freeze")
        if not isinstance(freeze, dict):
            findings.append(AuditFinding(CHEAT_JSON_BOUNDS_VIOLATION, fp, "freeze", "<missing>", "object", "missing freeze section"))
            return
        self._check_bound(fp, "freeze.minimumPlaySpeed", freeze.get("minimumPlaySpeed"), 0.03, 0.15, findings)
        self._check_bound(fp, "freeze.maxRetriggerCooldownSeconds", freeze.get("maxRetriggerCooldownSeconds"), 0.02, 0.10, findings)
        self._audit_duration_caps(fp, freeze.get("durationCaps"), findings)
        cancels = data.get("cancel")
        if not isinstance(cancels, list):
            return
        for idx, item in enumerate(cancels):
            if not isinstance(item, dict):
                continue
            old_s, new_s = _to_finite_float(item.get("oldSeconds")), _to_finite_float(item.get("newSeconds"))
            if old_s is None or new_s is None or new_s <= 0 or new_s >= old_s or (old_s - new_s) > 0.05 + EPS:
                findings.append(AuditFinding(CHEAT_JSON_BOUNDS_VIOLATION, fp, f"cancel[{idx}].newSeconds", str(item.get("newSeconds")), "advance <= 0.05s", "cancel advance exceeds envelope"))

    def _audit_p6_rules(self, fp: str, data: dict[str, object], findings: list[AuditFinding]) -> None:
        self._check_bound(fp, "tailGuardSeconds", data.get("tailGuardSeconds"), 0.06, 0.50, findings)
        self._check_bound(fp, "earliestFraction", data.get("earliestFraction"), 0.55, 0.90, findings)
        self._check_bound(fp, "heavyPerHitPercent", data.get("heavyPerHitPercent"), 1.0, 1000.0, findings)
        tiers = data.get("cancelAdvanceByTierSeconds")
        if isinstance(tiers, dict):
            for tier, val in tiers.items():
                self._check_bound(fp, f"cancelAdvanceByTierSeconds.{tier}", val, 0.010, 0.045, findings)

    def _audit_p9_matrix(self, fp: str, data: dict[str, object], findings: list[AuditFinding]) -> None:
        self._check_bound(fp, "decay", data.get("decay"), 0.5, 10.0, findings)
        self._check_bound(fp, "lateralRatio", data.get("lateralRatio"), 0.01, 1.0, findings)
        self._check_bound(fp, "minimumGapMs", data.get("minimumGapMs"), 50.0, 500.0, findings)
        layers = data.get("layers")
        if not isinstance(layers, dict):
            findings.append(AuditFinding(CHEAT_JSON_BOUNDS_VIOLATION, fp, "layers", "<missing>", "object", "missing layers"))
            return
        for tier, row in layers.items():
            if not isinstance(row, dict):
                continue
            self._check_bound(fp, f"layers.{tier}.hitStopMs", row.get("hitStopMs"), 10.0, 80.0, findings)
            self._check_bound(fp, f"layers.{tier}.shakeMs", row.get("shakeMs"), 1.0, 500.0, findings)
            self._check_bound(fp, f"layers.{tier}.amplitude", row.get("amplitude"), 0.001, 1.0, findings)
            self._check_bound(fp, f"layers.{tier}.gain", row.get("gain"), 0.5, 3.0, findings)

    def _audit_turbo_manifest(self, fp: str, data: dict[str, object], findings: list[AuditFinding]) -> None:
        self._check_bound(fp, "ratio_percent", data.get("ratio_percent"), 0.01, 100.0, findings)
        orig, turbo = _to_finite_float(data.get("original_bytes")), _to_finite_float(data.get("turbo_bytes"))
        if orig is None or turbo is None or not (0 < turbo <= orig):
            findings.append(AuditFinding(CHEAT_JSON_BOUNDS_VIOLATION, fp, "turbo_bytes", str(data.get("turbo_bytes")), f"(0, {orig}]", "turbo_bytes out of bounds"))

    def _audit_generic_json(self, fp: str, node: object, prefix: str, findings: list[AuditFinding]) -> None:
        if isinstance(node, dict):
            for key, val in node.items():
                path = f"{prefix}.{key}" if prefix else key
                if key.lower() in JSON_GENERIC_BOUNDS and not isinstance(val, (dict, list)):
                    lo, hi = JSON_GENERIC_BOUNDS[key.lower()]
                    self._check_bound(fp, path, val, lo, hi, findings)
                else:
                    self._audit_generic_json(fp, val, path, findings)
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                self._audit_generic_json(fp, item, f"{prefix}[{idx}]", findings)


class SbfBinaryAuditor:
    """Read-only SBF4 magic header, structural length, and SHA-256 tamper auditor."""

    def audit_bytes(self, file_path: str, raw: bytes, expected_sha256: str | None = None, require_hash: bool = False) -> list[AuditFinding]:
        findings: list[AuditFinding] = []
        if len(raw) < SBF4_MIN_SIZE:
            findings.append(AuditFinding(CHEAT_SBF_TAMPER, file_path, "<header:size>", str(len(raw)), f">= {SBF4_MIN_SIZE}", "SBF4 truncated"))
        if len(raw) >= 4:
            magic = struct.unpack_from("<I", raw, 0)[0]
            if magic != SBF4_MAGIC:
                findings.append(AuditFinding(CHEAT_SBF_TAMPER, file_path, "<header:magic>", f"0x{magic:08X}", f"0x{SBF4_MAGIC:08X}", "invalid SBF4 magic"))
        actual_sha = hashlib.sha256(raw).hexdigest()
        if expected_sha256 is not None and actual_sha != expected_sha256.strip().lower():
            findings.append(AuditFinding(CHEAT_SBF_TAMPER, file_path, "<body:sha256>", actual_sha, expected_sha256.strip().lower(), "SBF4 SHA-256 mismatch"))
        elif expected_sha256 is None and require_hash:
            findings.append(AuditFinding(CHEAT_SBF_TAMPER, file_path, "<manifest:sha256>", actual_sha, "<registered_sha256>", "unregistered SBF4 binary"))
        return findings


class OverlaySemanticAuditEngine:
    """Unified read-only semantic audit orchestrator for XML, Lua, JSON, and SBF4 overlay assets."""

    def __init__(self) -> None:
        self.xml_auditor = XmlCheatAuditor()
        self.lua_auditor = LuaFormulaAuditor()
        self.json_auditor = JsonRulesAuditor()
        self.sbf_auditor = SbfBinaryAuditor()

    def audit_file(
        self, path: Path, display_path: str | None = None,
        baseline_xml: bytes | None = None, expected_sbf_sha256: str | None = None, require_sbf_hash: bool = False,
    ) -> list[AuditFinding]:
        label, suffix, raw = display_path or path.as_posix(), path.suffix.lower(), path.read_bytes()
        if suffix == ".xml":
            return self.xml_auditor.audit_bytes(label, raw, baseline_xml=baseline_xml)
        if suffix == ".lua":
            return self.lua_auditor.audit_text(label, raw.decode("utf-8-sig"))
        if suffix == ".json":
            return self.json_auditor.audit_text(label, raw.decode("utf-8-sig"))
        if suffix == ".sbf":
            return self.sbf_auditor.audit_bytes(label, raw, expected_sbf_sha256, require_sbf_hash)
        return []

    def audit_paths(self, root: Path, rel_paths: list[str], sbf_hashes: dict[str, str] | None = None) -> AuditReport:
        findings: list[AuditFinding] = []
        scanned, hash_map = 0, sbf_hashes or {}
        for rel in rel_paths:
            full = root / rel
            if not full.is_file():
                continue
            scanned += 1
            findings.extend(self.audit_file(full, display_path=rel, expected_sbf_sha256=hash_map.get(rel)))
        return AuditReport(passed=len(findings) == 0, scanned_files=scanned, findings=findings)

    def audit_repo_overlays(self, repo_root: Path, sbf_hashes: dict[str, str] | None = None) -> AuditReport:
        targets: list[str] = []
        scan_dirs = (
            repo_root / "Resource" / "Common" / "Script" / "Formula",
            repo_root / "config",
            repo_root / "kritika_test" / "fast_overlay",
            repo_root / "kritika_test" / "fast_overlay_turbo",
        )
        exts = {".xml", ".lua", ".json", ".sbf"}
        for directory in scan_dirs:
            if not directory.is_dir():
                continue
            for item in sorted(directory.rglob("*")):
                if item.is_file() and item.suffix.lower() in exts:
                    targets.append(item.relative_to(repo_root).as_posix())
        return self.audit_paths(repo_root, targets, sbf_hashes=sbf_hashes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Overlay XML/Lua/JSON/SBF4 semantic static audit engine.")
    parser.add_argument("--repo-root", type=Path, default=Path("."), help="Repository root to audit.")
    args = parser.parse_args(argv)
    report = OverlaySemanticAuditEngine().audit_repo_overlays(args.repo_root.resolve())
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
