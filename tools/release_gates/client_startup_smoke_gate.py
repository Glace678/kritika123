#!/usr/bin/env python3
"""【模块职责】跨平台、零副作用的《疾风之刃》客户端冷启动沙盒冒烟发布门禁（L195）。
【上游入口与下游输出】只读仓库配置、41 份画质档位、启动器清单、脚本编码与语言包目录；输出 JSON 裁决与退出码。
【线程模型与不变量】单进程只读仓库文件，沙盒首启仅写入 TemporaryDirectory 并在退出后自动销毁，零仓库脏文件。
【安全修改指南】仅使用 Python 3 标准库；禁止放宽 BOM/CRLF、回环地址、分辨率/刷新率或 SHA-256 哈希锁校验。
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

GATE_ID = "L195_CLIENT_STARTUP_SMOKE_GATE"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
HOST_PORT_RE = re.compile(r"^(?:\[([^\]]+)\]|([^:\[\]]+)):(\d+)$")
RES_RE = re.compile(r"^\(?\s*(\d+)\s*[,xX]\s*(\d+)\s*\)?$")
WIN_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")
UNIX_HOME_RE = re.compile(r"^/(?:Users|home|root)/")
IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
PINNED_CS_RE = re.compile(r'\{\s*"([^"]+\.xml)"\s*,\s*"([0-9a-fA-F]{64})"\s*\}')
ALLOWED_INI_KEYS = {("language", "current"), ("world", "current")}
CORE_SYSTEM_XMLS = (
    "kritika_test/systemconfig.xml", "kritika_test/systemconfig.template.xml",
    "kritika_test/systemconfig.diag.xml", "tools/templates/systemconfig.xml",
)
REQUIRED_SYSTEM_NODES = (
    "publisher/name", "publisher_tencent/serverip", "publisher_tencent/serverport",
    "gateway/ip", "gateway/port", "dev/worldlisturl", "lua/config",
    "sdb/dblist", "resource/path_1", "ui/entry",
)
EXPECTED_LOCALES = (
    "de-DE", "en-EN", "es-ES", "fr-FR", "id-ID", "it-IT", "ja-JP", "ko-KR",
    "pl-PL", "pt-BR", "ru-RU", "th-TH", "tr-TR", "vi-VN", "zh-Hans", "zh-Hant",
)
CMD_ENTRIES = (
    ("kritika_test/启动游戏.cmd", ("KritikaLauncher.exe", "start-local-game.ps1")),
    ("kritika_test/启动服务端.cmd", ("start-server.cmd",)),
    ("kritika_test/画面设置.cmd", ("KritikaLauncher.exe", "--settings")),
)
PS1_ENTRIES = (
    ("kritika_test/start-local-game.ps1", ("JFZR.exe", "systemconfig.xml")),
    ("kritika_test/diagnose-local-env.ps1", ("Inspect-WorldList", "Inspect-PatchConfig")),
)
PY_RELEASE_SCRIPTS = ("tools/p18_release/assemble_kit.py", "tools/p18_release/isolated_installer.py")


def fail_item(code: str, check_id: str, path: str, message: str, remediation: str) -> dict:
    return {"code": code, "check_id": check_id, "path": path, "message": message, "remediation": remediation}


def make_check(cid: str, dim: str, summary: str, failures: list[dict]) -> dict:
    return {"check_id": cid, "dimension": dim, "status": "PASS" if not failures else "FAIL", "summary": summary, "failure_count": len(failures)}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def decode_strict_utf8(raw: bytes) -> str:
    return (raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw).decode("utf-8", errors="strict")


def is_loopback_host(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def parse_valid_port(raw: str) -> int | None:
    if not raw.isdigit():
        return None
    port = int(raw)
    return port if 1 <= port <= 65535 else None


def check_resolution_value(val: str, rel: str, cid: str, failures: list[dict]) -> None:
    m = RES_RE.match(val.strip())
    if not m:
        failures.append(fail_item("INVALID_RESOLUTION", cid, rel, f"分辨率格式非法: {val!r}", "请使用 640-7680 x 480-4320 分辨率。"))
        return
    w, h = int(m.group(1)), int(m.group(2))
    if not (640 <= w <= 7680 and 480 <= h <= 4320):
        failures.append(fail_item("INVALID_RESOLUTION", cid, rel, f"分辨率越界或为 0x0: {w}x{h}", "将分辨率修正至宽 640-7680、高 480-4320。"))


def check_rate_value(val: str, rel: str, cid: str, label: str, lo: float, hi: float, failures: list[dict]) -> None:
    try:
        num = float(val.strip())
    except ValueError:
        failures.append(fail_item("INVALID_REFRESH_RATE", cid, rel, f"{label} 非法数值: {val!r}", f"将 {label} 修正为 {int(lo)}-{int(hi)} Hz。"))
        return
    if not (lo <= num <= hi):
        failures.append(fail_item("INVALID_REFRESH_RATE", cid, rel, f"{label} 越界: {num}", f"将 {label} 修正为 {int(lo)}-{int(hi)} Hz。"))


def scan_xml_leaks(root: ET.Element, rel: str, cid: str, failures: list[dict]) -> None:
    for elem in root.iter():
        val = (elem.attrib.get("value") or "").strip()
        if not val:
            continue
        if WIN_ABS_RE.match(val) or UNIX_HOME_RE.match(val):
            failures.append(fail_item("LOCAL_ABSOLUTE_PATH", cid, rel, f"{elem.tag} 含本地绝对路径: {val}", "替换为相对路径。"))
        bad_ips = [ip for ip in IPV4_RE.findall(val) if not is_loopback_host(ip)]
        for ip_str in bad_ips:
            failures.append(fail_item("EXTERNAL_IP_FORBIDDEN", cid, rel, f"{elem.tag} 含非回环外网 IP: {ip_str}", "仅允许 127.0.0.1 / localhost。"))
        if elem.tag.lower() == "resolution":
            check_resolution_value(val, rel, cid, failures)


def validate_systemconfig(repo: Path, rel: str, failures: list[dict]) -> None:
    cid, p = "core_config_contract", repo / rel
    if not p.is_file():
        code = "MISSING_TEMPLATE_XML" if "template" in rel else "MISSING_CORE_XML"
        failures.append(fail_item(code, cid, rel, f"缺少核心配置文件: {rel}", f"恢复或补齐 {rel}。"))
        return
    try:
        root = ET.fromstring(decode_strict_utf8(p.read_bytes()))
    except (UnicodeDecodeError, ET.ParseError) as exc:
        failures.append(fail_item("XML_SYNTAX_ERROR", cid, rel, f"XML 解析失败: {exc}", f"修复 {rel} 的 UTF-8 编码或 XML 标签闭合。"))
        return
    if root.tag != "config":
        failures.append(fail_item("XML_SCHEMA_ERROR", cid, rel, f"根节点非 <config>: <{root.tag}>", f"恢复 {rel} 原版结构。"))
        return
    for node_path in REQUIRED_SYSTEM_NODES:
        if root.find(node_path) is None:
            failures.append(fail_item("MISSING_REQUIRED_NODE", cid, rel, f"缺少必填节点: {node_path}", f"补齐 <{node_path}>。"))
    for ip_path in ("publisher_tencent/serverip", "gateway/ip"):
        node = root.find(ip_path)
        if node is not None and not is_loopback_host(node.attrib.get("value", "").strip()):
            failures.append(fail_item("NON_LOOPBACK_ENDPOINT", cid, rel, f"{ip_path} 非回环地址", "改为 127.0.0.1。"))
    for port_path in ("publisher_tencent/serverport", "gateway/port"):
        node = root.find(port_path)
        if node is not None and parse_valid_port(node.attrib.get("value", "").strip()) is None:
            failures.append(fail_item("INVALID_PORT", cid, rel, f"{port_path} 端口非法", "改为 1-65535 合法端口。"))
    scan_xml_leaks(root, rel, cid, failures)


def _validate_world_item(item: ET.Element, cid: str, rel: str, worlds: set[int], failures: list[dict]) -> None:
    num, name, addr = item.find("WorldNumber"), item.find("WorldName"), item.find("WorldStatusServiceAddress")
    if num is None or name is None or addr is None or not name.attrib.get("value", "").strip():
        failures.append(fail_item("WORLDLIST_EMPTY", cid, rel, "WorldList.xml 条目缺少必填子节点或名称为空", "补齐世界条目字段。"))
        return
    raw_num = num.attrib.get("value", "").strip()
    if raw_num.isdigit():
        worlds.add(int(raw_num))
    else:
        failures.append(fail_item("WORLDLIST_INVALID_ID", cid, rel, f"WorldNumber 非整数: {raw_num!r}", "改为正整数世界号。"))
    raw_addr = addr.attrib.get("value", "").strip()
    m = HOST_PORT_RE.match(raw_addr)
    host = (m.group(1) or m.group(2)) if m else ""
    port = parse_valid_port(m.group(3)) if m else None
    if "://" in raw_addr or not m or not is_loopback_host(host) or port is None:
        failures.append(fail_item("WORLDLIST_INVALID_ENDPOINT", cid, rel, f"WorldStatusServiceAddress 非法: {raw_addr!r}", "必须为无协议前缀的回环 host:port。"))


def validate_worldlist(repo: Path, failures: list[dict]) -> set[int]:
    cid, rel = "core_config_contract", "kritika_test/WorldList.xml"
    p = repo / rel
    if not p.is_file():
        failures.append(fail_item("MISSING_WORLDLIST", cid, rel, "缺少 kritika_test/WorldList.xml", "恢复 WorldList.xml。"))
        return set()
    try:
        root = ET.fromstring(decode_strict_utf8(p.read_bytes()))
    except (UnicodeDecodeError, ET.ParseError) as exc:
        failures.append(fail_item("XML_SYNTAX_ERROR", cid, rel, f"WorldList.xml 解析失败: {exc}", "修复 WorldList.xml 语法。"))
        return set()
    lists = root.findall("WorldStatusServerList")
    items = list(lists[0]) if root.tag == "allm" and len(lists) == 1 else []
    if not items:
        failures.append(fail_item("WORLDLIST_EMPTY", cid, rel, "WorldList.xml 缺少有效 item 节点", "保留至少一条 127.0.0.1:23333 条目。"))
        return set()
    worlds: set[int] = set()
    for item in items:
        _validate_world_item(item, cid, rel, worlds, failures)
    return worlds


def _parse_patch_lines(text: str, rel: str, cid: str, failures: list[dict]) -> tuple[str | None, list[int]]:
    section, lang, worlds = "", None, []
    for line in re.split(r"\r?\n", text):
        s = line.strip()
        if not s or s.startswith((";", "#")):
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip().lower()
            continue
        if "=" not in s:
            failures.append(fail_item("PATCH_SYNTAX_ERROR", cid, rel, f"PatchConfig.ini 非法行: {s!r}", "修正 INI 键值对语法。"))
            continue
        k, v = (part.strip() for part in s.split("=", 1))
        pair = (section, k.lower())
        if pair not in ALLOWED_INI_KEYS:
            failures.append(fail_item("PATCH_NON_WHITELIST_KEY", cid, rel, f"非白名单键: {pair}", "仅允许 [Language] Current 与 [World] Current。"))
        elif pair == ("language", "current"):
            lang = v
        elif v.isdigit():
            worlds.append(int(v))
        else:
            failures.append(fail_item("PATCH_INVALID_WORLD", cid, rel, f"World.Current 非整数: {v!r}", "修正为整数世界号。"))
    return lang, worlds


def parse_patch_config(path: Path, rel: str, cid: str, failures: list[dict]) -> tuple[str | None, list[int]]:
    if not path.is_file():
        failures.append(fail_item("MISSING_PATCH_INI", cid, rel, "缺少 kritika_test/PatchConfig.ini", "恢复 PatchConfig.ini。"))
        return None, []
    raw = path.read_bytes()
    if len(raw) < 4 or len(raw) % 2 != 0 or raw[:2] != b"\xff\xfe":
        failures.append(fail_item("PATCH_BOM_ERROR", cid, rel, "PatchConfig.ini 缺少或损坏 UTF-16LE BOM", "以 UTF-16LE with BOM 保存。"))
        return None, []
    try:
        text = raw[2:].decode("utf-16-le", errors="strict")
    except UnicodeDecodeError as exc:
        failures.append(fail_item("PATCH_ENCODING_ERROR", cid, rel, f"UTF-16LE 解码失败: {exc}", "以 UTF-16LE 保存。"))
        return None, []
    if re.search(r"(?<!\r)\n|\r(?!\n)", text):
        failures.append(fail_item("PATCH_CRLF_ERROR", cid, rel, "PatchConfig.ini 包含非 CRLF 换行", "统一转换为 CRLF。"))
    return _parse_patch_lines(text, rel, cid, failures)


def check_core_configs(repo: Path, valid_locales: dict[str, str]) -> tuple[dict, list[dict]]:
    cid, failures = "core_config_contract", []
    for rel in CORE_SYSTEM_XMLS:
        validate_systemconfig(repo, rel, failures)
    world_ids = validate_worldlist(repo, failures)
    lang, patch_worlds = parse_patch_config(repo / "kritika_test/PatchConfig.ini", "kritika_test/PatchConfig.ini", cid, failures)
    if lang is not None and valid_locales and lang.casefold() not in valid_locales:
        failures.append(fail_item("PATCH_INVALID_LANGUAGE", cid, "kritika_test/PatchConfig.ini", f"语言键 {lang!r} 不在语言包目录中", "修正为目录内合法语言代码。"))
    if patch_worlds and world_ids and patch_worlds[0] not in world_ids:
        failures.append(fail_item("WORLD_ID_MISMATCH", cid, "kritika_test/PatchConfig.ini", f"世界号 {patch_worlds[0]} 不在 WorldList.xml 中", "保持两文件世界号一致。"))
    return make_check(cid, "core_configs", f"核验 {len(CORE_SYSTEM_XMLS) + 2} 份核心配置文件", failures), failures


def _validate_kritika_profile(root: ET.Element, rel: str, cid: str, failures: list[dict]) -> None:
    opt = root.find("Option")
    if opt is None or root.find("System") is None or not root.attrib.get("name"):
        failures.append(fail_item("PROFILE_SCHEMA_ERROR", cid, rel, "KritikaProfile 缺少 name/System/Option", "补齐必需节点。"))
    fg = opt.find("ForegroundMaxFrameRate") if opt is not None else None
    bg = opt.find("BackgroundMaxFrameRate") if opt is not None else None
    if fg is not None:
        check_rate_value(fg.attrib.get("value", ""), rel, cid, "ForegroundMaxFrameRate", 24, 360, failures)
    if bg is not None:
        check_rate_value(bg.attrib.get("value", ""), rel, cid, "BackgroundMaxFrameRate", 10, 360, failures)
    ts = root.find("./System/Physx/timestepinverse")
    if ts is not None:
        check_rate_value(ts.attrib.get("value", ""), rel, cid, "Physx.timestepinverse", 24, 360, failures)


def _validate_p18_policy(root: ET.Element, rel: str, cid: str, failures: list[dict]) -> None:
    disp = root.find("Display")
    if disp is None or root.find("Render") is None or root.find("Memory") is None or not root.attrib.get("id"):
        failures.append(fail_item("PROFILE_SCHEMA_ERROR", cid, rel, "P18RenderPolicy 缺少 id/Display/Render/Memory", "补齐必需节点。"))
        return
    tokens = [(attr, tok) for attr in ("caps", "physicsHints") for tok in disp.attrib.get(attr, "").split(",") if tok.strip()]
    for attr, token in tokens:
        check_rate_value(token, rel, cid, f"Display.{attr}", 24, 360, failures)


def validate_single_profile(repo: Path, path: Path, failures: list[dict]) -> None:
    cid, rel = "profiles_matrix_audit", path.relative_to(repo).as_posix()
    try:
        root = ET.fromstring(decode_strict_utf8(path.read_bytes()))
    except (UnicodeDecodeError, ET.ParseError) as exc:
        failures.append(fail_item("PROFILE_XML_SYNTAX_ERROR", cid, rel, f"画质档位 XML 解析失败: {exc}", f"修复 {rel} 语法。"))
        return
    if root.tag == "KritikaProfile":
        _validate_kritika_profile(root, rel, cid, failures)
    elif root.tag == "P18RenderPolicy":
        _validate_p18_policy(root, rel, cid, failures)
    elif root.tag == "Physx":
        ts = root.find("timestepinverse")
        if ts is None:
            failures.append(fail_item("PROFILE_SCHEMA_ERROR", cid, rel, "Physx 档位缺少 timestepinverse", "补齐 timestepinverse。"))
        else:
            check_rate_value(ts.attrib.get("value", ""), rel, cid, "Physx.timestepinverse", 24, 360, failures)
    else:
        failures.append(fail_item("PROFILE_UNKNOWN_ROOT", cid, rel, f"未知画质档位根节点 <{root.tag}>", "仅允许 KritikaProfile/P18RenderPolicy/Physx。"))
    scan_xml_leaks(root, rel, cid, failures)


def check_profiles_matrix(repo: Path) -> tuple[dict, list[dict]]:
    cid, failures = "profiles_matrix_audit", []
    profiles_dir = repo / "kritika_test/profiles"
    xmls = sorted(profiles_dir.rglob("*.xml")) if profiles_dir.is_dir() else []
    if not xmls:
        failures.append(fail_item("MISSING_PROFILES", cid, "kritika_test/profiles", "未找到任何画质档位 XML", "恢复配置档目录。"))
    for p in xmls:
        validate_single_profile(repo, p, failures)
    return make_check(cid, "profiles_matrix", f"核验 {len(xmls)} 份画质配置档 XML", failures), failures


def _check_launcher_sources(tools_dir: Path, cid: str, failures: list[dict]) -> None:
    src_file = tools_dir / "KritikaLauncher.sources"
    if not src_file.is_file():
        failures.append(fail_item("MISSING_SOURCES_MANIFEST", cid, "kritika_test/tools/KritikaLauncher.sources", "缺少 KritikaLauncher.sources", "恢复启动器源码清单。"))
        return
    listed = [ln.strip().replace("\\", "/") for ln in src_file.read_text(encoding="utf-8-sig").splitlines() if ln.strip() and not ln.strip().startswith("#")]
    listed_set = set(listed)
    for rel_cs in listed:
        if not (tools_dir / rel_cs).is_file():
            failures.append(fail_item("SOURCES_MISSING_CS", cid, f"kritika_test/tools/{rel_cs}", f"清单登记源文件不存在: {rel_cs}", "补回缺失 .cs 文件或更新清单。"))
    cs_main = tools_dir / "KritikaLauncher.cs"
    main_text = cs_main.read_text(encoding="utf-8-sig") if cs_main.is_file() else ""
    unregistered = [p.relative_to(tools_dir).as_posix() for p in sorted(tools_dir.rglob("*.cs")) if p.relative_to(tools_dir).as_posix() not in listed_set]
    for rel_cs in unregistered:
        ref_note = "（且被主入口 KritikaLauncher.cs 引用）" if Path(rel_cs).stem in main_text else ""
        failures.append(fail_item("SOURCES_UNREGISTERED_CS", cid, f"kritika_test/tools/{rel_cs}", f"活跃源码未登记到 KritikaLauncher.sources: {rel_cs}{ref_note}", f"将 {rel_cs} 加入 KritikaLauncher.sources。"))


def _check_overlay_sha256(repo: Path, cid: str, failures: list[dict]) -> None:
    overlay_file = repo / "overlay.sha256"
    if not overlay_file.is_file():
        failures.append(fail_item("MISSING_OVERLAY_SHA256", cid, "overlay.sha256", "缺少 overlay.sha256", "重新生成 overlay.sha256。"))
        return
    for line in overlay_file.read_text(encoding="utf-8-sig").splitlines():
        s = line.strip()
        if not s:
            continue
        parts = s.split(None, 1)
        if len(parts) != 2 or not SHA256_RE.match(parts[0].lower()):
            failures.append(fail_item("OVERLAY_SHA_FORMAT_ERROR", cid, "overlay.sha256", f"行格式非法: {s!r}", "修正为 '<sha256>  <路径>'。"))
            continue
        expected_sha, rel_target = parts[0].lower(), parts[1].strip()
        target = repo / rel_target
        if not target.is_file():
            failures.append(fail_item("OVERLAY_SHA_MISSING_FILE", cid, rel_target, f"登记文件不存在: {rel_target}", "补回文件或刷新 overlay.sha256。"))
        elif sha256_file(target) != expected_sha:
            failures.append(fail_item("OVERLAY_SHA_MISMATCH", cid, rel_target, f"overlay.sha256 哈希失配: {rel_target}", "重签 overlay.sha256 或还原意外改动。"))


def check_launcher_and_hashes(repo: Path) -> tuple[dict, list[dict]]:
    cid, failures = "launcher_sources_and_hashes", []
    tools_dir = repo / "kritika_test/tools"
    _check_launcher_sources(tools_dir, cid, failures)
    manifest = tools_dir / "KritikaLauncher.manifest"
    if not manifest.is_file():
        failures.append(fail_item("MISSING_LAUNCHER_MANIFEST", cid, "kritika_test/tools/KritikaLauncher.manifest", "缺少 KritikaLauncher.manifest", "恢复清单文件。"))
    else:
        try:
            if not ET.fromstring(decode_strict_utf8(manifest.read_bytes())).tag.endswith("assembly"):
                failures.append(fail_item("INVALID_LAUNCHER_MANIFEST", cid, "kritika_test/tools/KritikaLauncher.manifest", "Manifest 根节点非 assembly", "恢复标准 assembly manifest。"))
        except (UnicodeDecodeError, ET.ParseError) as exc:
            failures.append(fail_item("INVALID_LAUNCHER_MANIFEST", cid, "kritika_test/tools/KritikaLauncher.manifest", f"Manifest 解析失败: {exc}", "修复 XML 语法。"))
    cs_main = tools_dir / "KritikaLauncher.cs"
    pinned = PINNED_CS_RE.findall(cs_main.read_text(encoding="utf-8-sig")) if cs_main.is_file() else []
    for rel_prof, expected_sha in pinned:
        prof_path = repo / "kritika_test/profiles" / rel_prof
        if not prof_path.is_file():
            failures.append(fail_item("PINNED_PROFILE_MISSING", cid, f"kritika_test/profiles/{rel_prof}", f"固定哈希指向配置档缺失: {rel_prof}", "恢复配置档。"))
        elif sha256_file(prof_path) != expected_sha.lower():
            failures.append(fail_item("PINNED_PROFILE_SHA_MISMATCH", cid, f"kritika_test/profiles/{rel_prof}", f"启动器固定 SHA-256 失配: {rel_prof}", "同步更新固定哈希或还原配置档。"))
    _check_overlay_sha256(repo, cid, failures)
    return make_check(cid, "launcher_and_hashes", "核验启动器源码清单、Manifest、固定配置档哈希与 overlay.sha256", failures), failures


def _check_cmd_file(repo: Path, rel: str, markers: tuple[str, ...], cid: str, failures: list[dict]) -> None:
    p = repo / rel
    if not p.is_file():
        failures.append(fail_item("MISSING_CMD_SCRIPT", cid, rel, f"缺少批处理脚本: {rel}", f"恢复 {rel}。"))
        return
    raw = p.read_bytes()
    if any(b > 127 for b in raw):
        failures.append(fail_item("CMD_NON_ASCII", cid, rel, f"{rel} 含非 ASCII 字节", "批处理脚本必须保持纯 ASCII。"))
    text = raw.decode("ascii", errors="replace")
    if "\r\n" not in text or re.search(r"(?<!\r)\n|\r(?!\n)", text):
        failures.append(fail_item("CMD_NON_CRLF", cid, rel, f"{rel} 含非 CRLF 换行", "转换为 CRLF 换行。"))
    for marker in markers:
        if marker not in text:
            failures.append(fail_item("CMD_MISSING_ENTRY", cid, rel, f"{rel} 缺少入口标识 {marker!r}", f"核对 {rel} 入口。"))


def _check_ps1_file(repo: Path, rel: str, markers: tuple[str, ...], cid: str, failures: list[dict]) -> None:
    p = repo / rel
    if not p.is_file():
        failures.append(fail_item("MISSING_PS1_SCRIPT", cid, rel, f"缺少 PowerShell 脚本: {rel}", f"恢复 {rel}。"))
        return
    raw = p.read_bytes()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    if not has_bom:
        failures.append(fail_item("PS1_MISSING_UTF8_BOM", cid, rel, f"{rel} 缺少 UTF-8 BOM", "以 UTF-8 with BOM 保存 .ps1 脚本。"))
    try:
        text = (raw[3:] if has_bom else raw).decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        failures.append(fail_item("PS1_ENCODING_ERROR", cid, rel, f"{rel} 非法 UTF-8 字节: {exc}", "以严格 UTF-8 with BOM 保存。"))
        return
    if re.search(r"(?<!\r)\n|\r(?!\n)", text):
        failures.append(fail_item("PS1_NON_CRLF", cid, rel, f"{rel} 包含纯 LF 或孤立 CR 换行", "将 .ps1 换行统一为 CRLF。"))
    for marker in markers:
        if marker not in text:
            failures.append(fail_item("PS1_MISSING_ENTRY", cid, rel, f"{rel} 缺少关键符号 {marker!r}", f"核对 {rel} 入口逻辑。"))


def check_scripts_and_ast(repo: Path) -> tuple[dict, list[dict]]:
    cid, failures = "scripts_encoding_and_ast", []
    for rel, markers in CMD_ENTRIES:
        _check_cmd_file(repo, rel, markers, cid, failures)
    for rel, markers in PS1_ENTRIES:
        _check_ps1_file(repo, rel, markers, cid, failures)
    for rel in PY_RELEASE_SCRIPTS:
        p = repo / rel
        if not p.is_file():
            failures.append(fail_item("MISSING_RELEASE_PY", cid, rel, f"缺少发布套件脚本: {rel}", f"恢复 {rel}。"))
            continue
        try:
            ast.parse(decode_strict_utf8(p.read_bytes()), filename=rel)
        except (UnicodeDecodeError, SyntaxError) as exc:
            failures.append(fail_item("PY_AST_SYNTAX_ERROR", cid, rel, f"{rel} Python AST 语法校验失败: {exc}", f"修复 {rel} 语法错误。"))
    return make_check(cid, "scripts_and_ast", "核验批处理/PS1 编码与入口及发布套件 Python AST", failures), failures


def _validate_locale_entry(loc: str, entry: object, rel: str, cid: str, failures: list[dict]) -> None:
    if not isinstance(entry, dict):
        failures.append(fail_item("LANG_CATALOG_BROKEN_ENTRY", cid, rel, f"语言 {loc} 条目非对象", "修复该语言条目结构。"))
        return
    for part in ("archive", "font", "items"):
        sub = entry.get(part)
        if not isinstance(sub, dict):
            failures.append(fail_item("LANG_CATALOG_BROKEN_ENTRY", cid, rel, f"语言 {loc} 缺少 {part} 节", f"补齐 {loc}.{part}。"))
            continue
        name, size, digest = sub.get("name", ""), sub.get("bytes", 0), str(sub.get("sha256", ""))
        if not isinstance(name, str) or not name.strip() or "/" in name or "\\" in name or ".." in name:
            failures.append(fail_item("LANG_CATALOG_INVALID_NAME", cid, rel, f"{loc}.{part}.name 非法: {name!r}", "修正为合法扁平文件名。"))
        if not isinstance(size, int) or size <= 0:
            failures.append(fail_item("LANG_CATALOG_INVALID_BYTES", cid, rel, f"{loc}.{part}.bytes 非正整数: {size!r}", "修正为正整数。"))
        if not SHA256_RE.match(digest):
            failures.append(fail_item("LANG_CATALOG_INVALID_SHA256", cid, rel, f"{loc}.{part}.sha256 非法摘要: {digest!r}", "修正为 64 位小写 SHA-256。"))


def check_language_catalog(repo: Path) -> tuple[dict, list[dict], dict[str, str]]:
    cid, rel, failures, valid_locales = "language_catalog_integrity", "config/p18_language_catalog.json", [], {}
    p = repo / rel
    if not p.is_file():
        failures.append(fail_item("MISSING_LANG_CATALOG", cid, rel, "缺少语言包目录 config/p18_language_catalog.json", "恢复语言包目录文件。"))
        return make_check(cid, "language_catalog", "语言包目录缺失", failures), failures, valid_locales
    try:
        data = json.loads(decode_strict_utf8(p.read_bytes()))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        failures.append(fail_item("LANG_CATALOG_JSON_ERROR", cid, rel, f"语言包目录 JSON 解析失败: {exc}", "修复 JSON 语法。"))
        return make_check(cid, "language_catalog", "语言包目录 JSON 异常", failures), failures, valid_locales
    locales = data.get("locales") if isinstance(data, dict) else None
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(locales, dict):
        failures.append(fail_item("LANG_CATALOG_SCHEMA_ERROR", cid, rel, "缺少 version=1 或 locales 字典", "恢复标准版本 1 结构。"))
        return make_check(cid, "language_catalog", "语言包目录结构异常", failures), failures, valid_locales
    for loc in EXPECTED_LOCALES:
        if loc not in locales:
            failures.append(fail_item("LANG_CATALOG_MISSING_LOCALE", cid, rel, f"缺少语言条目: {loc}", f"补齐 {loc}。"))
    for loc, entry in locales.items():
        valid_locales[loc.casefold()] = loc
        _validate_locale_entry(loc, entry, rel, cid, failures)
    return make_check(cid, "language_catalog", f"核验语言包目录（已识别 {len(valid_locales)}/{len(EXPECTED_LOCALES)} 种语言）", failures), failures, valid_locales


def _apply_profile_in_sandbox(kt: Path, cid: str, failures: list[dict]) -> None:
    first_run = kt / "systemconfig.xml"
    shutil.copyfile(kt / "systemconfig.template.xml", first_run)
    try:
        sys_root = ET.fromstring(decode_strict_utf8(first_run.read_bytes()))
        prof_sys = ET.fromstring(decode_strict_utf8((kt / "balanced-144hz.xml").read_bytes())).find("System")
    except (UnicodeDecodeError, ET.ParseError) as exc:
        failures.append(fail_item("SANDBOX_XML_FAIL", cid, "sandbox/systemconfig.xml", f"沙盒首启 XML 生成失败: {exc}", "修复模板或画质档位 XML。"))
        return
    for child in list(prof_sys) if prof_sys is not None else []:
        old = sys_root.find(child.tag)
        if old is not None:
            sys_root.remove(old)
        sys_root.append(child)
    first_run.write_bytes(ET.tostring(sys_root, encoding="utf-8", xml_declaration=True))
    reloaded = ET.fromstring(decode_strict_utf8(first_run.read_bytes()))
    if reloaded.find("gateway/ip") is None or reloaded.find("Physx/timestepinverse") is None:
        failures.append(fail_item("SANDBOX_PROFILE_SWITCH_FAIL", cid, "sandbox/systemconfig.xml", "沙盒切换画质档位后关键节点缺失", "检查模板与画质档位 XML。"))


def run_sandbox_cold_start_smoke(repo: Path, valid_locales: dict[str, str]) -> tuple[dict, list[dict]]:
    cid, failures = "sandbox_cold_start_smoke", []
    required = tuple(repo / rel for rel in ("kritika_test/systemconfig.template.xml", "kritika_test/WorldList.xml", "kritika_test/PatchConfig.ini", "kritika_test/profiles/balanced-144hz.xml"))
    if not all(f.is_file() for f in required):
        failures.append(fail_item("SANDBOX_PREREQ_MISSING", cid, "kritika_test", "沙盒冒烟前置模板或配置档缺失", "补齐前置启动文件。"))
        return make_check(cid, "sandbox_smoke", "沙盒前置文件缺失", failures), failures
    with tempfile.TemporaryDirectory(prefix="l195-smoke-") as tmp:
        kt = Path(tmp) / "kritika_test"
        kt.mkdir(parents=True)
        for src in required:
            shutil.copyfile(src, kt / src.name)
        _apply_profile_in_sandbox(kt, cid, failures)
        lang, worlds = parse_patch_config(kt / "PatchConfig.ini", "sandbox/PatchConfig.ini", cid, failures)
        if lang and valid_locales and lang.casefold() in valid_locales:
            rebuilt = f"[Language]\r\nCurrent={valid_locales[lang.casefold()]}\r\n[World]\r\nCurrent={worlds[0] if worlds else 1}\r\n"
            (kt / "PatchConfig.ini").write_bytes(b"\xff\xfe" + rebuilt.encode("utf-16-le"))
            parse_patch_config(kt / "PatchConfig.ini", "sandbox/PatchConfig.ini", cid, failures)
    return make_check(cid, "sandbox_smoke", "零副作用临时沙盒首启、语言包规范化回写与画质档位切换冒烟完成", failures), failures


def run_gate(repo_root: Path) -> dict:
    started = time.perf_counter()
    repo = repo_root.resolve()
    c_lang, f_lang, valid_locales = check_language_catalog(repo)
    c_core, f_core = check_core_configs(repo, valid_locales)
    c_prof, f_prof = check_profiles_matrix(repo)
    c_lnch, f_lnch = check_launcher_and_hashes(repo)
    c_scrp, f_scrp = check_scripts_and_ast(repo)
    c_smok, f_smok = run_sandbox_cold_start_smoke(repo, valid_locales)
    checks = [c_core, c_prof, c_lnch, c_scrp, c_lang, c_smok]
    blocking_failures = [*f_core, *f_prof, *f_lnch, *f_scrp, *f_lang, *f_smok]
    return {
        "gate_id": GATE_ID, "status": "PASS" if not blocking_failures else "FAIL",
        "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
        "checks": checks, "blocking_failures": blocking_failures,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L195 客户端冷启动沙盒冒烟发布门禁")
    parser.add_argument("--repo-root", type=Path, default=Path("."), help="仓库根目录路径")
    parser.add_argument("--json-out", type=Path, default=None, help="可选 JSON 报告输出路径")
    args = parser.parse_args(argv)
    report = run_gate(args.repo_root)
    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
