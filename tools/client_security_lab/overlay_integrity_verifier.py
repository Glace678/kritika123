# 【模块职责】只读核验覆盖层 SHA-256 清单、路径规范化防绕过与目标目录树阴影文件。
# 【上游入口与下游输出】上游读取 overlay.sha256 或基准清单与目标目录；下游输出结构化报告与退出码。
# 【线程模型与不变量】全程纯标准库只读打开文件，不修改被审计目录，不跟随任何软链接或重解析点。
# 【安全修改指南】新增校验规则须同步补充正反例单测，严禁弱化路径拦截或吞掉异常。

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
from typing import Any

MANIFEST_LINE_RE = re.compile(r"^([0-9a-f]{64})  (.+)$")
HASH_CHUNK_BYTES = 65536
FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
DEFAULT_SCAN_DIRS: tuple[str, ...] = (
    "kritika_test/fast_overlay",
    "kritika_test/fast_overlay_turbo",
    "Resource/Common/Script/Formula",
    "config",
)
HIGH_RISK_EXTENSIONS: frozenset[str] = frozenset({".xml", ".lua", ".json", ".sbf"})
WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


@dataclass(frozen=True)
class SecurityFinding:
    code: str
    severity: str
    path: str
    message: str
    source: str = "audit"
    details: dict[str, Any] | None = None


@dataclass(frozen=True)
class AuditReport:
    ok: bool
    mode: str
    audit_root: str
    manifest_path: str
    checked_manifest_entries: int
    scanned_files: int
    elapsed_ms: float
    malformed_manifest_lines: tuple[SecurityFinding, ...]
    missing_files: tuple[SecurityFinding, ...]
    hash_mismatches: tuple[SecurityFinding, ...]
    path_violations: tuple[SecurityFinding, ...]
    unlisted_shadow_files: tuple[SecurityFinding, ...]

    def all_findings(self) -> tuple[SecurityFinding, ...]:
        return (
            self.malformed_manifest_lines
            + self.missing_files
            + self.hash_mismatches
            + self.path_violations
            + self.unlisted_shadow_files
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "mode": self.mode,
            "audit_root": self.audit_root,
            "manifest_path": self.manifest_path,
            "checked_manifest_entries": self.checked_manifest_entries,
            "scanned_files": self.scanned_files,
            "elapsed_ms": round(self.elapsed_ms, 3),
            "summary": {
                "malformed_manifest_lines": len(self.malformed_manifest_lines),
                "missing_files": len(self.missing_files),
                "hash_mismatches": len(self.hash_mismatches),
                "path_violations": len(self.path_violations),
                "unlisted_shadow_files": len(self.unlisted_shadow_files),
                "total_findings": len(self.all_findings()),
            },
            "malformed_manifest_lines": [asdict(f) for f in self.malformed_manifest_lines],
            "missing_files": [asdict(f) for f in self.missing_files],
            "hash_mismatches": [asdict(f) for f in self.hash_mismatches],
            "path_violations": [asdict(f) for f in self.path_violations],
            "unlisted_shadow_files": [asdict(f) for f in self.unlisted_shadow_files],
        }

    def format_text(self) -> str:
        status = "PASS" if self.ok else "FAIL"
        findings = self.all_findings()
        header = (
            f"[{status}] overlay integrity audit ({self.mode}) root={self.audit_root} "
            f"manifest_entries={self.checked_manifest_entries} "
            f"scanned={self.scanned_files} findings={len(findings)} "
            f"elapsed_ms={self.elapsed_ms:.2f}"
        )
        lines = [header]
        for f in findings:
            lines.append(f"  - [{f.severity}][{f.code}] {f.path}: {f.message}")
        return "\n".join(lines)


def detect_bom_encoding(raw_bytes: bytes) -> str:
    if raw_bytes.startswith(b"\xff\xfe") or raw_bytes.startswith(b"\xfe\xff"):
        return "utf-16"
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    return "utf-8"


def read_text_with_bom(file_path: Path) -> tuple[str, str]:
    raw_bytes = file_path.read_bytes()
    encoding = detect_bom_encoding(raw_bytes)
    return raw_bytes.decode(encoding), encoding


