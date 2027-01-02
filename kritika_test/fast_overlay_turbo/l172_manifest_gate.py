#!/usr/bin/env python3
"""
职责：校验与刷新 kritika_test/fast_overlay_turbo 的独立 SHA-256 锁定清单，阻断篡改、删除与未登记文件注入。
上下游：上游读取 turbo_sha256_lock.json 与目录内全部资产；下游供 CI/人工发版门禁及 test_l172_manifest_sha256.py 调用。
线程不变量：校验路径完全只读且无全局可变状态，可安全并发；--refresh 仅在单发版窗口写回锁文件，不修改任何 XML 或 overlay.sha256。
修改后的验证方法：执行 python3 kritika_test/fast_overlay_turbo/l172_manifest_gate.py --verify 与 unittest 套件并复核 sha256sum -c overlay.sha256。
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import fnmatch
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from l172_fs_guard import find_symlink_component, safe_walk_directory

SCHEMA_VERSION = "kritika-turbo-sha256-lock.v1"
DEFAULT_LOCK_FILENAME = "turbo_sha256_lock.json"
DEFAULT_ALLOW_EXTRA_PATTERNS: tuple[str, ...] = (
    "l172_*.py",
    "test_l172_*.py",
    "turbo_sha256_lock.json",
    "__pycache__/",
)
_HASH_CHUNK_BYTES = 65536


@dataclass(frozen=True)
class AuditIssue:
    path: str
    kind: str
    message: str
    expected_sha256: str | None = None
    actual_sha256: str | None = None
    expected_bytes: int | None = None
    actual_bytes: int | None = None


@dataclass(frozen=True)
class ManifestAuditResult:
    ok: bool
    turbo_dir: Path
    lock_path: Path
    checked_files: int
    xml_files_checked: int
    issues: tuple[AuditIssue, ...]

    def format_report(self) -> str:
        if self.ok:
            return (
                f"[PASS] L172 turbo SHA-256 lock verified: "
                f"{self.checked_files} files ({self.xml_files_checked} XML) "
                f"in {self.turbo_dir}"
            )
        lines = [
            f"[FAIL] L172 turbo SHA-256 lock check failed with "
            f"{len(self.issues)} issue(s) in {self.turbo_dir}:"
        ]
        for issue in self.issues:
            lines.append(f"  - [{issue.kind}] {issue.path}: {issue.message}")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "turbo_dir": str(self.turbo_dir),
            "lock_path": str(self.lock_path),
            "checked_files": self.checked_files,
            "xml_files_checked": self.xml_files_checked,
            "issues": [asdict(issue) for issue in self.issues],
        }


def compute_file_digest(file_path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    total_bytes = 0
    with file_path.open("rb") as handle:
        while True:
            chunk = handle.read(_HASH_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
            total_bytes += len(chunk)
    return digest.hexdigest(), total_bytes


def _is_safe_rel_path(rel_path: str) -> bool:
    if not rel_path or rel_path.startswith("/") or "\\" in rel_path:
        return False
    parts = rel_path.split("/")
    return all(part not in ("", ".", "..") for part in parts)


def _matches_allow_pattern(rel_path: str, pattern: str) -> bool:
    if pattern.endswith("/"):
        return rel_path.startswith(pattern)
    if "/" not in pattern:
        return "/" not in rel_path and fnmatch.fnmatchcase(rel_path, pattern)
    return fnmatch.fnmatchcase(rel_path, pattern)


def _is_allowed_extra(rel_path: str, patterns: tuple[str, ...]) -> bool:
    return any(_matches_allow_pattern(rel_path, pat) for pat in patterns)


def _load_lock_document(
    lock_path: Path,
) -> tuple[dict[str, Any] | None, AuditIssue | None]:
    if not lock_path.is_file():
        return None, AuditIssue(
            path=lock_path.name,
            kind="invalid_lock",
            message=f"Lock file not found: {lock_path}",
        )
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, AuditIssue(
            path=lock_path.name,
            kind="invalid_lock",
            message=f"Failed to parse lock file: {exc}",
        )
    if not isinstance(data, dict) or data.get("schema") != SCHEMA_VERSION:
        return None, AuditIssue(
            path=lock_path.name,
            kind="invalid_lock",
            message=f"Expected schema {SCHEMA_VERSION!r}",
        )
    return data, None


def _parse_lock_sections(
    data: dict[str, Any], lock_name: str
) -> tuple[dict[str, Any], tuple[str, ...], list[AuditIssue]]:
    issues: list[AuditIssue] = []
    files_map = data.get("files")
    if not isinstance(files_map, dict) or not files_map:
        issues.append(
            AuditIssue(
                path=lock_name,
                kind="invalid_lock",
                message="Lock field 'files' must be a non-empty object",
            )
        )
        files_map = {}
    raw_patterns = data.get("allow_extra_patterns", [])
    if not isinstance(raw_patterns, list) or not all(
        isinstance(item, str) for item in raw_patterns
    ):
        issues.append(
            AuditIssue(
                path=lock_name,
                kind="invalid_lock",
                message="Lock field 'allow_extra_patterns' must be a list of strings",
            )
        )
        raw_patterns = []
    return files_map, tuple(raw_patterns), issues


def _parse_expected_entry(
    rel_path: str, meta: Any
) -> tuple[str | None, int | None, AuditIssue | None]:
    if not _is_safe_rel_path(rel_path):
        return None, None, AuditIssue(
            path=rel_path,
            kind="invalid_lock",
            message="Unsafe relative path in lock file",
        )
    if not isinstance(meta, dict):
        return None, None, AuditIssue(
            path=rel_path,
            kind="invalid_lock",
            message="Lock entry must be an object with 'sha256' and 'bytes'",
        )
    expected_sha = meta.get("sha256")
    expected_bytes = meta.get("bytes")
    if (
        not isinstance(expected_sha, str)
        or not isinstance(expected_bytes, int)
        or isinstance(expected_bytes, bool)
    ):
        return None, None, AuditIssue(
            path=rel_path,
            kind="invalid_lock",
            message="Lock entry must define string 'sha256' and int 'bytes'",
        )
    return expected_sha.lower(), expected_bytes, None


def _verify_single_entry(
    turbo_root: Path, rel_path: str, meta: Any
) -> AuditIssue | None:
    expected_sha, expected_bytes, parse_issue = _parse_expected_entry(rel_path, meta)
    if parse_issue is not None or expected_sha is None or expected_bytes is None:
        return parse_issue

    symlink_part = find_symlink_component(turbo_root, rel_path)
    if symlink_part is not None:
        return AuditIssue(
            rel_path, "symlink_rejected",
            f"Symlink component rejected in locked path: {symlink_part}",
            expected_sha256=expected_sha, expected_bytes=expected_bytes,
        )

    target = (turbo_root / rel_path).resolve()
    if not target.is_relative_to(turbo_root) or not target.is_file():
        return AuditIssue(
            rel_path, "missing", "Protected file is missing on disk",
            expected_sha256=expected_sha, expected_bytes=expected_bytes,
        )
    try:
        actual_sha, actual_bytes = compute_file_digest(target)
    except OSError as exc:
        return AuditIssue(
            rel_path, "file_read_error", f"Failed to read protected file: {exc}",
            expected_sha256=expected_sha, expected_bytes=expected_bytes,
        )
    if actual_sha == expected_sha and actual_bytes == expected_bytes:
        return None
    kind = "sha256_mismatch" if actual_sha != expected_sha else "size_mismatch"
    return AuditIssue(
        path=rel_path,
        kind=kind,
        message=(
            f"expected sha256={expected_sha} ({expected_bytes} B), "
            f"got sha256={actual_sha} ({actual_bytes} B)"
        ),
        expected_sha256=expected_sha,
        actual_sha256=actual_sha,
        expected_bytes=expected_bytes,
        actual_bytes=actual_bytes,
    )


def _scan_unregistered_files(
    turbo_root: Path,
    registered: set[str],
    allow_patterns: tuple[str, ...],
    flagged_symlinks: set[str] | None = None,
) -> list[AuditIssue]:
    issues: list[AuditIssue] = []
    skip_symlinks = flagged_symlinks or set()
    walk_result = safe_walk_directory(turbo_root)
    for sym in walk_result.symlinks:
        if sym.rel_path not in skip_symlinks:
            issues.append(AuditIssue(path=sym.rel_path, kind="symlink_rejected", message=sym.message))

    for rel_path, candidate in walk_result.files:
        if rel_path in registered or _is_allowed_extra(rel_path, allow_patterns):
            continue
        try:
            actual_sha, actual_bytes = compute_file_digest(candidate)
        except OSError as exc:
            issues.append(
                AuditIssue(
                    path=rel_path,
                    kind="file_read_error",
                    message=f"Failed to read unregistered file: {exc}",
                )
            )
            continue
        issues.append(
            AuditIssue(
                path=rel_path,
                kind="unregistered_file",
                message=(
                    f"Unregistered file found in fast_overlay_turbo "
                    f"(sha256={actual_sha}, bytes={actual_bytes})"
                ),
                actual_sha256=actual_sha,
                actual_bytes=actual_bytes,
            )
        )
    return issues


def verify_turbo_lock(
    turbo_dir: Path, lock_path: Path | None = None
) -> ManifestAuditResult:
    turbo_root = Path(turbo_dir).resolve()
    resolved_lock = (
        Path(lock_path).resolve()
        if lock_path is not None
        else turbo_root / DEFAULT_LOCK_FILENAME
    )
    if not turbo_root.is_dir():
        issue = AuditIssue(
            path=str(turbo_root),
            kind="invalid_lock",
            message="Target turbo directory does not exist",
        )
        return ManifestAuditResult(False, turbo_root, resolved_lock, 0, 0, (issue,))

    data, load_issue = _load_lock_document(resolved_lock)
    if load_issue is not None or data is None:
        return ManifestAuditResult(
            False, turbo_root, resolved_lock, 0, 0, (load_issue,) if load_issue else ()
        )

    files_map, allow_patterns, issues = _parse_lock_sections(data, resolved_lock.name)
    if issues:
        return ManifestAuditResult(False, turbo_root, resolved_lock, 0, 0, tuple(issues))

    xml_count = 0
    for rel_path in sorted(files_map):
        if rel_path.lower().endswith(".xml"):
            xml_count += 1
        entry_issue = _verify_single_entry(turbo_root, rel_path, files_map[rel_path])
        if entry_issue is not None:
            issues.append(entry_issue)

    flagged_symlinks = {issue.path for issue in issues if issue.kind == "symlink_rejected"}
    issues.extend(
        _scan_unregistered_files(turbo_root, set(files_map), allow_patterns, flagged_symlinks)
    )
    return ManifestAuditResult(
        ok=len(issues) == 0,
        turbo_dir=turbo_root,
        lock_path=resolved_lock,
        checked_files=len(files_map),
        xml_files_checked=xml_count,
        issues=tuple(issues),
    )


def refresh_turbo_lock(
    turbo_dir: Path, lock_path: Path | None = None
) -> dict[str, Any]:
    turbo_root = Path(turbo_dir).resolve()
    resolved_lock = (
        Path(lock_path).resolve()
        if lock_path is not None
        else turbo_root / DEFAULT_LOCK_FILENAME
    )
    allow_patterns = list(DEFAULT_ALLOW_EXTRA_PATTERNS)
    known_drift: dict[str, Any] | None = None

    if resolved_lock.is_file():
        existing = json.loads(resolved_lock.read_text(encoding="utf-8"))
        if isinstance(existing, dict):
            existing_patterns = existing.get("allow_extra_patterns")
            if isinstance(existing_patterns, list) and all(
                isinstance(item, str) for item in existing_patterns
            ):
                allow_patterns = existing_patterns
            existing_drift = existing.get("known_manifest_drift")
            if isinstance(existing_drift, dict):
                known_drift = existing_drift

    pattern_tuple = tuple(allow_patterns)
    walk_result = safe_walk_directory(turbo_root)
    if walk_result.symlinks:
        paths = ", ".join(sym.rel_path for sym in walk_result.symlinks)
        raise ValueError(f"Cannot refresh lockfile while symlinks exist: {paths}")
    files_map: dict[str, dict[str, Any]] = {}
    for rel_path, candidate in walk_result.files:
        if _is_allowed_extra(rel_path, pattern_tuple):
            continue
        digest, size = compute_file_digest(candidate)
        files_map[rel_path] = {"sha256": digest, "bytes": size}

    payload: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "files": files_map,
        "allow_extra_patterns": allow_patterns,
    }
    if known_drift is not None:
        payload["known_manifest_drift"] = known_drift

    resolved_lock.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return payload


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify or refresh the L172 fast_overlay_turbo SHA-256 lockfile."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--verify",
        action="store_true",
        help="Verify all locked files and reject unregistered files (default).",
    )
    mode.add_argument(
        "--refresh",
        action="store_true",
        help="Recompute SHA-256 digests and rewrite turbo_sha256_lock.json.",
    )
    parser.add_argument(
        "--turbo-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="Path to fast_overlay_turbo directory.",
    )
    parser.add_argument(
        "--lock-file",
        type=Path,
        default=None,
        help="Optional explicit path to turbo_sha256_lock.json.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    if args.refresh:
        payload = refresh_turbo_lock(args.turbo_dir, args.lock_file)
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(
                f"[OK] Refreshed {DEFAULT_LOCK_FILENAME} with "
                f"{len(payload['files'])} files in {args.turbo_dir.resolve()}"
            )
        return 0

    result = verify_turbo_lock(args.turbo_dir, args.lock_file)
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(result.format_report())
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
