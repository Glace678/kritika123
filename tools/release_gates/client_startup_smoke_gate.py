"""【模块职责】L195 客户端首启发布门禁，强校验脚本 BOM/CRLF、核心 XML 模板护栏、诊断配置区分与语言目录大小写沙盒闭环。
【上游入口与下游输出】只读扫描仓库 kritika_test/、tools/templates/、tools/p18_release/ 与 config/p18_language_catalog.json；输出结构化 JSON/文本报告与退出码。
【线程模型与不变量】无状态只读校验仓库文件，语言切换冒烟仅写入进程独享临时沙盒目录，不修改任何仓库存量文件。
【安全修改指南】禁止放宽 UTF-8 BOM、严格 CRLF、默认模板三方字节一致、诊断配置回环地址或 16 语言 SHA-256 强校验；修改后运行 test_l195_client_startup_smoke_gate.py。
"""

from __future__ import annotations

import argparse
import ast
import ipaddress
import json
from pathlib import Path
import re
import sys
import tempfile
import xml.etree.ElementTree as ET

UTF8_BOM = b"\xef\xbb\xbf"
UTF16LE_BOM = b"\xff\xfe"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
CHCP_UTF8_RE = re.compile(r"^\s*chcp\s+65001\s*>\s*nul\b", re.IGNORECASE)
CURRENT_LINE_RE = re.compile(
    r"^([ \t]*Current[ \t]*=[ \t]*)([A-Za-z0-9_-]+)([ \t]*(?:\r?\n|\r)?)$",
    re.IGNORECASE,
)

REQUIRED_PS1_FILES = (
    "kritika_test/start-local-game.ps1",
    "kritika_test/diagnose-local-env.ps1",
)
REQUIRED_CMD_FILES = (
    "kritika_test/启动游戏.cmd",
    "kritika_test/启动服务端.cmd",
    "kritika_test/画面设置.cmd",
)
RELEASE_PY_FILES = (
    "tools/p18_release/assemble_kit.py",
    "tools/p18_release/isolated_installer.py",
)
DEFAULT_XML_TEMPLATES = (
    "kritika_test/systemconfig.xml",
    "kritika_test/systemconfig.template.xml",
    "tools/templates/systemconfig.xml",
)
DIAG_XML_PATH = "kritika_test/systemconfig.diag.xml"
PATCH_CONFIG_PATH = "kritika_test/PatchConfig.ini"
LANGUAGE_CATALOG_PATH = "config/p18_language_catalog.json"

DEFAULT_XML_SECTIONS = (
    "publisher",
    "publisher_tencent",
    "antihacking",
    "dev",
    "gateway",
    "Graphics",
    "Cache",
    "errorReportingSystem",
    "logging",
    "lua",
    "sdb",
    "audio",
    "camera",
    "autologin",
    "resource",
    "ui",
    "window",
)
DIAG_ONLY_OMITTED_SECTIONS = ("Graphics", "Cache", "errorReportingSystem")
DIAG_CORE_SECTIONS = tuple(
    sec for sec in DEFAULT_XML_SECTIONS if sec not in DIAG_ONLY_OMITTED_SECTIONS
)
EXPECTED_LOCALE_COUNT = 16


def _count_bad_newlines(raw: bytes) -> tuple[int, int, int]:
    crlf = raw.count(b"\r\n")
    stripped = raw.replace(b"\r\n", b"")
    return crlf, stripped.count(b"\n"), stripped.count(b"\r")


def _is_loopback_host(host: str) -> bool:
    cleaned = host.strip()
    if not cleaned or "://" in cleaned or re.search(r"[\s/@?#]", cleaned):
        return False
    if cleaned.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def _validate_ps1_file(path: Path, rel: str) -> list[str]:
    errors: list[str] = []
    raw = path.read_bytes()
    if not raw.startswith(UTF8_BOM):
        errors.append(f"{rel}: 缺少 UTF-8 BOM (ef bb bf)")
        body = raw
    else:
        body = raw[len(UTF8_BOM):]
    try:
        body.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        errors.append(f"{rel}: 非严格 UTF-8 编码 ({exc})")
    crlf, lone_lf, lone_cr = _count_bad_newlines(body)
    if lone_lf > 0 or lone_cr > 0:
        errors.append(f"{rel}: 存在非 CRLF 换行 (lone_lf={lone_lf}, lone_cr={lone_cr}, crlf={crlf})")
    elif body and crlf == 0:
        errors.append(f"{rel}: 缺少 CRLF 换行")
    return errors


