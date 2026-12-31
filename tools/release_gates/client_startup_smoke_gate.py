# 【模块职责】L195 客户端冷启动发布门禁：执行启动器源码清单双向闭环校验与 L153 未登记符号阻断。
# 【上游入口与下游输出】供 CI/本地发布门禁 CLI 或单元测试调用；只读扫描 kritika_test/tools/ 并输出结构化裁决 JSON。
# 【线程模型与不变量】无状态纯只读文件检查，绝不修改存量源码或清单；任一清单断链或未定义符号必返回 FAIL 与非零退出码。
# 【安全修改指南（供人类与轻量 AI 阅读）】保持函数 <= 50 行与三层嵌套上限；改动路径/符号规则后须同步运行 test_l195_client_startup_smoke_gate.py。

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

GATE_NAME = "L195_CLIENT_STARTUP_SMOKE_GATE"
DRIFT_CODE = "LAUNCHER_SOURCES_DRIFT"
SOURCES_REL = Path("kritika_test") / "tools" / "KritikaLauncher.sources"
MANIFEST_REL = Path("kritika_test") / "tools" / "KritikaLauncher.manifest"
ENTRY_CS_NAME = "KritikaLauncher.cs"

NON_COMPILED_DIRS = frozenset({"docs", "doc", "stubs", "fixtures", "examples", "samples", "non_compiled"})
NON_COMPILED_SUFFIXES = (".doc.cs", ".stub.cs", ".noncompiled.cs")
NON_COMPILED_MARKERS = ("// non-compiled", "// doc-only", "// @non-compiled", "// @doc-only", "// @test-stub")

CS_STRIP_RE = re.compile(
    r'@"[^"]*(?:""[^"]*)*"|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*[\s\S]*?\*/'
)
L153_TYPE_DECL_RE = re.compile(r"\b(?:class|struct|enum|interface)\s+(L153[A-Za-z0-9_]*)\b")
L153_TYPE_REF_RE = re.compile(r"\b(L153[A-Z][A-Za-z0-9]*)\b")
DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


def _default_repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _normalize_source_entry(raw_line: str) -> tuple[str | None, str | None]:
    if "\x00" in raw_line:
        return None, f"{raw_line!r} (contains NUL byte)"
    if raw_line.startswith(("\\\\", "//", "/", "\\")) or DRIVE_PREFIX_RE.match(raw_line):
        return None, f"{raw_line} (absolute or UNC path)"
    normalized = raw_line.replace("\\", "/")
    parts = [part for part in normalized.split("/") if part != ""]
    if not parts or any(part in (".", "..") for part in parts):
        return None, f"{raw_line} (path traversal or empty segment)"
    canonical = "/".join(parts)
    if not canonical.lower().endswith(".cs"):
        return None, f"{raw_line} (not a .cs source file)"
    return canonical, None


def _is_within_root(candidate: Path, tools_root: Path) -> bool:
    try:
        resolved = candidate.resolve(strict=False)
    except OSError:
        return False
    return resolved == tools_root or tools_root in resolved.parents


def _parse_sources_file(sources_path: Path, tools_root: Path) -> dict[str, Any]:
    registered: list[str] = []
    seen_lower: set[str] = set()
    duplicates: list[str] = []
    invalid_paths: list[str] = []
    missing_sources: list[str] = []
    existing_files: list[Path] = []

    raw_text = sources_path.read_text(encoding="utf-8-sig")
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        canonical, err = _normalize_source_entry(stripped)
        if err is not None or canonical is None:
            invalid_paths.append(err or stripped)
            continue
        key = canonical.lower()
        if key in seen_lower:
            duplicates.append(canonical)
            continue
        seen_lower.add(key)
        registered.append(canonical)
        target = tools_root / Path(*canonical.split("/"))
        if not _is_within_root(target, tools_root):
            invalid_paths.append(f"{canonical} (escapes tools root)")
        elif not target.is_file():
            missing_sources.append(canonical)
        else:
            existing_files.append(target)

    return {
        "registered": registered,
        "seen_lower": seen_lower,
        "duplicates": sorted(set(duplicates)),
        "invalid_paths": sorted(set(invalid_paths)),
        "missing_sources": sorted(missing_sources),
        "existing_files": existing_files,
    }


def _is_non_compiled_cs(rel_posix: str, file_path: Path) -> bool:
    lower_rel = rel_posix.lower()
    parts = lower_rel.split("/")
    if any(part in NON_COMPILED_DIRS for part in parts[:-1]):
        return True
    if any(lower_rel.endswith(suffix) for suffix in NON_COMPILED_SUFFIXES):
        return True
    try:
        header_lines = file_path.read_text(encoding="utf-8-sig", errors="replace").splitlines()[:10]
    except OSError:
        return False
    lowered_header = "\n".join(header_lines).lower()
    return any(marker in lowered_header for marker in NON_COMPILED_MARKERS)


def _scan_active_disk_cs(tools_root: Path) -> list[str]:
    active: list[str] = []
    if not tools_root.is_dir():
        return active
    for cs_path in sorted(tools_root.rglob("*.cs")):
        if not cs_path.is_file():
            continue
        rel_posix = cs_path.relative_to(tools_root).as_posix()
        if not _is_non_compiled_cs(rel_posix, cs_path):
            active.append(rel_posix)
    return active


