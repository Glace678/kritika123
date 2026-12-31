#!/usr/bin/env python3
# 【模块职责】提供只读启动前与 CI 覆盖层完整性核验 CLI，输出 l189.overlay_integrity.v1 结构化 JSON 取证报告。
# 【上游入口与下游输出】供启动器预检与 CI 调用；读取 --root、overlay.sha256 与备份账本，输出 stdout 或 --json-out 及退出码 0/2/3/4/5。
# 【线程模型与不变量】单进程纯只读遍历，绝不向 --root 写入或跟随符号链接；所有违规按统一阻断码聚合，不遇错早停。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改规则后须运行 tools/client_security_lab 全部 20+ 组对抗单测与仓库根只读实测。
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import re
import struct
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "l189.overlay_integrity.v1"
SBF4_MAGIC = 0x000FE126
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
MANIFEST_LINE_RE = re.compile(r"^([0-9a-f]{64})  (.+)$")
ALLOWED_TREES = ("kritika_test/", "Resource/")
RESERVED_WIN = frozenset({"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)})
UNICODE_TRICKS = frozenset("\u200b\u200c\u200d\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff\uff0f\uff3c")
SHADOW_EXTS = frozenset({".xml", ".lua", ".sbf", ".sbf4", ".json", ".ps1", ".cmd", ".dll", ".asi", ".dat"})
BENIGN_INSTALLED = frozenset({"kritika_test/option.xml", "kritika_test/jfzr.exe", "kritika_test/kritikalauncher.exe"})
LOCAL_SYSCONFIG_RE = re.compile(r"^kritika_test/systemconfig\.local-[0-9a-f]{32}\.xml$", re.IGNORECASE)
RESOURCE_PREFIXES = ("../Resource/", "resource/", "fast_overlay", "fast_overlay_turbo", "fast_overlay_p4")
LUA_SANDBOX_RULES = (
    (re.compile(r"\b(?:os\s*\.\s*(?:execute|remove|rename|exit|getenv)|io\s*\.\s*(?:popen|open|lines))\b"), "os/io escape"),
    (re.compile(r"\b(?:loadfile|dofile|loadstring|package\s*\.\s*loadlib|ffi\s*\.\s*load)\b"), "dynamic loader"),
    (re.compile(r"\bdebug\s*\.\s*(?:getupvalue|setupvalue|sethook|setlocal|getregistry|setfenv)\b"), "debug hook"),
    (re.compile(r"\brequire\s*\(\s*['\"](?:os|io|ffi|debug|package)['\"]\s*\)"), "forbidden require"),
)
LUA_ENV_HIJACK_RE = re.compile(r"\b(?:setfenv|rawset\s*\(\s*_G|_G\s*\[)")
XML_NUMERIC_RULES = {
    "timestepinverse": ("XML_PHYSX_TIMESTEP_CHEAT", "Physx/timestepinverse", 20.0, 360.0),
    "interation": ("XML_PHYSX_TIMESTEP_CHEAT", "Physx/interation", 1.0, 64.0),
    "attackspeed": ("XML_COMBAT_STAT_OUT_OF_BOUNDS", "AttackSpeed", 0.05, 5.0),
    "movespeed": ("XML_COMBAT_STAT_OUT_OF_BOUNDS", "MoveSpeed", 0.05, 5.0),
    "damagerate": ("XML_COMBAT_STAT_OUT_OF_BOUNDS", "DamageRate", 0.0, 10.0),
    "droprate": ("XML_COMBAT_STAT_OUT_OF_BOUNDS", "DropRate", 0.0, 10.0),
    "criticalrate": ("XML_COMBAT_STAT_OUT_OF_BOUNDS", "CriticalRate", 0.0, 1.0),
    "cooldown": ("XML_COMBAT_STAT_OUT_OF_BOUNDS", "Cooldown", 0.0, 36000.0),
    "cooltime": ("XML_COMBAT_STAT_OUT_OF_BOUNDS", "CoolTime", 0.0, 36000.0),
}
FORBIDDEN_BOOLS = frozenset({"godmode", "invincible", "nocooldown", "onehitkill"})
HW_MATRIX_BOUNDS = {
    "foreground": (15, 360), "background": (5, 240), "cacheMiB": (32, 4096), "warmupMiB": (0, 4096),
    "mipDrop": (0, 4), "faceBudget": (0.0, 2.0), "particleFillBudget": (0.0, 2.0),
}


@dataclasses.dataclass
class AuditCollector:
    missing: list[str] = dataclasses.field(default_factory=list)
    shadows: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    mismatches: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    bypasses: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    semantics: list[dict[str, Any]] = dataclasses.field(default_factory=list)

    def add_mismatch(self, path: str, exp: str | None, act: str | None, code: str, sev: str = "high") -> None:
        self.mismatches.append({"path": path, "expected_sha256": exp, "actual_sha256": act, "severity": sev, "code": code})

    def add_bypass(self, path: str, code: str, detail: str) -> None:
        self.bypasses.append({"path": path, "code": code, "severity": "high", "detail": detail})

    def add_shadow(self, path: str, scope: str, code: str = "UNLISTED_SHADOW_FILE") -> None:
        self.shadows.append({"path": path, "scope": scope, "severity": "high", "code": code})

    def add_semantic(self, path: str, rule_id: str, loc: str, obs: Any, bound: str, detail: str) -> None:
        self.semantics.append(
            {"path": path, "rule_id": rule_id, "severity": "high", "location": loc, "observed": obs, "expected_bound": bound, "detail": detail}
        )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def decode_text(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def scope_for_path(rel: str) -> str:
    if rel.startswith("kritika_test/fast_overlay/"):
        return "fast_overlay"
    if rel.startswith("kritika_test/fast_overlay_turbo/"):
        return "fast_overlay_turbo"
    return "resource" if rel.startswith("Resource/") else "kritika_test"


def validate_rel_path(rel: str, state: AuditCollector) -> bool:
    if not rel or any(ord(ch) < 0x20 for ch in rel):
        state.add_bypass(rel, "PATH_CONTROL_OR_RESERVED", "Empty path or ASCII control character.")
        return False
    if any(ch in UNICODE_TRICKS for ch in rel):
        state.add_bypass(rel, "PATH_UNICODE_TRICK", "Invisible, bidi, or fullwidth path character.")
        return False
    if "\\" in rel:
        state.add_bypass(rel, "PATH_BACKSLASH_SEPARATOR", "Backslash separator is forbidden.")
        return False
    if rel.startswith("/") or ":" in rel:
        state.add_bypass(rel, "PATH_ABSOLUTE_OR_DRIVE", "Absolute path, drive prefix, or ADS colon.")
        return False
    if not rel.startswith(ALLOWED_TREES):
        state.add_bypass(rel, "PATH_OUTSIDE_ALLOWED_TREES", "Path outside kritika_test/ and Resource/.")
        return False
    for part in rel.split("/"):
        if part in ("", ".", ".."):
            state.add_bypass(rel, "PATH_TRAVERSAL", f"Forbidden path segment {part!r}.")
            return False
        if part.rstrip(" .").split(".", 1)[0].upper() in RESERVED_WIN or part.endswith((" ", ".")):
            state.add_bypass(rel, "PATH_CONTROL_OR_RESERVED", f"Reserved or trailing-dot/space component {part!r}.")
            return False
    return True


def has_symlink(root: Path, rel: str) -> bool:
    cursor = root
    for part in rel.split("/"):
        cursor = cursor / part
        if cursor.is_symlink():
            return True
    return False


def resolve_source(root: Path, rel: str, mode: str) -> Path:
    if mode == "repo" and rel == "kritika_test/systemconfig.xml":
        template = root / "tools/templates/systemconfig.xml"
        if template.is_file() and not template.is_symlink():
            return template
    return root / rel


def parse_and_verify_manifest(root: Path, manifest_path: Path, mode: str, state: AuditCollector) -> dict[str, str]:
    entries: dict[str, str] = {}
    seen_lower: dict[str, str] = {}
    if not manifest_path.is_file() or manifest_path.is_symlink():
        state.add_mismatch(manifest_path.name, None, None, "MANIFEST_MISSING", "critical")
        return entries
    non_empty = [ln for ln in manifest_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    if not non_empty:
        state.add_mismatch(manifest_path.name, None, None, "MANIFEST_EMPTY", "critical")
        return entries
    for idx, line in enumerate(non_empty, start=1):
        match = MANIFEST_LINE_RE.match(line)
        if not match:
            state.add_mismatch(f"{manifest_path.name}:L{idx}", None, None, "MANIFEST_FORMAT_ERROR")
            continue
        digest, rel = match.group(1), match.group(2)
        if not validate_rel_path(rel, state):
            continue
        if rel in entries:
            state.add_mismatch(rel, digest, entries[rel], "MANIFEST_DUPLICATE_ENTRY")
            continue
        lower = rel.lower()
        if lower in seen_lower:
            state.add_bypass(rel, "PATH_CASE_COLLISION", f"Case collision with {seen_lower[lower]}.")
            continue
        seen_lower[lower], entries[rel] = rel, digest
    for rel, expected_sha in entries.items():
        if has_symlink(root, rel):
            state.add_bypass(rel, "PATH_SYMLINK_BYPASS", "Symlink encountered on manifest path.")
            continue
        target = resolve_source(root, rel, mode)
        if not target.is_file():
            state.missing.append(rel)
            continue
        actual = sha256_file(target)
        if actual != expected_sha:
            state.add_mismatch(rel, expected_sha, actual, "HASH_MISMATCH")
    return entries


def verify_backup_journal(root: Path, journal_path: Path, state: AuditCollector) -> dict[str, str]:
    expected: dict[str, str] = {}
    label = journal_path.name
    if not journal_path.is_file() or journal_path.is_symlink():
        state.add_mismatch(label, None, None, "JOURNAL_MISSING")
        return expected
    try:
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state.add_mismatch(label, None, None, "JOURNAL_FORMAT_ERROR")
        return expected
    if not isinstance(journal, dict) or journal.get("version") not in (1, 2):
        state.add_mismatch(label, None, None, "JOURNAL_UNSUPPORTED_VERSION")
        return expected
    jstate, files = journal.get("state"), journal.get("files")
    if jstate not in ("staged", "installed", "rolled-back") or not isinstance(files, list) or not files:
        code = "JOURNAL_INVALID_STATE" if jstate not in ("staged", "installed", "rolled-back") else "JOURNAL_EMPTY_FILES"
        state.add_mismatch(label, None, None, code)
        return expected
    parents: set[str] = set()
    for item in files:
        _verify_journal_item(root, label, jstate, item, expected, parents, state)
    if journal.get("version") == 2 and "createdDirectories" in journal:
        _check_created_dirs(journal.get("createdDirectories"), parents, state)
    return expected


def _check_created_dirs(created: Any, parents: set[str], state: AuditCollector) -> None:
    if not isinstance(created, list):
        state.add_bypass("createdDirectories", "JOURNAL_INVALID_DIRS", "createdDirectories must be a list.")
        return
    for parent in created:
        if not isinstance(parent, str) or parent not in parents:
            state.add_bypass(str(parent), "PATH_OUTSIDE_ALLOWED_TREES", "Directory is not an installed parent.")


def _verify_journal_item(
    root: Path, label: str, jstate: str, item: Any, expected: dict[str, str], parents: set[str], state: AuditCollector
) -> None:
    if not isinstance(item, dict):
        state.add_mismatch(label, None, None, "JOURNAL_INVALID_ENTRY")
        return
    rel, after, before = item.get("path"), item.get("after"), item.get("before")
    if not isinstance(rel, str) or not validate_rel_path(rel, state):
        return
    bad_before = before is not None and (not isinstance(before, str) or not HEX64_RE.match(before))
    if rel in expected or not isinstance(after, str) or not HEX64_RE.match(after) or bad_before:
        state.add_mismatch(rel, None, None, "JOURNAL_INVALID_ENTRY")
        return
    expected[rel] = after
    parts = rel.split("/")
    parents.update("/".join(parts[:i]) for i in range(1, len(parts)))
    if jstate not in ("staged", "installed"):
        return
    if has_symlink(root, rel):
        state.add_bypass(rel, "PATH_SYMLINK_BYPASS", "Symlink on backup-journal target.")
        return
    target = root / rel
    if not target.is_file():
        if rel not in state.missing:
            state.missing.append(rel)
        return
    actual = sha256_file(target)
    if actual != after:
        state.add_mismatch(rel, after, actual, "POST_INSTALL_TAMPER")


def is_ignored_runtime(rel: str, mode: str, strict: bool) -> bool:
    if rel.rsplit("/", 1)[-1] == ".gitkeep":
        return True
    if mode == "repo":
        return rel == "kritika_test/systemconfig.xml"
    lower = rel.lower()
    if lower in BENIGN_INSTALLED or LOCAL_SYSCONFIG_RE.match(rel) or lower.endswith((".log", ".apl")):
        return True
    if lower.startswith(("kritika_test/ser/", "kritika_test/overlay-backups/")):
        return True
    return lower.startswith("kritika_test/fast_overlay_p4/") and not strict


def scan_shadow_files(root: Path, known: set[str], mode: str, strict: bool, state: AuditCollector) -> list[str]:
    discovered: list[str] = []
    seen_lower: dict[str, str] = {p.lower(): p for p in known}
    for tree in ("kritika_test", "Resource"):
        base = root / tree
        if base.is_symlink():
            state.add_bypass(tree, "PATH_SYMLINK_BYPASS", f"Root directory {tree} is a symlink.")
            continue
        if base.is_dir():
            _walk_tree(root, base, known, seen_lower, mode, strict, discovered, state)
    return discovered


def _walk_tree(
    root: Path, base: Path, known: set[str], seen_lower: dict[str, str], mode: str, strict: bool, discovered: list[str], state: AuditCollector
) -> None:
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames.sort()
        filenames.sort()
        parent_rel = Path(dirpath).relative_to(root).as_posix()
        _prune_dirnames(dirpath, parent_rel, dirnames, mode, state)
        for fname in filenames:
            rel = f"{parent_rel}/{fname}"
            if (Path(dirpath) / fname).is_symlink():
                state.add_bypass(rel, "PATH_SYMLINK_BYPASS", "Symlink file inside overlay tree.")
                continue
            if not is_ignored_runtime(rel, mode, strict):
                discovered.append(rel)
                _check_shadow(rel, known, seen_lower, mode, strict, state)


def _prune_dirnames(dirpath: str, parent_rel: str, dirnames: list[str], mode: str, state: AuditCollector) -> None:
    for dname in list(dirnames):
        drel = f"{parent_rel}/{dname}"
        if (Path(dirpath) / dname).is_symlink():
            state.add_bypass(drel, "PATH_SYMLINK_BYPASS", "Symlink directory inside overlay tree.")
            dirnames.remove(dname)
            continue
        if mode != "repo" and drel.lower() in ("kritika_test/ser", "kritika_test/overlay-backups"):
            dirnames.remove(dname)


def _check_shadow(rel: str, known: set[str], seen_lower: dict[str, str], mode: str, strict: bool, state: AuditCollector) -> None:
    if rel in known:
        return
    lower = rel.lower()
    if lower in seen_lower and seen_lower[lower] != rel:
        state.add_bypass(rel, "PATH_CASE_COLLISION", f"Case-colliding shadow file for {seen_lower[lower]}.")
        return
    seen_lower[lower] = rel
    scope = scope_for_path(rel)
    if (
        mode == "repo" or strict or scope in ("fast_overlay", "fast_overlay_turbo")
        or rel.startswith(("Resource/Common/Script/Formula/", "kritika_test/profiles/"))
        or Path(rel).suffix.lower() in SHADOW_EXTS
    ):
        state.add_shadow(rel, scope)


def check_float_bound(rel: str, rule_id: str, loc: str, raw_val: str | None, lo: float, hi: float, state: AuditCollector) -> None:
    try:
        num = float((raw_val or "").strip())
    except ValueError:
        state.add_semantic(rel, rule_id, loc, raw_val, f"[{lo}, {hi}]", "Non-numeric value.")
        return
    if num != num or num < lo or num > hi:
        state.add_semantic(rel, rule_id, loc, num, f"[{lo}, {hi}]", f"Value {num} outside [{lo}, {hi}].")


def audit_xml(rel: str, raw: bytes, state: AuditCollector) -> None:
    text = decode_text(raw)
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        state.add_semantic(rel, "XML_DTD_FORBIDDEN", "xml:prolog", "DTD/ENTITY", "no DTD/ENTITY", "DTD/XXE is forbidden.")
        return
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        state.add_semantic(rel, "XML_PARSE_ERROR", f"line:{exc.position[0]}", str(exc), "well-formed XML", "XML parse error.")
        return
    lower = rel.lower()
    if lower.endswith("systemconfig.xml") or "systemconfig." in lower:
        _audit_systemconfig(rel, root, state)
    if lower.endswith("dropruleinfos.xml") and root.findall(".//ItemDropRuleInfos/*"):
        state.add_semantic(rel, "XML_DROPRULE_INJECTION", "ItemDropRuleInfos", len(root.findall(".//ItemDropRuleInfos/*")), "0", "Client drop rule injection.")
    for elem in root.iter():
        tag, val = elem.tag.lower(), elem.get("value")
        if lower.endswith("dblist.xml") and tag.endswith("path") and val:
            if ".." in val or "\\" in val or ":" in val or not val.strip().startswith("/Database/"):
                state.add_semantic(rel, "XML_DBLIST_PATH_HIJACK", elem.tag, val, "/Database/...", "DBList path escapes /Database/.")
        rule = XML_NUMERIC_RULES.get(tag)
        if rule is not None and val is not None:
            check_float_bound(rel, rule[0], rule[1], val, rule[2], rule[3], state)
        if tag in FORBIDDEN_BOOLS and (val or "").strip().lower() in ("true", "1", "yes"):
            state.add_semantic(rel, "XML_COMBAT_STAT_OUT_OF_BOUNDS", elem.tag, val, "false/0", "Forbidden combat cheat flag.")


def _audit_systemconfig(rel: str, root: ET.Element, state: AuditCollector) -> None:
    for node in root.findall("./resource/*"):
        val = (node.get("value") or "").strip()
        if "\\" in val or ":" in val or val.startswith("/") or "/../" in val or not val.startswith(RESOURCE_PREFIXES):
            state.add_semantic(rel, "XML_SYSTEMCONFIG_RESOURCE_HIJACK", f"resource/{node.tag}", val, "allowed prefix", "Suspicious resource mount.")
    for xpath in ("./publisher_tencent/serverip", "./gateway/ip"):
        node = root.find(xpath)
        host = (node.get("value") or "").strip().lower() if node is not None else ""
        if host and host not in ("127.0.0.1", "localhost", "::1"):
            state.add_semantic(rel, "XML_SYSTEMCONFIG_ENDPOINT_HIJACK", xpath, host, "127.0.0.1/localhost", "Non-loopback endpoint.")
    for xpath, lo, hi in (("./camera/fov", 30.0, 90.0), ("./camera/addCameraHeight", -5.0, 15.0)):
        node = root.find(xpath)
        if node is not None:
            check_float_bound(rel, "XML_CAMERA_FOV_OUT_OF_BOUNDS", xpath[2:], node.get("value"), lo, hi, state)


def audit_lua(rel: str, raw: bytes, state: AuditCollector) -> None:
    stripped = "\n".join(re.sub(r"--.*$", "", ln) for ln in decode_text(raw).splitlines())
    for pat, desc in LUA_SANDBOX_RULES:
        hit = pat.search(stripped)
        if hit:
            state.add_semantic(rel, "LUA_SANDBOX_ESCAPE", "lua:body", hit.group(0), "pure formula subset", f"Forbidden Lua call ({desc}).")
    env_hit = LUA_ENV_HIJACK_RE.search(stripped)
    if env_hit:
        state.add_semantic(rel, "LUA_GLOBAL_ENV_HIJACK", "lua:body", env_hit.group(0), "no _G/setfenv", "Global environment hijack.")
    name = rel.rsplit("/", 1)[-1].lower()
    if name == "enhance.lua":
        if "function GetEnhanceFee" not in stripped or "function SoloEnhanceChanceBasisPoints" not in stripped:
            state.add_semantic(rel, "LUA_FORMULA_TAMPER_ENHANCE", "Enhance.lua", "missing callback", "GetEnhanceFee & SoloEnhanceChanceBasisPoints", "Required callback removed.")
        if re.search(r"function\s+GetEnhanceFee\b[^e]*?\breturn\s+0\b", stripped, re.DOTALL):
            state.add_semantic(rel, "LUA_FORMULA_TAMPER_ENHANCE", "GetEnhanceFee", "return 0", "fee >= 12", "Zero-fee tamper.")
        if re.search(r"function\s+SoloEnhanceChanceBasisPoints\b[^e]*?\breturn\s+10000\b", stripped, re.DOTALL):
            state.add_semantic(rel, "LUA_FORMULA_TAMPER_ENHANCE", "SoloEnhanceChanceBasisPoints", "return 10000", "clamped formula", "Unconditional 100% chance tamper.")
    if name in ("getprice.lua", "getdisassemblefee.lua") and re.search(r"\b(?:math\.huge|-\s*\d{3,}|\d{7,})\b", stripped):
        state.add_semantic(rel, "LUA_FORMULA_TAMPER_PRICE", name, "extreme constant", "bounded economy", "Extreme economy constant.")


def audit_json(rel: str, raw: bytes, state: AuditCollector) -> None:
    try:
        data = json.loads(decode_text(raw))
    except ValueError as exc:
        state.add_semantic(rel, "JSON_PARSE_ERROR", "json:root", str(exc), "valid JSON", "Malformed JSON.")
        return
    if not isinstance(data, dict):
        state.add_semantic(rel, "JSON_PARSE_ERROR", "json:root", type(data).__name__, "dict", "Top-level JSON must be an object.")
        return
    name = rel.rsplit("/", 1)[-1].lower()
    if name == "turbo_manifest.json":
        _audit_turbo_json(rel, data, state)
    if name == "hardware-matrix.json":
        _audit_hw_matrix_json(rel, data, state)


def _audit_turbo_json(rel: str, data: dict[str, Any], state: AuditCollector) -> None:
    if not str(data.get("schema", "")).startswith("kritika-turbo-overlay."):
        state.add_semantic(rel, "JSON_TURBO_MANIFEST_INVALID", "schema", data.get("schema"), "kritika-turbo-overlay.*", "Unexpected schema.")
    for key in ("xml_files_processed", "original_bytes", "turbo_bytes"):
        val = data.get(key)
        if not isinstance(val, (int, float)) or val < 0:
            state.add_semantic(rel, "JSON_TURBO_MANIFEST_INVALID", key, val, ">= 0", "Negative or missing metric.")
    for item in data.get("extras", []) if isinstance(data.get("extras"), list) else []:
        if not isinstance(item, str) or ".." in item or "\\" in item or ":" in item or item.startswith("/"):
            state.add_semantic(rel, "JSON_TURBO_MANIFEST_INVALID", "extras", item, "safe relative path", "Unsafe extras path.")


def _audit_hw_matrix_json(rel: str, data: dict[str, Any], state: AuditCollector) -> None:
    for prof, cfg in data.items():
        if not isinstance(cfg, dict):
            continue
        for key, (lo, hi) in HW_MATRIX_BOUNDS.items():
            if key in cfg and (not isinstance(cfg[key], (int, float)) or cfg[key] < lo or cfg[key] > hi):
                state.add_semantic(rel, "JSON_HARDWARE_MATRIX_BOUNDS", f"{prof}.{key}", cfg[key], f"[{lo}, {hi}]", "Out of bounds.")


def audit_sbf(rel: str, raw: bytes, state: AuditCollector) -> None:
    if len(raw) < 16:
        state.add_semantic(rel, "SBF_HEADER_TRUNCATED", "offset:0", len(raw), ">= 16", "Truncated SBF4 header.")
        return
    magic, index_start = struct.unpack_from("<II", raw, 0)
    if magic != SBF4_MAGIC:
        state.add_semantic(rel, "SBF_INVALID_MAGIC", "offset:0", hex(magic), hex(SBF4_MAGIC), "Invalid SBF4 magic.")
        return
    if not (8 <= index_start <= len(raw) - 8):
        state.add_semantic(rel, "SBF_INDEX_OFFSET_OUT_OF_BOUNDS", "offset:4", index_start, f"[8, {len(raw) - 8}]", "Index offset out of bounds.")
        return
    fields_n, children_n = struct.unpack_from("<II", raw, index_start)
    if fields_n > 1_000_000 or children_n > 1_000_000 or index_start + 8 + fields_n * 12 > len(raw):
        state.add_semantic(rel, "SBF_PAYLOAD_OR_INDEX_CORRUPT", f"offset:{index_start}", (fields_n, children_n), "in-bounds", "SBF4 index overflow.")


SEMANTIC_HANDLERS = {".xml": audit_xml, ".lua": audit_lua, ".json": audit_json, ".sbf": audit_sbf, ".sbf4": audit_sbf}


def compute_exit_code(state: AuditCollector) -> int:
    has_i, has_s, has_m = bool(state.missing or state.mismatches), bool(state.shadows or state.bypasses), bool(state.semantics)
    cats = int(has_i) + int(has_s) + int(has_m)
    if cats == 0:
        return 0
    if cats >= 2:
        return 5
    if has_i:
        return 2
    return 3 if has_s else 4


def verify_overlay(
    root: Path, manifest: Path | None = None, backup_journal: Path | None = None, mode: str = "repo", strict: bool = False
) -> dict[str, Any]:
    started, norm_root, state = time.perf_counter(), Path(os.path.abspath(str(root))), AuditCollector()
    default_manifest = norm_root / "overlay.sha256"
    use_manifest = manifest is not None or backup_journal is None or default_manifest.exists()
    manifest_entries = parse_and_verify_manifest(norm_root, manifest if manifest is not None else default_manifest, mode, state) if use_manifest else {}
    journal_entries = verify_backup_journal(norm_root, backup_journal, state) if backup_journal is not None else {}
    known = set(manifest_entries) | set(journal_entries)
    targets = sorted(known | set(scan_shadow_files(norm_root, known, mode, strict, state)))
    for rel in targets:
        target = resolve_source(norm_root, rel, mode)
        handler = SEMANTIC_HANDLERS.get(target.suffix.lower())
        if handler is not None and not has_symlink(norm_root, rel) and target.is_file() and not target.is_symlink():
            handler(rel, target.read_bytes(), state)
    state.missing.sort()
    blocking = len(state.missing) + len(state.mismatches) + len(state.shadows) + len(state.bypasses) + len(state.semantics)
    return {
        "schema_version": SCHEMA_VERSION, "mode": mode, "root": norm_root.as_posix(),
        "ok": blocking == 0, "exit_code": compute_exit_code(state), "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
        "summary": {
            "files_scanned": len(targets), "manifest_entries": len(manifest_entries) if use_manifest else len(journal_entries),
            "missing_count": len(state.missing), "hash_mismatch_count": len(state.mismatches),
            "unlisted_shadow_count": len(state.shadows), "path_bypass_count": len(state.bypasses),
            "semantic_violation_count": len(state.semantics), "blocking_violation_count": blocking,
        },
        "missing_files": state.missing, "unlisted_shadow_files": state.shadows,
        "hash_mismatches": state.mismatches, "path_bypass_findings": state.bypasses, "semantic_violations": state.semantics,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only overlay integrity verifier CLI.")
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--backup-journal", type=Path, default=None)
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--mode", choices=("repo", "installed", "prelaunch"), default="repo")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args(argv)
    report = verify_overlay(args.root, args.manifest, args.backup_journal, args.mode, args.strict)
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload, encoding="utf-8")
    sys.stdout.write(payload)
    return int(report["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