def _validate_cmd_file(path: Path, rel: str) -> list[str]:
    errors: list[str] = []
    raw = path.read_bytes()
    if raw.startswith(UTF8_BOM):
        errors.append(f"{rel}: .cmd 脚本不应包含 UTF-8 BOM")
    crlf, lone_lf, lone_cr = _count_bad_newlines(raw)
    if lone_lf > 0 or lone_cr > 0 or crlf == 0:
        errors.append(f"{rel}: .cmd 必须严格使用 CRLF (lone_lf={lone_lf}, lone_cr={lone_cr}, crlf={crlf})")
    if raw.isascii():
        return errors
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        errors.append(f"{rel}: 非 ASCII .cmd 必须为严格 UTF-8 ({exc})")
        return errors
    seen_chcp = False
    for line in text.split("\r\n"):
        if CHCP_UTF8_RE.match(line):
            seen_chcp = True
            continue
        if not line.isascii() and not seen_chcp:
            errors.append(f"{rel}: 含非 ASCII 内容但前置缺少 chcp 65001 >nul")
            break
    return errors


def check_scripts_and_ast(repo_root: Path) -> dict:
    errors: list[str] = []
    kritika_dir = repo_root / "kritika_test"
    ps1_files = sorted(kritika_dir.rglob("*.ps1")) if kritika_dir.is_dir() else []
    cmd_files = sorted(kritika_dir.rglob("*.cmd")) if kritika_dir.is_dir() else []
    if not ps1_files:
        errors.append("kritika_test/ 下未发现任何 .ps1 脚本")
    if not cmd_files:
        errors.append("kritika_test/ 下未发现任何 .cmd 脚本")
    for req in REQUIRED_PS1_FILES + REQUIRED_CMD_FILES:
        if not (repo_root / req).is_file():
            errors.append(f"缺少必需脚本: {req}")
    for p in ps1_files:
        errors.extend(_validate_ps1_file(p, p.relative_to(repo_root).as_posix()))
    for p in cmd_files:
        errors.extend(_validate_cmd_file(p, p.relative_to(repo_root).as_posix()))
    for rel in RELEASE_PY_FILES:
        py_path = repo_root / rel
        if not py_path.is_file():
            errors.append(f"缺少必需发布脚本: {rel}")
            continue
        try:
            ast.parse(py_path.read_text(encoding="utf-8"), filename=rel)
        except (UnicodeDecodeError, SyntaxError) as exc:
            errors.append(f"{rel}: Python AST 语法校验失败 ({exc})")
    return {
        "name": "scripts_encoding_and_ast",
        "ok": not errors,
        "ps1_count": len(ps1_files),
        "cmd_count": len(cmd_files),
        "errors": errors,
    }


def _check_xml_loopback(root: ET.Element, rel: str) -> list[str]:
    errors: list[str] = []
    endpoints = (
        ("publisher_tencent/serverip", "publisher_tencent/serverport"),
        ("gateway/ip", "gateway/port"),
    )
    for host_path, port_path in endpoints:
        host_node = root.find(host_path)
        port_node = root.find(port_path)
        host = host_node.attrib.get("value", "") if host_node is not None else ""
        port = port_node.attrib.get("value", "") if port_node is not None else ""
        if not _is_loopback_host(host):
            errors.append(f"{rel}: {host_path} 非回环地址 ({host!r})")
        if not port.isdigit() or not (1 <= int(port) <= 65535):
            errors.append(f"{rel}: {port_path} 端口非法 ({port!r})")
    return errors


def _parse_xml_strict(raw: bytes, rel: str, require_bom: bool) -> tuple[ET.Element | None, list[str]]:
    errors: list[str] = []
    has_bom = raw.startswith(UTF8_BOM)
    if require_bom and not has_bom:
        errors.append(f"{rel}: 默认主模板必须携带 UTF-8 BOM")
    body = raw[len(UTF8_BOM):] if has_bom else raw
    try:
        text = body.decode("utf-8", errors="strict")
        root = ET.fromstring(text)
    except (UnicodeDecodeError, ET.ParseError) as exc:
        errors.append(f"{rel}: XML 解析或 UTF-8 解码失败 ({exc})")
        return None, errors
    if root.tag != "config":
        errors.append(f"{rel}: 根节点必须为 <config>，实际为 <{root.tag}>")
        return None, errors
    return root, errors