def _strip_cs_comments_and_strings(source_text: str) -> str:
    return CS_STRIP_RE.sub(" ", source_text)


def _find_unresolved_l153_symbols(tools_root: Path, existing_registered_files: list[Path]) -> list[str]:
    entry_path = tools_root / ENTRY_CS_NAME
    if not entry_path.is_file():
        return []
    defined_types: set[str] = set()
    for cs_file in existing_registered_files:
        cleaned = _strip_cs_comments_and_strings(cs_file.read_text(encoding="utf-8-sig", errors="replace"))
        defined_types.update(L153_TYPE_DECL_RE.findall(cleaned))
    entry_cleaned = _strip_cs_comments_and_strings(entry_path.read_text(encoding="utf-8-sig", errors="replace"))
    referenced_types = set(L153_TYPE_REF_RE.findall(entry_cleaned))
    return sorted(referenced_types - defined_types)


def _build_drift_message(details: dict[str, Any]) -> str:
    reasons: list[str] = []
    if details["missing_sources_list"]:
        reasons.append("missing KritikaLauncher.sources")
    if details["missing_manifest"]:
        reasons.append("missing KritikaLauncher.manifest")
    if details["missing_sources"]:
        reasons.append(f"{len(details['missing_sources'])} missing registered .cs file(s)")
    if details["duplicate_sources"]:
        reasons.append(f"{len(details['duplicate_sources'])} duplicate .sources entry(s)")
    if details["invalid_paths"]:
        reasons.append(f"{len(details['invalid_paths'])} invalid .sources path(s)")
    if details["unregistered_active_sources"]:
        reasons.append(f"{len(details['unregistered_active_sources'])} unregistered active .cs file(s)")
    if details["unresolved_l153_symbols"]:
        reasons.append(f"{len(details['unresolved_l153_symbols'])} unresolved L153* symbol(s)")
    return "Launcher sources closure drift detected: " + "; ".join(reasons)


def _build_blocking_failure(check_result: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": DRIFT_CODE,
        "severity": "BLOCKING",
        "message": _build_drift_message(check_result),
        "missing_sources": check_result["missing_sources"],
        "duplicate_sources": check_result["duplicate_sources"],
        "invalid_paths": check_result["invalid_paths"],
        "unregistered_sources": check_result["unregistered_active_sources"],
        "missing_manifest": check_result["missing_manifest"],
        "unresolved_symbols": check_result["unresolved_l153_symbols"],
        "suggested_sources_entries": check_result["suggested_source_lines"],
    }


def _empty_parsed_sources() -> dict[str, Any]:
    return {
        "registered": [],
        "seen_lower": set(),
        "duplicates": [],
        "invalid_paths": [],
        "missing_sources": ["KritikaLauncher.sources"],
        "existing_files": [],
    }


def verify_launcher_sources_closure(repo_root: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    root = repo_root.resolve()
    tools_root = (root / "kritika_test" / "tools").resolve()
    sources_path = root / SOURCES_REL
    manifest_path = root / MANIFEST_REL

    missing_sources_list = not sources_path.is_file()
    missing_manifest = not (manifest_path.is_file() and _is_within_root(manifest_path, tools_root))
    disk_active_cs = _scan_active_disk_cs(tools_root)
    parsed = _empty_parsed_sources() if missing_sources_list else _parse_sources_file(sources_path, tools_root)

    unregistered = sorted(rel for rel in disk_active_cs if rel.lower() not in parsed["seen_lower"])
    unresolved = _find_unresolved_l153_symbols(tools_root, parsed["existing_files"])
    has_drift = any((
        missing_sources_list,
        missing_manifest,
        parsed["missing_sources"],
        parsed["duplicates"],
        parsed["invalid_paths"],
        unregistered,
        unresolved,
    ))

    check_result = {
        "status": "FAIL" if has_drift else "PASS",
        "sources_file": SOURCES_REL.as_posix(),
        "manifest_file": MANIFEST_REL.as_posix(),
        "registered_count": len(parsed["registered"]),
        "disk_active_cs_count": len(disk_active_cs),
        "missing_sources_list": missing_sources_list,
        "missing_sources": parsed["missing_sources"],
        "duplicate_sources": parsed["duplicates"],
        "invalid_paths": parsed["invalid_paths"],
        "unregistered_active_sources": unregistered,
        "missing_manifest": missing_manifest,
        "unresolved_l153_symbols": unresolved,
        "suggested_source_lines": list(unregistered),
    }
    blocking_failures = [_build_blocking_failure(check_result)] if has_drift else []
    return check_result, blocking_failures


def run_gate(repo_root: Path) -> dict[str, Any]:
    closure_check, blocking_failures = verify_launcher_sources_closure(repo_root)
    return {
        "gate": GATE_NAME,
        "status": "FAIL" if blocking_failures else "PASS",
        "repo_root": str(repo_root.resolve()),
        "checks": {
            "launcher_sources_closure": closure_check,
        },
        "blocking_failures": blocking_failures,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L195 client startup smoke release gate.")
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=_default_repo_root(),
        help="Repository root directory (defaults to current repository).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write the verdict JSON report.",
    )
    args = parser.parse_args(argv)
    verdict = run_gate(args.repo_root)
    rendered = json.dumps(verdict, ensure_ascii=False, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if verdict["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
