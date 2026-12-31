#!/usr/bin/env python3
"""
职责：在 L195 冷启动发布门禁中只读校验启动器固定配置档双表哈希与根目录 overlay.sha256 完整性，阻断漂移与篡改。
上下游：上游读取 KritikaLauncher.cs、L153_ManifestVerifier.cs、kritika_test/profiles 与 overlay.sha256；下游供 CI/人工发版门禁及 test_l195_client_startup_smoke_gate.py 调用。
线程不变量：全程只读且无全局可变状态，不修改任何源码、配置档或清单文件，严格遵守 200 路并发零冲突写锁。
修改后的验证方法：运行 python3 tools/release_gates/client_startup_smoke_gate.py --repo-root . 与 python3 -m unittest tools/release_gates/test_l195_client_startup_smoke_gate.py -v。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

LAUNCHER_REL = "kritika_test/tools/KritikaLauncher.cs"
VERIFIER_REL = "kritika_test/tools/L153_ManifestVerifier.cs"
PROFILES_REL = "kritika_test/profiles"
OVERLAY_MANIFEST_REL = "overlay.sha256"
SYSTEMCONFIG_REL = "kritika_test/systemconfig.xml"
SYSTEMCONFIG_TEMPLATE_REL = "tools/templates/systemconfig.xml"
LAUNCHER_TOOLS_REL = "kritika_test/tools"

_HASH_CHUNK_BYTES = 65536
_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
_OVERLAY_LINE_RE = re.compile(r"^([a-f0-9]{64})  (.+)$")
_OVERLAY_TREE_RE = re.compile(r"^(kritika_test|Resource)/.+$")
_CS_ENTRY_RE = re.compile(r'\{\s*"([^"]+)"\s*,\s*"([^"]+)"\s*\}')


def compute_sha256(file_path: Path) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        while True:
            chunk = handle.read(_HASH_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def is_safe_rel_path(rel_path: str) -> bool:
    if not rel_path or rel_path.startswith("/") or "\\" in rel_path or ":" in rel_path:
        return False
    parts = rel_path.split("/")
    return all(part not in ("", ".", "..") for part in parts)


def resolve_safe_child(root: Path, rel_path: str) -> tuple[Path | None, str | None]:
    if not is_safe_rel_path(rel_path):
        return None, f"unsafe_relative_path: {rel_path}"
    current = root
    for part in rel_path.split("/"):
        current = current / part
        if current.is_symlink():
            return None, f"symlink_denied: {rel_path}"
    return current, None


def extract_csharp_method_body(source_text: str, method_name: str) -> str | None:
    pattern = re.compile(rf"\b{re.escape(method_name)}\s*\(\s*\)\s*\{{")
    match = pattern.search(source_text)
    if match is None:
        return None
    brace_start = match.end() - 1
    depth = 0
    for idx in range(brace_start, len(source_text)):
        ch = source_text[idx]
        if ch == "{":
            depth += 1
            continue
        if ch != "}":
            continue
        depth -= 1
        if depth == 0:
            return source_text[brace_start : idx + 1]
    return None


def parse_csharp_hash_table(
    source_path: Path,
    method_name: str,
) -> tuple[dict[str, str], list[str]]:
    errors: list[str] = []
    if not source_path.is_file():
        return {}, [f"missing_source: {source_path}"]
    text = source_path.read_text(encoding="utf-8-sig")
    body = extract_csharp_method_body(text, method_name)
    if body is None:
        return {}, [f"method_not_found: {method_name} in {source_path.name}"]
    table: dict[str, str] = {}
    seen_lower: dict[str, str] = {}
    for rel_path, sha_value in _CS_ENTRY_RE.findall(body):
        lower_key = rel_path.lower()
        if lower_key in seen_lower:
            errors.append(f"duplicate_key: {rel_path} in {method_name}")
            continue
        if not _SHA256_RE.match(sha_value):
            errors.append(f"invalid_sha256: {rel_path}={sha_value} in {method_name}")
        seen_lower[lower_key] = rel_path
        table[rel_path] = sha_value
    if not table:
        errors.append(f"empty_hash_table: {method_name} in {source_path.name}")
    return table, errors


def _compare_source_tables(
    launcher_table: dict[str, str],
    verifier_table: dict[str, str],
) -> list[dict[str, Any]]:
    drift: list[dict[str, Any]] = []
    all_keys = sorted(set(launcher_table) | set(verifier_table))
    for key in all_keys:
        in_launcher = launcher_table.get(key)
        in_verifier = verifier_table.get(key)
        if in_launcher != in_verifier:
            drift.append(
                {
                    "path": key,
                    "launcher_sha256": in_launcher,
                    "verifier_sha256": in_verifier,
                }
            )
    return drift


def _verify_profile_files(
    repo_root: Path,
    expected_table: dict[str, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    mismatches: list[dict[str, Any]] = []
    missing_files: list[dict[str, Any]] = []
    errors: list[str] = []
    profiles_root = repo_root / PROFILES_REL
    for rel_path in sorted(expected_table):
        expected_sha = expected_table[rel_path]
        repo_path = f"{PROFILES_REL}/{rel_path}"
        target, err = resolve_safe_child(profiles_root, rel_path)
        if err is not None or target is None:
            errors.append(err or f"invalid_path: {rel_path}")
            continue
        if not target.is_file():
            missing_files.append(
                {
                    "path": rel_path,
                    "repo_path": repo_path,
                    "expected_sha256": expected_sha,
                    "actual_sha256": None,
                }
            )
            continue
        actual_sha = compute_sha256(target)
        if actual_sha != expected_sha:
            mismatches.append(
                {
                    "path": rel_path,
                    "repo_path": repo_path,
                    "expected_sha256": expected_sha,
                    "actual_sha256": actual_sha,
                }
            )
    return mismatches, missing_files, errors


def check_pinned_profile_hashes(repo_root: Path) -> dict[str, Any]:
    launcher_table, launcher_errors = parse_csharp_hash_table(
        repo_root / LAUNCHER_REL, "BuildPinnedProfiles"
    )
    verifier_table, verifier_errors = parse_csharp_hash_table(
        repo_root / VERIFIER_REL, "CreateDefaultProfileHashes"
    )
    table_drift = _compare_source_tables(launcher_table, verifier_table)
    combined = dict(verifier_table)
    combined.update(launcher_table)
    mismatches, missing_files, file_errors = _verify_profile_files(repo_root, combined)
    errors = launcher_errors + verifier_errors + file_errors
    ok = not (errors or table_drift or missing_files or mismatches)
    return {
        "ok": ok,
        "launcher_source": LAUNCHER_REL,
        "verifier_source": VERIFIER_REL,
        "launcher_count": len(launcher_table),
        "verifier_count": len(verifier_table),
        "mismatch_count": len(mismatches),
        "missing_count": len(missing_files),
        "table_drift_count": len(table_drift),
        "mismatches": mismatches,
        "missing_files": missing_files,
        "table_drift": table_drift,
        "errors": errors,
    }


def _resolve_overlay_source(repo_root: Path, rel_path: str) -> tuple[str, Path | None, str | None]:
    source_rel = SYSTEMCONFIG_TEMPLATE_REL if rel_path == SYSTEMCONFIG_REL else rel_path
    target, err = resolve_safe_child(repo_root, source_rel)
    return source_rel, target, err


def _find_unlisted_launcher_sources(repo_root: Path, listed_paths: set[str]) -> list[str]:
    tools_dir = repo_root / LAUNCHER_TOOLS_REL
    if not tools_dir.is_dir():
        return []
    unlisted: list[str] = []
    for path in sorted(tools_dir.rglob("*.cs")):
        if not path.is_file():
            continue
        rel_path = path.relative_to(repo_root).as_posix()
        if rel_path not in listed_paths:
            unlisted.append(rel_path)
    return unlisted


def _parse_overlay_manifest(
    manifest_path: Path,
) -> tuple[list[tuple[str, str]], list[str], list[dict[str, Any]]]:
    entries: list[tuple[str, str]] = []
    duplicates: list[str] = []
    invalid_lines: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line_no, raw_line in enumerate(manifest_path.read_text(encoding="utf-8").splitlines(), 1):
        match = _OVERLAY_LINE_RE.match(raw_line)
        if match is None:
            invalid_lines.append({"line": line_no, "content": raw_line})
            continue
        expected_sha, rel_path = match.group(1), match.group(2)
        if not _OVERLAY_TREE_RE.match(rel_path) or not is_safe_rel_path(rel_path):
            invalid_lines.append({"line": line_no, "content": raw_line})
            continue
        if rel_path in seen:
            duplicates.append(rel_path)
            continue
        seen.add(rel_path)
        entries.append((rel_path, expected_sha))
    return entries, duplicates, invalid_lines


def _verify_overlay_entries(
    repo_root: Path,
    entries: list[tuple[str, str]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    mismatches: list[dict[str, Any]] = []
    missing_files: list[dict[str, Any]] = []
    errors: list[str] = []
    for rel_path, expected_sha in entries:
        source_rel, target, err = _resolve_overlay_source(repo_root, rel_path)
        if err is not None or target is None:
            errors.append(err or f"invalid_path: {rel_path}")
            continue
        if not target.is_file():
            missing_files.append(
                {
                    "path": rel_path,
                    "source_path": source_rel,
                    "expected_sha256": expected_sha,
                    "actual_sha256": None,
                }
            )
            continue
        actual_sha = compute_sha256(target)
        if actual_sha != expected_sha:
            mismatches.append(
                {
                    "path": rel_path,
                    "source_path": source_rel,
                    "expected_sha256": expected_sha,
                    "actual_sha256": actual_sha,
                }
            )
    return mismatches, missing_files, errors


def check_overlay_sha256(repo_root: Path) -> dict[str, Any]:
    manifest_path = repo_root / OVERLAY_MANIFEST_REL
    if not manifest_path.is_file():
        return {
            "ok": False,
            "manifest_path": OVERLAY_MANIFEST_REL,
            "entry_count": 0,
            "mismatch_count": 0,
            "missing_count": 0,
            "duplicate_count": 0,
            "invalid_line_count": 0,
            "unlisted_launcher_source_count": 0,
            "mismatches": [],
            "missing_files": [],
            "duplicates": [],
            "invalid_lines": [],
            "unlisted_launcher_sources": [],
            "errors": [f"missing_manifest: {OVERLAY_MANIFEST_REL}"],
        }
    entries, duplicates, invalid_lines = _parse_overlay_manifest(manifest_path)
    mismatches, missing_files, errors = _verify_overlay_entries(repo_root, entries)
    if not entries:
        errors.append("empty_overlay_manifest")
    listed_paths = {rel_path for rel_path, _ in entries}
    unlisted_sources = _find_unlisted_launcher_sources(repo_root, listed_paths)
    ok = not (errors or duplicates or invalid_lines or missing_files or mismatches)
    return {
        "ok": ok,
        "manifest_path": OVERLAY_MANIFEST_REL,
        "entry_count": len(entries),
        "mismatch_count": len(mismatches),
        "missing_count": len(missing_files),
        "duplicate_count": len(duplicates),
        "invalid_line_count": len(invalid_lines),
        "unlisted_launcher_source_count": len(unlisted_sources),
        "mismatches": mismatches,
        "missing_files": missing_files,
        "duplicates": duplicates,
        "invalid_lines": invalid_lines,
        "unlisted_launcher_sources": unlisted_sources,
        "errors": errors,
    }


def build_refresh_manifest(
    pinned_result: dict[str, Any],
    overlay_result: dict[str, Any],
) -> dict[str, Any]:
    pinned_updates = {
        item["path"]: item["actual_sha256"]
        for item in pinned_result["mismatches"]
        if item.get("actual_sha256")
    }
    overlay_updates = [
        f'{item["actual_sha256"]}  {item["path"]}'
        for item in overlay_result["mismatches"]
        if item.get("actual_sha256")
    ]
    return {
        "pinned_profiles": pinned_updates,
        "overlay_lines": overlay_updates,
    }


def run_gate(repo_root: Path) -> dict[str, Any]:
    resolved_root = repo_root.resolve()
    pinned_result = check_pinned_profile_hashes(resolved_root)
    overlay_result = check_overlay_sha256(resolved_root)
    ok = bool(pinned_result["ok"] and overlay_result["ok"])
    return {
        "gate": "l195_client_startup_smoke_gate",
        "repo_root": str(resolved_root),
        "ok": ok,
        "checks": {
            "pinned_profile_hashes": pinned_result,
            "overlay_sha256": overlay_result,
        },
        "refresh_manifest": build_refresh_manifest(pinned_result, overlay_result),
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="L195 cold-start release gate for pinned profile hashes and overlay.sha256."
    )
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Path to the kritika123 repository root (default: current directory).",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Optional file path to also write the JSON report.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = run_gate(Path(args.repo_root))
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    print(rendered)
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(rendered + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