def check_xml_templates(repo_root: Path) -> dict:
    errors: list[str] = []
    template_bytes: dict[str, bytes] = {}
    for rel in DEFAULT_XML_TEMPLATES:
        path = repo_root / rel
        if not path.is_file():
            errors.append(f"缺失默认首启模板（阻断）: {rel}")
        else:
            template_bytes[rel] = path.read_bytes()
    if len(template_bytes) == len(DEFAULT_XML_TEMPLATES):
        first_rel = DEFAULT_XML_TEMPLATES[0]
        baseline = template_bytes[first_rel]
        for rel in DEFAULT_XML_TEMPLATES[1:]:
            if template_bytes[rel] != baseline:
                errors.append(f"{rel}: 与 {first_rel} 字节不一致")
        root, parse_errs = _parse_xml_strict(baseline, first_rel, require_bom=True)
        errors.extend(parse_errs)
        if root is not None:
            present = {child.tag for child in root}
            missing = [sec for sec in DEFAULT_XML_SECTIONS if sec not in present]
            if missing:
                errors.append(f"{first_rel}: 缺少必需配置节 {missing}")
            errors.extend(_check_xml_loopback(root, first_rel))
    diag_path = repo_root / DIAG_XML_PATH
    if not diag_path.is_file():
        errors.append(f"缺失诊断配置文件: {DIAG_XML_PATH}")
    else:
        diag_raw = diag_path.read_bytes()
        diag_root, diag_errs = _parse_xml_strict(diag_raw, DIAG_XML_PATH, require_bom=False)
        errors.extend(diag_errs)
        if diag_root is not None:
            diag_present = {child.tag for child in diag_root}
            missing_core = [sec for sec in DIAG_CORE_SECTIONS if sec not in diag_present]
            if missing_core:
                errors.append(f"{DIAG_XML_PATH}: 缺少诊断核心配置节 {missing_core}")
            errors.extend(_check_xml_loopback(diag_root, DIAG_XML_PATH))
    return {"name": "xml_templates_and_diag_guardrail", "ok": not errors, "errors": errors}


def _parse_patch_config(raw: bytes) -> tuple[str | None, list[str]]:
    errors: list[str] = []
    if len(raw) < 4 or len(raw) % 2 != 0 or not raw.startswith(UTF16LE_BOM):
        return None, [f"{PATCH_CONFIG_PATH}: 缺少有效 UTF-16LE BOM (ff fe)"]
    try:
        text = raw[2:].decode("utf-16-le", errors="strict")
    except UnicodeDecodeError as exc:
        return None, [f"{PATCH_CONFIG_PATH}: UTF-16LE 解码失败 ({exc})"]
    stripped = text.replace("\r\n", "")
    if "\n" in stripped or "\r" in stripped or "\r\n" not in text:
        errors.append(f"{PATCH_CONFIG_PATH}: 必须严格使用 CRLF 换行")
    in_language = False
    found_locales: list[str] = []
    for line in text.splitlines(keepends=True):
        label = line.strip()
        if label.startswith("[") and label.endswith("]"):
            in_language = label.casefold() == "[language]"
            continue
        if in_language:
            match = CURRENT_LINE_RE.fullmatch(line)
            if match:
                found_locales.append(match.group(2))
    if len(found_locales) != 1:
        errors.append(f"{PATCH_CONFIG_PATH}: 必须包含且仅包含一个 [Language] Current 条目")
        return None, errors
    return found_locales[0], errors


def _validate_catalog(catalog_path: Path) -> tuple[dict[str, str], list[str]]:
    errors: list[str] = []
    if not catalog_path.is_file():
        return {}, [f"缺失语言目录文件: {LANGUAGE_CATALOG_PATH}"]
    try:
        data = json.loads(catalog_path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {}, [f"{LANGUAGE_CATALOG_PATH}: JSON 解析失败 ({exc})"]
    locales = data.get("locales")
    if not isinstance(locales, dict) or len(locales) != EXPECTED_LOCALE_COUNT:
        count = len(locales) if isinstance(locales, dict) else 0
        errors.append(f"{LANGUAGE_CATALOG_PATH}: locales 必须为 {EXPECTED_LOCALE_COUNT} 个语言键，实际 {count}")
        return {}, errors
    casefold_map: dict[str, str] = {}
    for locale_key, entry in locales.items():
        folded = locale_key.casefold()
        if folded in casefold_map:
            errors.append(f"{LANGUAGE_CATALOG_PATH}: 存在大小写冲突键 {locale_key!r}")
        casefold_map[folded] = locale_key
        if not isinstance(entry, dict):
            errors.append(f"{LANGUAGE_CATALOG_PATH}: {locale_key} 条目非对象")
            continue
        for field in ("archive", "font", "items"):
            item = entry.get(field)
            if not isinstance(item, dict):
                errors.append(f"{LANGUAGE_CATALOG_PATH}: {locale_key}.{field} 缺失或非对象")
                continue
            name = item.get("name")
            size = item.get("bytes")
            sha = item.get("sha256")
            if not isinstance(name, str) or not name.strip():
                errors.append(f"{LANGUAGE_CATALOG_PATH}: {locale_key}.{field}.name 非法")
            if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
                errors.append(f"{LANGUAGE_CATALOG_PATH}: {locale_key}.{field}.bytes 必须为正整数 ({size!r})")
            if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha):
                errors.append(f"{LANGUAGE_CATALOG_PATH}: {locale_key}.{field}.sha256 格式非法 ({sha!r})")
    return casefold_map, errors


