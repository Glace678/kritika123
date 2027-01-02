#!/usr/bin/env python3
# 【模块职责】只读核验覆盖层 SHA-256 清单、路径防绕过、三目录树阴影扫描、XML/Lua/JSON/SBF4 语义审计与 v1/v2 备份账本。
# 【上游入口与下游输出】供启动器预检与 CI 调用；读取 --root、overlay.sha256 与账本，输出 l189.overlay_integrity.v1 JSON 及退出码 0/2/3/4/5。
# 【线程模型与不变量】纯 Python 标准库单进程只读执行，绝不写入被审计目录或跟随软链接/重解析点，内联 SBF4 魔数不触碰禁区模块。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改规则后须运行 python3 -m unittest discover -s tools/client_security_lab -p 'test_*.py' -v 核验。
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import struct
import sys
import time
from typing import Any
import xml.etree.ElementTree as ET

SCHEMA_VERSION = "l189.overlay_integrity.v1"
SBF4_MAGIC, SBF4_MIN_SIZE, EPS = 0x000FE126, 16, 1e-6
FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
MANIFEST_LINE_RE = re.compile(r"^([0-9a-f]{64})  (.+)$")
ALLOWED_TREES = ("kritika_test/", "Resource/", "config/")
SCAN_ROOTS = ("kritika_test", "Resource", "config")
RESERVED_WIN = frozenset({"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)})
UNICODE_TRICKS = frozenset("\u200b\u200c\u200d\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff\uff0f\uff3c")
SHADOW_EXTS = frozenset({".xml", ".lua", ".sbf", ".sbf4", ".json", ".ps1", ".cmd", ".dll", ".asi", ".dat"})
BENIGN_INSTALLED = frozenset({"kritika_test/option.xml", "kritika_test/jfzr.exe", "kritika_test/kritikalauncher.exe"})
LOCAL_SYSCONFIG_RE = re.compile(r"^kritika_test/systemconfig\.local-[0-9a-f]{32}\.xml$", re.IGNORECASE)
RESOURCE_PREFIXES = ("../Resource/", "resource/", "fast_overlay", "fast_overlay_turbo", "fast_overlay_p4")

XML_DECL_RE = re.compile(r"^\s*<\?xml\b[^?]*\?>\s*", re.IGNORECASE | re.DOTALL)
STOCK_DROP_RES_RE = re.compile(r"^/Database/Item/DropRules/DropRules[A-Za-z0-9_]*\.xml$")
STOCK_ACTION_RES_RE = re.compile(r"^/Database/Action/[^\s]+\.xml(?:\|[A-Za-z0-9_]+)?$")
COOLTIME_KEYS = frozenset({"cooltime", "cooldown", "skillcooltime", "reusetime"})
SPEED_KEYS = frozenset({"playspeed", "attackspeed", "movespeed", "speedrate"})
CANCEL_KEYS = frozenset({"canceltime", "hitfreeze", "cancelstartframe"})
DAMAGE_KEYS = frozenset({"attackpowerrate", "damagerate", "skilldamagerate"})
MP_KEYS = frozenset({"mpcost", "usemp", "consumemp"})
DROP_RATE_KEYS = frozenset({"droprate", "rate", "probability", "dropprobability", "bonusrate", "multiplier"})
DROP_GUARANTEE_KEYS = frozenset({"guarantee", "guaranteed", "forcedrop", "alwaysdrop"})
DROP_FORBIDDEN_TAGS = frozenset({"dropitem", "itemid", "droprule", "itemdroprule", "rewarditem"})
FORBIDDEN_BOOLS = frozenset({"godmode", "invincible", "nocooldown", "onehitkill"})
IGNORED_ATTRS = frozenset({"type", "value", "version", "id", "name", "key"})

LUA_SANDBOX_RULES = (
    (re.compile(r"\b(?:os\s*\.\s*(?:execute|remove|rename|exit|getenv|popen)|io\s*\.\s*(?:popen|open|lines))\b"), "os/io escape"),
    (re.compile(r"\b(?:loadfile|dofile|loadstring|load)\s*[\(\"'\[]|\b(?:package\s*\.\s*loadlib|ffi\s*\.\s*load)\b"), "dynamic loader"),
    (re.compile(r"\bdebug\s*\.\s*(?:getupvalue|setupvalue|sethook|setlocal|getregistry|setfenv)\b"), "debug hook"),
    (re.compile(r"\brequire\s*\(\s*['\"](?:os|io|ffi|debug|package)['\"]\s*\)"), "forbidden require"),
)
LUA_ENV_HIJACK_RE = re.compile(r"\b(?:setfenv|rawset\s*\(\s*_G|_G\s*\[)")
LUA_REQUIRED_FUNCS: dict[str, tuple[str, ...]] = {
    "enhance.lua": ("GetEnhanceFee", "GetLightEnhanceFee", "SoloZenithEnhanceChance", "SoloEnhanceChanceBasisPoints"),
    "getprice.lua": ("GetSellPrice",),
    "getdisassemblefee.lua": ("GetDisassembleFee",),
}
LUA_GUARDED_FUNCS = frozenset({
    "GetEnhanceFee", "GetLightEnhanceFee", "SoloZenithEnhanceChance",
    "SoloZenithEnhanceCharge", "SoloEnhanceChanceBasisPoints", "GetSellPrice", "GetDisassembleFee",
})
LUA_CONST_EXPR_RE = re.compile(r"^(?:nil|true|false|[+\-]?\d+(?:\.\d+)?(?:[eE][+\-]?\d+)?(?:\s*[+\-*/%^]\s*[+\-]?\d+(?:\.\d+)?)*)$")
LUA_FUNC_HEAD_RE = re.compile(r"^\s*(?:local\s+)?function\s+([A-Za-z_][A-Za-z0-9_.:]*)\s*\([^)]*\)")
LUA_WORD_RE = re.compile(r"\b(?:function|if|for|while|repeat|end|until)\b")
LUA_OPEN_WORDS = frozenset({"function", "if", "for", "while", "repeat"})
HW_MATRIX_BOUNDS = {
    "foreground": (15, 360), "background": (5, 240), "cacheMiB": (32, 4096), "warmupMiB": (0, 4096),
    "mipDrop": (0, 4), "faceBudget": (0.0, 2.0), "particleFillBudget": (0.0, 2.0),
}
JSON_GENERIC_BOUNDS = {"minimumplayspeed": (0.03, 0.15), "hitfreeze": (0.001, 0.5), "hitstopms": (10.0, 80.0), "duration": (0.001, 10.0), "scale": (0.001, 2.5)}


@dataclasses.dataclass
class AuditCollector:
    missing: list[str] = dataclasses.field(default_factory=list)
    shadows: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    mismatches: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    bypasses: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    semantics: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    journal_error: bool = False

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
    return raw.decode("utf-8")


def is_symlink_or_reparse(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def _to_finite_float(val: Any) -> float | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val) if math.isfinite(val) else None
    if isinstance(val, str):
        try:
            num = float(val.strip())
        except ValueError:
            return None
        return num if math.isfinite(num) else None
    return None


def scope_for_path(rel: str) -> str:
    if rel.startswith("kritika_test/fast_overlay/"):
        return "fast_overlay"
    if rel.startswith("kritika_test/fast_overlay_turbo/"):
        return "fast_overlay_turbo"
    if rel.startswith("Resource/"):
        return "resource"
    return "config" if rel.startswith("config/") else "kritika_test"


class PathGuard:
    """Path normalization, case-collision, ADS, traversal, and reparse guard."""

    def __init__(self, state: AuditCollector) -> None:
        self.state = state
        self._lower_to_exact: dict[str, str] = {}

    def record_case(self, rel: str) -> bool:
        parts, ok = rel.split("/"), True
        for depth in range(1, len(parts) + 1):
            prefix = "/".join(parts[:depth])
            key = prefix.lower()
            prev = self._lower_to_exact.get(key)
            if prev is None:
                self._lower_to_exact[key] = prefix
            elif prev != prefix:
                self.state.add_bypass(rel, "PATH_CASE_COLLISION", f"Case collision with {prev}.")
                ok = False
        return ok

    def validate_rel_path(self, rel: str) -> bool:
        if not rel or any(ord(ch) < 0x20 or ord(ch) == 127 for ch in rel):
            self.state.add_bypass(rel, "PATH_CONTROL_OR_RESERVED", "Empty path or ASCII control character.")
            return False
        if any(ch in UNICODE_TRICKS for ch in rel):
            self.state.add_bypass(rel, "PATH_UNICODE_TRICK", "Invisible, bidi, or fullwidth path character.")
            return False
        if "\\" in rel:
            self.state.add_bypass(rel, "PATH_BACKSLASH_SEPARATOR", "Backslash separator is forbidden.")
            return False
        if rel.startswith("/") or os.path.isabs(rel) or ":" in rel:
            self.state.add_bypass(rel, "PATH_ABSOLUTE_OR_DRIVE", "Absolute path, drive prefix, or ADS colon.")
            return False
        if not rel.startswith(ALLOWED_TREES):
            self.state.add_bypass(rel, "PATH_OUTSIDE_ALLOWED_TREES", "Path outside kritika_test/, Resource/, config/.")
            return False
        return self._validate_segments(rel)

    def _validate_segments(self, rel: str) -> bool:
        for part in rel.split("/"):
            if part in ("", ".", ".."):
                self.state.add_bypass(rel, "PATH_TRAVERSAL", f"Forbidden path segment {part!r}.")
                return False
            stem = part.rstrip(" .").split(".", 1)[0].upper()
            if part != part.rstrip(" .") or stem in RESERVED_WIN:
                self.state.add_bypass(rel, "PATH_CONTROL_OR_RESERVED", f"Reserved or trailing-dot/space component {part!r}.")
                return False
        return True

    def check_lstat_chain(self, root: Path, rel: str, record: bool = True) -> bool:
        if is_symlink_or_reparse(root):
            if record:
                self.state.add_bypass(str(root), "PATH_SYMLINK_BYPASS", "Audit root is a symlink or reparse point.")
            return False
        cursor = root
        for part in rel.split("/"):
            cursor = cursor / part
            if is_symlink_or_reparse(cursor):
                if record:
                    self.state.add_bypass(rel, "PATH_SYMLINK_BYPASS", f"Symlink/reparse intercepted at {part!r}.")
                return False
        return True


def resolve_source(root: Path, rel: str, mode: str) -> Path:
    if mode == "repo" and rel == "kritika_test/systemconfig.xml":
        template = root / "tools/templates/systemconfig.xml"
        if template.is_file() and not is_symlink_or_reparse(template):
            return template
    return root.joinpath(*rel.split("/"))


def parse_and_verify_manifest(root: Path, manifest_path: Path, mode: str, guard: PathGuard, state: AuditCollector) -> dict[str, str]:
    entries: dict[str, str] = {}
    if not manifest_path.is_file() or is_symlink_or_reparse(manifest_path):
        state.add_mismatch(manifest_path.name, None, None, "MANIFEST_MISSING", "critical")
        return entries
    raw_lines = decode_text(manifest_path.read_bytes()).splitlines()
    non_empty = [ln for ln in raw_lines if ln.strip()]
    if not non_empty:
        state.add_mismatch(manifest_path.name, None, None, "MANIFEST_EMPTY", "critical")
        return entries
    for idx, line in enumerate(non_empty, start=1):
        match = MANIFEST_LINE_RE.match(line)
        if not match:
            state.add_mismatch(f"{manifest_path.name}:L{idx}", None, None, "MANIFEST_FORMAT_ERROR")
            continue
        digest, rel = match.group(1), match.group(2)
        if not guard.validate_rel_path(rel):
            continue
        if rel in entries:
            state.add_mismatch(rel, digest, entries[rel], "MANIFEST_DUPLICATE_ENTRY")
            continue
        if guard.record_case(rel):
            entries[rel] = digest
    for rel, expected_sha in entries.items():
        if not guard.check_lstat_chain(root, rel):
            continue
        target = resolve_source(root, rel, mode)
        if not target.is_file():
            state.missing.append(rel)
            continue
        actual = sha256_file(target)
        if actual != expected_sha:
            state.add_mismatch(rel, expected_sha, actual, "HASH_MISMATCH")
    return entries


def verify_backup_journal(root: Path, journal_path: Path, guard: PathGuard, state: AuditCollector) -> dict[str, str]:
    expected, label = {}, journal_path.name
    if not journal_path.is_file() or is_symlink_or_reparse(journal_path):
        state.journal_error = True
        state.add_mismatch(label, None, None, "JOURNAL_MISSING")
        return expected
    try:
        journal = json.loads(decode_text(journal_path.read_bytes()))
    except (OSError, ValueError):
        state.journal_error = True
        state.add_mismatch(label, None, None, "JOURNAL_FORMAT_ERROR")
        return expected
    if not isinstance(journal, dict) or journal.get("version") not in (1, 2):
        state.journal_error = True
        state.add_mismatch(label, None, None, "JOURNAL_UNSUPPORTED_VERSION")
        return expected
    jstate, files = journal.get("state"), journal.get("files")
    if jstate not in ("staged", "installed", "rolled-back") or not isinstance(files, list) or not files:
        state.journal_error = True
        code = "JOURNAL_INVALID_STATE" if jstate not in ("staged", "installed", "rolled-back") else "JOURNAL_EMPTY_FILES"
        state.add_mismatch(label, None, None, code)
        return expected
    parents: set[str] = set()
    for item in files:
        _verify_journal_item(root, label, jstate, item, expected, parents, guard, state)
    if journal.get("version") == 2 and "createdDirectories" in journal:
        _check_created_dirs(journal.get("createdDirectories"), parents, state)
    return expected


def _check_created_dirs(created: Any, parents: set[str], state: AuditCollector) -> None:
    if not isinstance(created, list):
        state.journal_error = True
        state.add_bypass("createdDirectories", "JOURNAL_INVALID_DIRS", "createdDirectories must be a list.")
        return
    for parent in created:
        if not isinstance(parent, str) or parent not in parents:
            state.journal_error = True
            state.add_bypass(str(parent), "PATH_OUTSIDE_ALLOWED_TREES", "Directory is not an installed parent.")


def _verify_journal_item(
    root: Path, label: str, jstate: str, item: Any, expected: dict[str, str], parents: set[str], guard: PathGuard, state: AuditCollector
) -> None:
    if not isinstance(item, dict):
        state.journal_error = True
        state.add_mismatch(label, None, None, "JOURNAL_INVALID_ENTRY")
        return
    rel, after, before = item.get("path"), item.get("after"), item.get("before")
    if not isinstance(rel, str) or not guard.validate_rel_path(rel):
        return
    bad_before = before is not None and (not isinstance(before, str) or not HEX64_RE.match(before))
    if rel in expected or not isinstance(after, str) or not HEX64_RE.match(after) or bad_before:
        state.journal_error = True
        state.add_mismatch(rel, None, None, "JOURNAL_INVALID_ENTRY")
        return
    guard.record_case(rel)
    expected[rel] = after
    parts = rel.split("/")
    parents.update("/".join(parts[:i]) for i in range(1, len(parts)))
    if jstate not in ("staged", "installed") or not guard.check_lstat_chain(root, rel):
        return
    target = root.joinpath(*parts)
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


def scan_shadow_files(root: Path, known: set[str], mode: str, strict: bool, guard: PathGuard, state: AuditCollector) -> list[str]:
    discovered: list[str] = []
    for tree in SCAN_ROOTS:
        base = root / tree
        if is_symlink_or_reparse(base):
            state.add_bypass(tree, "PATH_SYMLINK_BYPASS", f"Root directory {tree} is a symlink or reparse point.")
            continue
        if base.is_dir():
            _walk_tree(root, base, known, mode, strict, discovered, guard, state)
    return discovered


def _walk_tree(
    root: Path, base: Path, known: set[str], mode: str, strict: bool, discovered: list[str], guard: PathGuard, state: AuditCollector
) -> None:
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames.sort()
        filenames.sort()
        parent_rel = Path(dirpath).relative_to(root).as_posix()
        _prune_dirnames(dirpath, parent_rel, dirnames, mode, state)
        for fname in filenames:
            rel = f"{parent_rel}/{fname}"
            if is_symlink_or_reparse(Path(dirpath) / fname):
                state.add_bypass(rel, "PATH_SYMLINK_BYPASS", "Symlink or reparse file inside audited tree.")
                continue
            if not is_ignored_runtime(rel, mode, strict):
                discovered.append(rel)
                _check_shadow(rel, known, mode, strict, guard, state)


def _prune_dirnames(dirpath: str, parent_rel: str, dirnames: list[str], mode: str, state: AuditCollector) -> None:
    for dname in list(dirnames):
        drel = f"{parent_rel}/{dname}"
        if is_symlink_or_reparse(Path(dirpath) / dname):
            state.add_bypass(drel, "PATH_SYMLINK_BYPASS", "Symlink or reparse directory inside audited tree.")
            dirnames.remove(dname)
            continue
        if mode != "repo" and drel.lower() in ("kritika_test/ser", "kritika_test/overlay-backups"):
            dirnames.remove(dname)


def _check_shadow(rel: str, known: set[str], mode: str, strict: bool, guard: PathGuard, state: AuditCollector) -> None:
    if rel in known:
        return
    guard.validate_rel_path(rel)
    if not guard.record_case(rel):
        return
    scope = scope_for_path(rel)
    if (
        mode == "repo" or strict or scope in ("fast_overlay", "fast_overlay_turbo", "config")
        or rel.startswith(("Resource/Common/Script/Formula/", "kritika_test/profiles/"))
        or Path(rel).suffix.lower() in SHADOW_EXTS
    ):
        state.add_shadow(rel, scope)


def _check_bound(rel: str, rule_id: str, loc: str, raw: Any, lo: float, hi: float, state: AuditCollector, strict_lo: bool = False) -> None:
    num = _to_finite_float(raw)
    if num is None or (num <= lo if strict_lo else num < lo - EPS) or num > hi + EPS:
        bound = f"({lo}, {hi}]" if strict_lo else f"[{lo}, {hi}]"
        state.add_semantic(rel, rule_id, loc, raw, bound, f"{loc} value {raw!r} outside {bound}.")


def audit_xml(rel: str, raw: bytes, state: AuditCollector) -> None:
    collapsed = raw.replace(b"\x00", b"").upper()
    if b"<!DOCTYPE" in collapsed or b"<!ENTITY" in collapsed:
        state.add_semantic(rel, "XML_DTD_FORBIDDEN", "xml:prolog", "DTD/ENTITY", "no DTD/ENTITY", "DTD/XXE is forbidden.")
        return
    try:
        text = decode_text(raw)
        if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
            state.add_semantic(rel, "XML_DTD_FORBIDDEN", "xml:prolog", "DTD/ENTITY", "no DTD/ENTITY", "DTD/XXE is forbidden.")
            return
        root = ET.fromstring(XML_DECL_RE.sub("", text, count=1).lstrip())
    except (ET.ParseError, UnicodeDecodeError) as exc:
        state.add_semantic(rel, "XML_PARSE_ERROR", "xml:root", str(exc), "well-formed XML", "XML parse error.")
        return
    lower = rel.lower()
    if lower.endswith("systemconfig.xml") or "systemconfig." in lower:
        _audit_systemconfig(rel, root, state)
    if lower.endswith("dropruleinfos.xml"):
        _audit_droprules(rel, root, state)
    if "actioncommandlist" in lower or "overridecommandlist" in lower:
        for idx, item in enumerate(root.findall(".//ActionList/item")):
            val = (item.get("value") or "").strip()
            if not STOCK_ACTION_RES_RE.fullmatch(val):
                state.add_semantic(rel, "XML_COMBAT_STAT_OUT_OF_BOUNDS", f"ActionList/item[{idx}]", val, "/Database/Action/*.xml", "Non-stock action entry.")
    _audit_xml_nodes(rel, lower, root, state)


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
            _check_bound(rel, "XML_CAMERA_FOV_OUT_OF_BOUNDS", xpath[2:], node.get("value"), lo, hi, state)


def _audit_droprules(rel: str, root: ET.Element, state: AuditCollector) -> None:
    if root.find("./DropRuleInfos") is not None:
        state.add_semantic(rel, "XML_DROPRULE_INJECTION", "DropRuleInfos", "DropRuleInfos", "ItemDropRuleInfos", "Unexpected DropRuleInfos tag.")
    container = root.find("./ItemDropRuleInfos")
    if container is None:
        state.add_semantic(rel, "XML_DROPRULE_INJECTION", "ItemDropRuleInfos", "<missing>", "ItemDropRuleInfos", "Missing ItemDropRuleInfos.")
        return
    for idx, child in enumerate(container):
        loc = f"ItemDropRuleInfos/{child.tag}[{idx}]"
        if child.tag == "item" and len(child) == 0 and STOCK_DROP_RES_RE.fullmatch(child.get("value", "")):
            continue
        state.add_semantic(rel, "XML_DROPRULE_INJECTION", loc, child.tag, "stock drop item", "Client drop rule injection.")
        for ak, av in child.attrib.items():
            kl = ak.lower()
            if kl in DROP_RATE_KEYS:
                num = _to_finite_float(av)
                if num is None or num > 1.0 + EPS:
                    state.add_semantic(rel, "XML_DROPRULE_INJECTION", f"{loc}/@{ak}", av, "<= 1.0", "Illegal drop rate boost.")
            if kl in DROP_GUARANTEE_KEYS and av.strip().lower() in ("1", "true", "yes"):
                state.add_semantic(rel, "XML_DROPRULE_INJECTION", f"{loc}/@{ak}", av, "false", "Guaranteed drop tamper.")


def _extract_xml_leaf(elem: ET.Element) -> str | None:
    if "value" in elem.attrib:
        return elem.attrib["value"]
    if len(elem) == 0 and elem.text and elem.text.strip():
        return elem.text.strip()
    return None


def _audit_xml_nodes(rel: str, lower: str, root: ET.Element, state: AuditCollector) -> None:
    for elem in root.iter():
        tag = elem.tag.lower()
        val = _extract_xml_leaf(elem)
        if lower.endswith("dblist.xml") and tag.endswith("path") and val:
            if ".." in val or "\\" in val or ":" in val or not val.strip().startswith("/Database/"):
                state.add_semantic(rel, "XML_DBLIST_PATH_HIJACK", elem.tag, val, "/Database/...", "DBList path escapes /Database/.")
        if val is not None:
            _check_xml_kv(rel, elem.tag, tag, val, state)
        for ak, av in elem.attrib.items():
            if ak.lower() not in IGNORED_ATTRS:
                _check_xml_kv(rel, f"{elem.tag}/@{ak}", ak.lower(), av, state)


def _check_xml_kv(rel: str, loc: str, key: str, val: str, state: AuditCollector) -> None:
    if key in COOLTIME_KEYS:
        _check_bound(rel, "XML_ZERO_COOLDOWN", loc, val, 0.0, 36000.0, state, strict_lo=True)
    elif key in SPEED_KEYS:
        _check_bound(rel, "XML_COMBAT_STAT_OUT_OF_BOUNDS", loc, val, 0.0, 2.5, state, strict_lo=True)
    elif key in CANCEL_KEYS or key in MP_KEYS:
        _check_bound(rel, "XML_COMBAT_STAT_OUT_OF_BOUNDS", loc, val, 0.0, 1e9, state, strict_lo=True)
    elif key in DAMAGE_KEYS:
        _check_bound(rel, "XML_COMBAT_STAT_OUT_OF_BOUNDS", loc, val, 0.0, 10.0, state, strict_lo=True)
    elif key in ("criticalrate", "droprate"):
        _check_bound(rel, "XML_COMBAT_STAT_OUT_OF_BOUNDS", loc, val, 0.0, 1.0, state)
    elif key == "timestepinverse":
        _check_bound(rel, "XML_PHYSX_TIMESTEP_CHEAT", loc, val, 20.0, 360.0, state)
    elif key == "interation":
        _check_bound(rel, "XML_PHYSX_TIMESTEP_CHEAT", loc, val, 1.0, 64.0, state)
    elif key in FORBIDDEN_BOOLS and val.strip().lower() in ("true", "1", "yes"):
        state.add_semantic(rel, "XML_COMBAT_STAT_OUT_OF_BOUNDS", loc, val, "false/0", "Forbidden combat cheat flag.")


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


def _skip_lua_comment(source: str, pos: int, out: list[str]) -> int:
    lvl = _match_long_bracket(source, pos + 2)
    if lvl >= 0:
        return _skip_long_bracket(source, pos + 2, lvl, out, False)
    nl = source.find("\n", pos + 2)
    return len(source) if nl == -1 else nl


def strip_lua_comments(source: str, mask_strings: bool = False) -> str:
    """State-machine Lua comment stripper respecting quoted and long-bracket strings."""
    out, idx, total = [], 0, len(source)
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
            idx = _skip_long_bracket(source, idx, lvl, out, not mask_strings)
            continue
        out.append(ch)
        idx += 1
    return "".join(out)


def _extract_lua_functions(cleaned: str, masked: str) -> dict[str, str]:
    funcs, c_lines, m_lines, idx = {}, cleaned.splitlines(), masked.splitlines(), 0
    while idx < len(c_lines):
        match = LUA_FUNC_HEAD_RE.match(m_lines[idx])
        if not match:
            idx += 1
            continue
        name, tail_m, tail_c = match.group(1), m_lines[idx][match.end() :], c_lines[idx][match.end() :]
        depth = 1 + sum(1 if w in LUA_OPEN_WORDS else -1 for w in LUA_WORD_RE.findall(tail_m))
        body = [re.sub(r"\bend\s*$", "", tail_c).strip()] if tail_c.strip() else []
        idx += 1
        while idx < len(c_lines) and depth > 0:
            depth += sum(1 if w in LUA_OPEN_WORDS else -1 for w in LUA_WORD_RE.findall(m_lines[idx]))
            if depth > 0:
                body.append(c_lines[idx])
            idx += 1
        funcs[name] = "\n".join(body)
    return funcs


def _first_lua_stmt(body: str) -> str:
    for ln in body.splitlines():
        for stmt in ln.split(";"):
            if stmt.strip():
                return stmt.strip()
    return ""


def audit_lua(rel: str, raw: bytes, state: AuditCollector) -> None:
    source = decode_text(raw)
    cleaned, masked = strip_lua_comments(source, False), strip_lua_comments(source, True)
    for pat, desc in LUA_SANDBOX_RULES:
        hit = pat.search(masked)
        if hit:
            state.add_semantic(rel, "LUA_SANDBOX_ESCAPE", "lua:body", hit.group(0), "pure formula subset", f"Forbidden Lua call ({desc}).")
    env_hit = LUA_ENV_HIJACK_RE.search(masked)
    if env_hit:
        state.add_semantic(rel, "LUA_GLOBAL_ENV_HIJACK", "lua:body", env_hit.group(0), "no _G/setfenv", "Global environment hijack.")
    funcs, name = _extract_lua_functions(cleaned, masked), rel.rsplit("/", 1)[-1].lower()
    for req in LUA_REQUIRED_FUNCS.get(name, ()):
        if req not in funcs:
            state.add_semantic(rel, "LUA_FORMULA_SHORTCIRCUIT", f"function:{req}", "<missing>", req, f"Required function {req} missing.")
    for fname, body in funcs.items():
        _check_lua_func(rel, fname, body, state)
    if name in ("getprice.lua", "getdisassemblefee.lua") and re.search(r"\b(?:math\.huge|-\s*\d{3,}|\d{7,})\b", masked):
        state.add_semantic(rel, "LUA_FORMULA_SHORTCIRCUIT", name, "extreme constant", "bounded economy", "Extreme economy constant.")
    _audit_combat_feel_lua(rel, name, funcs, state)


def _check_lua_func(rel: str, fname: str, body: str, state: AuditCollector) -> None:
    first = _first_lua_stmt(body)
    if fname == "GetIncreaseLightEnhanceSuccessRate":
        val = _to_finite_float(first[7:]) if first.startswith("return ") else None
        if val is not None and val > 0.0:
            state.add_semantic(rel, "LUA_FORMULA_SHORTCIRCUIT", f"function:{fname}", first, "return 0", "Light enhance rate boosted.")
        return
    if fname not in LUA_GUARDED_FUNCS:
        return
    uncond = re.match(r"^if\s+true\s+then\s+(return\b.*)$", first)
    target = uncond.group(1).strip() if uncond else first
    if not target or target == "return" or (target.startswith("return ") and LUA_CONST_EXPR_RE.fullmatch(target[7:].strip())):
        state.add_semantic(rel, "LUA_FORMULA_SHORTCIRCUIT", f"function:{fname}", target or "<empty>", "<formula>", f"Short-circuit in {fname}.")


def _audit_combat_feel_lua(rel: str, name: str, funcs: dict[str, str], state: AuditCollector) -> None:
    specs = {
        "combat-feel-hit-freeze.lua": ("HitFreezeForProjectile_OnUpdate", ("rawSpeed <= 0", "duration <= 0", "math.max", "math.min", "PassedTime")),
        "p9-hit-response.lua": ("Impact.confirmed", ("hold[tier]", "isLocallyVisible", "gate[target]", "presentationHold")),
    }
    if name not in specs:
        return
    fname, tokens = specs[name]
    body = funcs.get(fname)
    if body is None or _first_lua_stmt(body).startswith("return"):
        state.add_semantic(rel, "LUA_FORMULA_SHORTCIRCUIT", f"function:{fname}", "<tampered>", fname, f"Guard function {fname} missing or bypassed.")
        return
    for tok in tokens:
        if tok not in body:
            state.add_semantic(rel, "LUA_FORMULA_SHORTCIRCUIT", f"function:{fname}", f"<missing:{tok}>", tok, f"Guard token '{tok}' removed.")


def _reject_json_const(token: str) -> None:
    raise ValueError(f"non-standard JSON numeric constant forbidden: {token}")


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"duplicate JSON key forbidden: {k}")
        out[k] = v
    return out


def audit_json(rel: str, raw: bytes, state: AuditCollector) -> None:
    try:
        data = json.loads(decode_text(raw), parse_constant=_reject_json_const, object_pairs_hook=_reject_dup_keys)
    except (ValueError, UnicodeDecodeError) as exc:
        state.add_semantic(rel, "JSON_PARSE_ERROR", "json:root", str(exc), "strict JSON", "Malformed or non-strict JSON.")
        return
    if not isinstance(data, dict):
        state.add_semantic(rel, "JSON_PARSE_ERROR", "json:root", type(data).__name__, "dict", "Top-level JSON must be an object.")
        return
    name = rel.rsplit("/", 1)[-1].lower()
    if name == "turbo_manifest.json":
        _audit_turbo_json(rel, data, state)
    elif name == "hardware-matrix.json":
        _audit_hw_matrix_json(rel, data, state)
    elif name == "combat-feel-rules.json":
        _audit_combat_feel_json(rel, data, state)
    elif name == "p6-combat-feel-rules.json":
        _audit_p6_json(rel, data, state)
    elif name == "p9-combat-impact-matrix.json":
        _audit_p9_json(rel, data, state)
    else:
        _audit_generic_json(rel, data, "", state)


def _audit_turbo_json(rel: str, data: dict[str, Any], state: AuditCollector) -> None:
    if not str(data.get("schema", "")).startswith("kritika-turbo-overlay."):
        state.add_semantic(rel, "JSON_TURBO_MANIFEST_INVALID", "schema", data.get("schema"), "kritika-turbo-overlay.*", "Unexpected schema.")
    orig, turbo = _to_finite_float(data.get("original_bytes")), _to_finite_float(data.get("turbo_bytes"))
    if orig is None or turbo is None or orig < 0 or turbo < 0 or (orig > 0 and turbo > orig):
        state.add_semantic(rel, "JSON_TURBO_MANIFEST_INVALID", "turbo_bytes", turbo, f"[0, {orig}]", "Invalid turbo_bytes.")
    for item in data.get("extras", []) if isinstance(data.get("extras"), list) else []:
        if not isinstance(item, str) or ".." in item or "\\" in item or ":" in item or item.startswith("/"):
            state.add_semantic(rel, "JSON_TURBO_MANIFEST_INVALID", "extras", item, "safe relative path", "Unsafe extras path.")


def _audit_hw_matrix_json(rel: str, data: dict[str, Any], state: AuditCollector) -> None:
    for prof, cfg in data.items():
        if not isinstance(cfg, dict):
            continue
        for key, (lo, hi) in HW_MATRIX_BOUNDS.items():
            if key in cfg:
                _check_bound(rel, "JSON_HARDWARE_MATRIX_BOUNDS", f"{prof}.{key}", cfg[key], lo, hi, state)


def _audit_combat_feel_json(rel: str, data: dict[str, Any], state: AuditCollector) -> None:
    freeze = data.get("freeze")
    if not isinstance(freeze, dict):
        state.add_semantic(rel, "JSON_BOUNDS_VIOLATION", "freeze", "<missing>", "object", "Missing freeze section.")
        return
    _check_bound(rel, "JSON_BOUNDS_VIOLATION", "freeze.minimumPlaySpeed", freeze.get("minimumPlaySpeed"), 0.03, 0.15, state)
    _check_bound(rel, "JSON_BOUNDS_VIOLATION", "freeze.maxRetriggerCooldownSeconds", freeze.get("maxRetriggerCooldownSeconds"), 0.02, 0.10, state)
    for idx, item in enumerate(data.get("cancel", []) if isinstance(data.get("cancel"), list) else []):
        if isinstance(item, dict):
            old_s, new_s = _to_finite_float(item.get("oldSeconds")), _to_finite_float(item.get("newSeconds"))
            if old_s is None or new_s is None or new_s <= 0 or new_s >= old_s or (old_s - new_s) > 0.05 + EPS:
                state.add_semantic(rel, "JSON_BOUNDS_VIOLATION", f"cancel[{idx}].newSeconds", new_s, "advance <= 0.05s", "Cancel advance exceeds envelope.")


def _audit_p6_json(rel: str, data: dict[str, Any], state: AuditCollector) -> None:
    _check_bound(rel, "JSON_BOUNDS_VIOLATION", "tailGuardSeconds", data.get("tailGuardSeconds"), 0.06, 0.50, state)
    _check_bound(rel, "JSON_BOUNDS_VIOLATION", "earliestFraction", data.get("earliestFraction"), 0.55, 0.90, state)
    _check_bound(rel, "JSON_BOUNDS_VIOLATION", "heavyPerHitPercent", data.get("heavyPerHitPercent"), 1.0, 1000.0, state)
    tiers = data.get("cancelAdvanceByTierSeconds")
    if isinstance(tiers, dict):
        for tier, val in tiers.items():
            _check_bound(rel, "JSON_BOUNDS_VIOLATION", f"cancelAdvanceByTierSeconds.{tier}", val, 0.010, 0.045, state)


def _audit_p9_json(rel: str, data: dict[str, Any], state: AuditCollector) -> None:
    _check_bound(rel, "JSON_BOUNDS_VIOLATION", "decay", data.get("decay"), 0.5, 10.0, state)
    _check_bound(rel, "JSON_BOUNDS_VIOLATION", "lateralRatio", data.get("lateralRatio"), 0.01, 1.0, state)
    _check_bound(rel, "JSON_BOUNDS_VIOLATION", "minimumGapMs", data.get("minimumGapMs"), 50.0, 500.0, state)
    layers = data.get("layers")
    if not isinstance(layers, dict):
        state.add_semantic(rel, "JSON_BOUNDS_VIOLATION", "layers", "<missing>", "object", "Missing layers.")
        return
    for tier, row in layers.items():
        if isinstance(row, dict):
            _check_bound(rel, "JSON_BOUNDS_VIOLATION", f"layers.{tier}.hitStopMs", row.get("hitStopMs"), 10.0, 80.0, state)
            _check_bound(rel, "JSON_BOUNDS_VIOLATION", f"layers.{tier}.shakeMs", row.get("shakeMs"), 1.0, 500.0, state)
            _check_bound(rel, "JSON_BOUNDS_VIOLATION", f"layers.{tier}.amplitude", row.get("amplitude"), 0.001, 1.0, state)
            _check_bound(rel, "JSON_BOUNDS_VIOLATION", f"layers.{tier}.gain", row.get("gain"), 0.5, 3.0, state)


def _audit_generic_json(rel: str, node: Any, prefix: str, state: AuditCollector) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            path = f"{prefix}.{k}" if prefix else k
            if k.lower() in JSON_GENERIC_BOUNDS and not isinstance(v, (dict, list)):
                lo, hi = JSON_GENERIC_BOUNDS[k.lower()]
                _check_bound(rel, "JSON_BOUNDS_VIOLATION", path, v, lo, hi, state)
            else:
                _audit_generic_json(rel, v, path, state)
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            _audit_generic_json(rel, item, f"{prefix}[{idx}]", state)


def audit_sbf(rel: str, raw: bytes, state: AuditCollector) -> None:
    if len(raw) < SBF4_MIN_SIZE:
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
    if state.journal_error:
        return 5
    has_i = bool(state.missing or state.mismatches)
    has_s = bool(state.shadows or state.bypasses)
    has_m = bool(state.semantics)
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
    guard = PathGuard(state)
    default_manifest = norm_root / "overlay.sha256"
    use_manifest = manifest is not None or backup_journal is None or default_manifest.exists()
    manifest_entries = parse_and_verify_manifest(norm_root, manifest or default_manifest, mode, guard, state) if use_manifest else {}
    journal_entries = verify_backup_journal(norm_root, backup_journal, guard, state) if backup_journal is not None else {}
    known = set(manifest_entries) | set(journal_entries)
    targets = sorted(known | set(scan_shadow_files(norm_root, known, mode, strict, guard, state)))
    for rel in targets:
        target = resolve_source(norm_root, rel, mode)
        handler = SEMANTIC_HANDLERS.get(target.suffix.lower())
        if handler is not None and guard.check_lstat_chain(norm_root, rel, record=False) and target.is_file():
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
    parser = argparse.ArgumentParser(description="Read-only unified overlay integrity & semantic verifier CLI.")
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--manifest", "--baseline-manifest", dest="manifest", type=Path, default=None)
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
    raise SystemExit(main())