def sha256_file(file_path: Path) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        while True:
            chunk = handle.read(HASH_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def is_symlink_or_reparse(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    file_attrs = getattr(st, "st_file_attributes", 0)
    return bool(file_attrs & FILE_ATTRIBUTE_REPARSE_POINT)


def _has_control_char(segment: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in segment)


def _is_windows_reserved_name(segment: str) -> bool:
    stem = segment.rstrip(" .").split(".", 1)[0].upper()
    return stem in WINDOWS_RESERVED_NAMES


class PathGuard:
    """Path normalization, case-collision, ADS, traversal, and reparse guard."""

    def __init__(self) -> None:
        self._lower_to_exact: dict[str, set[str]] = {}
        self._reported_collisions: set[str] = set()
        self.violations: list[SecurityFinding] = []

    def report_violation(
        self, code: str, rel_path: str, message: str, source: str, details: dict[str, Any] | None = None
    ) -> None:
        self.violations.append(SecurityFinding(code, "HIGH", rel_path, message, source, details))

    def _record_single_case(self, path_str: str, source: str) -> bool:
        key = path_str.lower()
        variants = self._lower_to_exact.setdefault(key, set())
        variants.add(path_str)
        if len(variants) <= 1 or key in self._reported_collisions:
            return len(variants) <= 1
        self._reported_collisions.add(key)
        sorted_variants = sorted(variants)
        msg = f"Case-insensitive collision detected: {', '.join(sorted_variants)}"
        self.report_violation("CASE_COLLISION", path_str, msg, source, {"variants": sorted_variants})
        return False

    def record_case(self, rel_path: str, source: str) -> bool:
        ok = self._record_single_case(rel_path, source)
        parts = rel_path.split("/")
        for depth in range(1, len(parts)):
            if not self._record_single_case("/".join(parts[:depth]), source):
                ok = False
        return ok

    def validate_relative_path(self, rel_path: str, source: str) -> bool:
        if not rel_path or rel_path.startswith("/") or os.path.isabs(rel_path):
            msg = "Path must be a non-empty relative POSIX path."
            self.report_violation("ADS_OR_TRAVERSAL_BYPASS", rel_path, msg, source)
            return False
        if "\\" in rel_path or ":" in rel_path:
            msg = "Path contains disallowed backslash or NTFS ADS colon."
            self.report_violation("ADS_OR_TRAVERSAL_BYPASS", rel_path, msg, source)
            return False
        return self._validate_segments(rel_path, source)

    def _validate_segments(self, rel_path: str, source: str) -> bool:
        ok = True
        for part in rel_path.split("/"):
            if not part or part in (".", ".."):
                msg = f"Disallowed traversal or empty segment: {part!r}"
                self.report_violation("ADS_OR_TRAVERSAL_BYPASS", rel_path, msg, source)
                ok = False
                continue
            if not self._validate_windows_segment(rel_path, part, source):
                ok = False
        return ok

    def _validate_windows_segment(self, rel_path: str, part: str, source: str) -> bool:
        if part != part.rstrip(" ."):
            msg = f"Segment has trailing space or dot: {part!r}"
            self.report_violation("WINDOWS_TRAILING_CHAR_BYPASS", rel_path, msg, source)
            return False
        if _has_control_char(part):
            msg = f"Segment contains control character: {part!r}"
            self.report_violation("WINDOWS_TRAILING_CHAR_BYPASS", rel_path, msg, source)
            return False
        if _is_windows_reserved_name(part):
            msg = f"Segment uses Windows reserved device name: {part!r}"
            self.report_violation("WINDOWS_TRAILING_CHAR_BYPASS", rel_path, msg, source)
            return False
        return True

    def check_lstat_chain(self, root_dir: Path, rel_path: str, source: str) -> bool:
        if is_symlink_or_reparse(root_dir):
            msg = "Audit root is a symlink or reparse point."
            self.report_violation("SYMLINK_OR_REPARSE_BYPASS", str(root_dir), msg, source)
            return False
        current = root_dir
        for part in rel_path.split("/"):
            current = current / part
            if is_symlink_or_reparse(current):
                msg = f"Symlink or reparse point intercepted at component: {part!r}"
                self.report_violation("SYMLINK_OR_REPARSE_BYPASS", rel_path, msg, source)
                return False
        return True


class ManifestAuditor:
    """Read-only SHA-256 manifest verifier and anti-shadow filesystem auditor."""

    def __init__(self, scan_dirs: tuple[str, ...] = DEFAULT_SCAN_DIRS) -> None:
        self.scan_dirs = scan_dirs

    def parse_manifest(
        self, manifest_path: Path, guard: PathGuard
    ) -> tuple[dict[str, str], list[SecurityFinding]]:
        malformed: list[SecurityFinding] = []
        entries: dict[str, str] = {}
        text, _ = read_text_with_bom(manifest_path)
        lines = text.splitlines()
        if not lines:
            msg = "Manifest file is empty."
            malformed.append(SecurityFinding("EMPTY_MANIFEST", "HIGH", str(manifest_path), msg, "manifest"))
            return entries, malformed
        for lineno, line in enumerate(lines, start=1):
            self._parse_manifest_line(lineno, line, entries, malformed, guard)
        return entries, malformed

    def _parse_manifest_line(
        self,
        lineno: int,
        line: str,
        entries: dict[str, str],
        malformed: list[SecurityFinding],
        guard: PathGuard,
    ) -> None:
        match = MANIFEST_LINE_RE.match(line)
        if not match:
            msg = f"Line {lineno} does not match '^[0-9a-f]{{64}}  (.+)$'."
            malformed.append(SecurityFinding("MALFORMED_MANIFEST_LINE", "HIGH", f"line:{lineno}", msg, "manifest"))
            return
        digest, rel_path = match.group(1), match.group(2)
        guard.validate_relative_path(rel_path, source="manifest")
        guard.record_case(rel_path, source="manifest")
        if rel_path in entries:
            msg = f"Duplicate manifest entry at line {lineno}."
            malformed.append(SecurityFinding("DUPLICATE_MANIFEST_KEY", "HIGH", rel_path, msg, "manifest"))
            return
        entries[rel_path] = digest

    def audit_manifest(
        self, audit_root: Path, entries: dict[str, str], guard: PathGuard
    ) -> tuple[list[SecurityFinding], list[SecurityFinding]]:
        missing: list[SecurityFinding] = []
        mismatches: list[SecurityFinding] = []
        for rel_path, expected_sha in entries.items():
            if not self._can_stat_rel(rel_path):
                continue
            if not guard.check_lstat_chain(audit_root, rel_path, source="manifest"):
                continue
            self._verify_single_entry(audit_root, rel_path, expected_sha, missing, mismatches)
        return missing, mismatches

    def _can_stat_rel(self, rel_path: str) -> bool:
        if not rel_path or rel_path.startswith("/") or "\\" in rel_path or ":" in rel_path:
            return False
        return all(part and part not in (".", "..") for part in rel_path.split("/"))

    def _verify_single_entry(
        self,
        audit_root: Path,
        rel_path: str,
        expected_sha: str,
        missing: list[SecurityFinding],
        mismatches: list[SecurityFinding],
    ) -> None:
        target = audit_root.joinpath(*rel_path.split("/"))
        try:
            st = os.lstat(target)
        except FileNotFoundError:
            msg = "Manifest entry does not exist on disk."
            missing.append(SecurityFinding("MISSING_FILE", "HIGH", rel_path, msg, "manifest"))
            return
        if not stat.S_ISREG(st.st_mode):
            msg = "Manifest entry is not a regular file."
            missing.append(SecurityFinding("NON_REGULAR_FILE", "HIGH", rel_path, msg, "manifest"))
            return
        actual_sha = sha256_file(target)
        if actual_sha != expected_sha:
            details = {"expected": expected_sha, "actual": actual_sha}
            msg = "SHA-256 digest mismatch against manifest."
            mismatches.append(SecurityFinding("HASH_MISMATCH", "HIGH", rel_path, msg, "manifest", details))

    def audit_shadow(
        self, audit_root: Path, entries: dict[str, str], guard: PathGuard
    ) -> tuple[list[SecurityFinding], int]:
        unlisted: list[SecurityFinding] = []
        scanned = 0
        if is_symlink_or_reparse(audit_root):
            guard.check_lstat_chain(audit_root, ".", source="shadow")
            return unlisted, scanned
        for scan_rel in self.scan_dirs:
            if not guard.validate_relative_path(scan_rel, source="shadow"):
                continue
            if not guard.check_lstat_chain(audit_root, scan_rel, source="shadow"):
                continue
            base_dir = audit_root.joinpath(*scan_rel.split("/"))
            if not base_dir.exists() or not base_dir.is_dir():
                continue
            scanned += self._walk_tree(base_dir, scan_rel, entries, guard, unlisted)
        return unlisted, scanned

    def _walk_tree(
        self,
        base_dir: Path,
        base_rel: str,
        entries: dict[str, str],
        guard: PathGuard,
        unlisted: list[SecurityFinding],
    ) -> int:
        scanned = 0
        stack: list[tuple[Path, str]] = [(base_dir, base_rel)]
        while stack:
            current_dir, current_rel = stack.pop()
            with os.scandir(current_dir) as entries_it:
                dir_entries = sorted(entries_it, key=lambda item: item.name)
            for item in dir_entries:
                rel_path = f"{current_rel}/{item.name}"
                scanned += self._inspect_dirent(item, rel_path, entries, guard, unlisted, stack)
        return scanned

    def _inspect_dirent(
        self,
        item: os.DirEntry[str],
        rel_path: str,
        entries: dict[str, str],
        guard: PathGuard,
        unlisted: list[SecurityFinding],
        stack: list[tuple[Path, str]],
    ) -> int:
        guard.validate_relative_path(rel_path, source="shadow")
        guard.record_case(rel_path, source="shadow")
        item_path = Path(item.path)
        if is_symlink_or_reparse(item_path):
            msg = "Symlink or reparse point encountered during shadow scan."
            guard.report_violation("SYMLINK_OR_REPARSE_BYPASS", rel_path, msg, source="shadow")
            return 0
        st = os.lstat(item_path)
        if stat.S_ISDIR(st.st_mode):
            stack.append((item_path, rel_path))
            return 0
        if rel_path not in entries:
            self._record_unlisted(rel_path, unlisted)
        return 1

    def _record_unlisted(self, rel_path: str, unlisted: list[SecurityFinding]) -> None:
        ext = Path(rel_path).suffix.lower()
        is_high = ext in HIGH_RISK_EXTENSIONS
        code = "UNLISTED_HIGH_RISK_SHADOW_FILE" if is_high else "UNLISTED_SHADOW_FILE"
        severity = "HIGH" if is_high else "MEDIUM"
        msg = f"Unlisted shadow file detected in audited overlay tree (ext={ext or 'none'})."
        unlisted.append(SecurityFinding(code, severity, rel_path, msg, "shadow", {"extension": ext}))

    def run_audit(self, audit_root: Path, manifest_path: Path, mode: str = "all") -> AuditReport:
        start = time.perf_counter()
        guard = PathGuard()
        entries, malformed = self.parse_manifest(manifest_path, guard)
        missing, mismatches = (
            self.audit_manifest(audit_root, entries, guard) if mode in ("all", "manifest") else ([], [])
        )
        unlisted, scanned = (
            self.audit_shadow(audit_root, entries, guard) if mode in ("all", "shadow") else ([], 0)
        )
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        ok = not (malformed or missing or mismatches or guard.violations or unlisted)
        return AuditReport(
            ok, mode, str(audit_root), str(manifest_path), len(entries), scanned, elapsed_ms,
            tuple(malformed), tuple(missing), tuple(mismatches), tuple(guard.violations), tuple(unlisted),
        )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read-only SHA-256 overlay integrity & anti-shadow verifier.")
    parser.add_argument("--root", type=Path, default=Path("."), help="Repository root directory.")
    parser.add_argument("--baseline-manifest", "--manifest", dest="manifest", type=Path, default=None)
    parser.add_argument("--target-dir", type=Path, default=None, help="Optional $GameRoot mirror directory.")
    parser.add_argument("--mode", choices=("all", "manifest", "shadow"), default="all")
    parser.add_argument("--scan-dirs", nargs="+", default=None, help="Override shadow scan dirs.")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON report.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    repo_root = args.root
    audit_root = args.target_dir if args.target_dir is not None else repo_root
    manifest_path = args.manifest if args.manifest is not None else repo_root / "overlay.sha256"
    if not manifest_path.is_file():
        print(f"[ERROR] Manifest file not found: {manifest_path}", file=sys.stderr)
        return 2
    scan_dirs = tuple(args.scan_dirs) if args.scan_dirs else DEFAULT_SCAN_DIRS
    report = ManifestAuditor(scan_dirs=scan_dirs).run_audit(audit_root, manifest_path, mode=args.mode)
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(report.format_text())
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