def _sandbox_language_roundtrip(raw: bytes, canonical_locale: str) -> list[str]:
    text = raw[2:].decode("utf-16-le", errors="strict")
    lines = text.splitlines(keepends=True)
    in_language = False
    replaced = False
    for idx, line in enumerate(lines):
        label = line.strip()
        if label.startswith("[") and label.endswith("]"):
            in_language = label.casefold() == "[language]"
            continue
        if in_language:
            match = CURRENT_LINE_RE.fullmatch(line)
            if match:
                lines[idx] = match.group(1) + canonical_locale.lower() + match.group(3)
                replaced = True
                break
    if not replaced:
        return ["沙盒语言回写失败: 未定位到 [Language] Current 行"]
    updated = UTF16LE_BOM + "".join(lines).encode("utf-16-le")
    with tempfile.TemporaryDirectory(prefix="l195-lang-smoke-") as tmp:
        sandbox_ini = Path(tmp) / "PatchConfig.ini"
        sandbox_ini.write_bytes(updated)
        reread = sandbox_ini.read_bytes()
    locale_after, errs = _parse_patch_config(reread)
    if errs:
        return [f"沙盒回读校验失败: {err}" for err in errs]
    if locale_after != canonical_locale.lower():
        return [f"沙盒回读语言不匹配: 期望 {canonical_locale.lower()!r}, 实际 {locale_after!r}"]
    return []


def check_language_and_patch_config(repo_root: Path) -> dict:
    errors: list[str] = []
    patch_path = repo_root / PATCH_CONFIG_PATH
    if not patch_path.is_file():
        return {
            "name": "language_catalog_and_patch_config",
            "ok": False,
            "errors": [f"缺失配置文件: {PATCH_CONFIG_PATH}"],
        }
    raw = patch_path.read_bytes()
    current_locale, patch_errs = _parse_patch_config(raw)
    errors.extend(patch_errs)
    casefold_map, catalog_errs = _validate_catalog(repo_root / LANGUAGE_CATALOG_PATH)
    errors.extend(catalog_errs)
    canonical_locale = None
    if current_locale is not None and casefold_map:
        canonical_locale = casefold_map.get(current_locale.casefold())
        if canonical_locale is None:
            errors.append(
                f"PatchConfig.ini Current={current_locale!r} 在 {LANGUAGE_CATALOG_PATH} 的 16 个语言键中无大小写无关匹配"
            )
        elif not patch_errs:
            errors.extend(_sandbox_language_roundtrip(raw, canonical_locale))
    return {
        "name": "language_catalog_and_patch_config",
        "ok": not errors,
        "patch_current": current_locale,
        "canonical_locale": canonical_locale,
        "catalog_locale_count": len(casefold_map),
        "errors": errors,
    }


def run_gate(repo_root: Path) -> dict:
    checks = [
        check_scripts_and_ast(repo_root),
        check_xml_templates(repo_root),
        check_language_and_patch_config(repo_root),
    ]
    return {
        "gate": "L195_client_startup_smoke_gate",
        "repo_root": str(repo_root),
        "ok": all(item["ok"] for item in checks),
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L195 客户端首启脚本/模板/语言目录强校验门禁")
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="仓库根目录路径（默认自动定位当前仓库）",
    )
    parser.add_argument("--json", action="store_true", help="输出结构化 JSON 报告")
    args = parser.parse_args(argv)
    report = run_gate(args.repo_root.resolve())
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        status = "PASS" if report["ok"] else "FAIL"
        print(f"[L195] {status}: {report['repo_root']}")
        for item in report["checks"]:
            mark = "PASS" if item["ok"] else "FAIL"
            print(f"  - {item['name']}: {mark}")
            for err in item["errors"]:
                print(f"      * {err}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
