#!/usr/bin/env python3
# 【模块职责】聚合双仓门禁证据，执行 8 字段 GateEvidence 契约校验、防伪造核验与只读异构适配。
# 【上游入口与下游输出】CLI 或单元测试传入客户端/服务端证据目录与必填门禁清单，输出裁决 JSON 与退出码。
# 【线程模型与不变量】无共享可变状态，只读扫描不修改上游文件；严禁符号链接逃逸、目录穿越与跳过校验开关。
# 【安全修改指南】改动后运行 test_l200_master_redblue_scorecard.py 与可读性检查，禁止放宽防伪造红线。
"""L200 GateEvidence contract validator and tamper-resistant scorecard engine."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import sys
from typing import Any, Callable, Iterable

SCHEMA_VERSION = "1.0.0"
REQUIRED_FIELDS = (
    "gate_id", "repo", "pillar", "passed",
    "blocking", "metrics", "artifact_sha256", "timestamp_utc",
)
ALLOWED_REPOS = frozenset({"kritika123", "kritika_zero"})
ALLOWED_PILLARS = frozenset({"security", "performance", "integrity", "reliability"})
GATE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RFC3339_UTC_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$"
)

DEFAULT_MAX_AGE_SECONDS = 86400
MAX_ALLOWED_AGE_SECONDS = 604800
DEFAULT_MAX_CLOCK_SKEW_SECONDS = 300
MAX_ALLOWED_CLOCK_SKEW_SECONDS = 600

POSITIVE_TOKENS = frozenset({
    "passed", "ok", "verified", "intact", "matched",
    "valid", "clean", "healthy", "parity", "success",
})
NEGATIVE_TOKENS = frozenset({
    "fail", "failed", "error", "errors", "crash", "crashes", "diff", "diffs",
    "violation", "violations", "drift", "drifts", "tamper", "stale", "missing",
    "torn", "leak", "leaks", "invalid", "expired", "breach", "timeout", "timeouts",
    "mismatch",
})
RATE_TOKENS = ("pass_rate", "success_rate")
PARSE_ERRORS = (
    OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError,
)


class ValidationError(ValueError):
    """Structured contract or anti-forgery validation failure."""

    def __init__(self, code: str, message: str, gate_id: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.gate_id = gate_id


def sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def ensure_safe_dir(path: Path) -> Path:
    if path.is_symlink():
        raise ValidationError("symlink_escape", f"Evidence dir is symlink: {path}")
    if not path.exists() or not path.is_dir():
        raise ValidationError("invalid_directory", f"Evidence dir missing: {path}")
    return path.resolve(strict=True)


def ensure_safe_file(root: Path, rel_path: str | Path) -> Path:
    root_resolved = ensure_safe_dir(root)
    raw = str(rel_path).replace("\\", "/")
    if not raw or raw.startswith("/") or ":" in raw.split("/", 1)[0]:
        raise ValidationError("path_traversal", f"Absolute path rejected: {rel_path}")
    parts = PurePosixPath(raw).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise ValidationError("path_traversal", f"Illegal relative path: {rel_path}")
    cursor = root
    for part in parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValidationError("symlink_escape", f"Symlink component: {cursor}")
    resolved = cursor.resolve(strict=False)
    if not resolved.is_relative_to(root_resolved):
        raise ValidationError("path_traversal", f"Path escapes root: {rel_path}")
    if not resolved.exists() or not resolved.is_file():
        raise ValidationError("missing_artifact", f"Target file missing: {rel_path}")
    return resolved


def parse_rfc3339_utc(value: Any) -> datetime:
    if not isinstance(value, str) or not RFC3339_UTC_RE.fullmatch(value):
        raise ValidationError("invalid_timestamp", f"Expected RFC 3339 UTC: {value!r}")
    norm = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise ValidationError("invalid_timestamp", f"Bad UTC time: {value}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValidationError("invalid_timestamp", f"Non-UTC timestamp: {value}")
    return parsed


def validate_timestamp_window(
    timestamp_utc: Any, now_utc: datetime, max_age: int, max_skew: int,
) -> str:
    parsed = parse_rfc3339_utc(timestamp_utc)
    age = (now_utc - parsed).total_seconds()
    if age > max_age:
        raise ValidationError("stale_timestamp", f"Expired timestamp: {timestamp_utc}")
    if age < -max_skew:
        raise ValidationError("future_timestamp", f"Future timestamp: {timestamp_utc}")
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_metric_entry(key: Any, val: Any) -> None:
    if not isinstance(key, str) or not key.strip():
        raise ValidationError("invalid_metrics", "Metric keys must be non-empty strings")
    if isinstance(val, bool):
        return
    if isinstance(val, (int, float)):
        if not math.isfinite(val):
            raise ValidationError("invalid_metrics", f"Metric '{key}' must be finite")
        return
    raise ValidationError("invalid_metrics", f"Unsupported metric type for '{key}'")


def _check_forged_greenlight(key: str, val: Any) -> None:
    lowered = key.lower()
    tokens = set(re.split(r"[^a-z0-9]+", lowered))
    if isinstance(val, bool):
        if val is False and (tokens & POSITIVE_TOKENS):
            raise ValidationError("metrics_passed_contradiction", f"{key}=False vs passed=True")
        if val is True and (tokens & NEGATIVE_TOKENS):
            raise ValidationError("metrics_passed_contradiction", f"{key}=True vs passed=True")
        return
    if any(tok in lowered for tok in RATE_TOKENS) and float(val) < 1.0:
        raise ValidationError("metrics_passed_contradiction", f"Rate {key}={val} < 1.0")
    if (tokens & NEGATIVE_TOKENS) and float(val) > 0.0:
        raise ValidationError("metrics_passed_contradiction", f"{key}={val} > 0 vs passed=True")


def validate_metrics(metrics: Any, passed: bool) -> dict[str, int | float | bool]:
    if not isinstance(metrics, dict) or not metrics:
        raise ValidationError("invalid_metrics", "metrics must be a non-empty dict")
    clean: dict[str, int | float | bool] = {}
    for key, val in metrics.items():
        _validate_metric_entry(key, val)
        if passed:
            _check_forged_greenlight(key, val)
        clean[key] = val
    return clean


def _validate_identity(
    record: dict[str, Any], allowed_gate_ids: frozenset[str] | None,
) -> tuple[str, str, str, bool, bool]:
    missing = [field for field in REQUIRED_FIELDS if field not in record]
    if missing:
        raise ValidationError("missing_required_field", f"Missing: {', '.join(missing)}")
    gate_id = record["gate_id"]
    if not isinstance(gate_id, str) or not GATE_ID_RE.fullmatch(gate_id):
        raise ValidationError("invalid_gate_id", f"Invalid gate_id: {gate_id!r}")
    if allowed_gate_ids is not None and gate_id not in allowed_gate_ids:
        raise ValidationError("unlisted_gate_id", f"Unlisted gate: {gate_id}", gate_id)
    repo, pillar = record["repo"], record["pillar"]
    if not isinstance(repo, str) or repo not in ALLOWED_REPOS:
        raise ValidationError("invalid_repo", f"Unsupported repo: {repo!r}", gate_id)
    if not isinstance(pillar, str) or pillar not in ALLOWED_PILLARS:
        raise ValidationError("invalid_pillar", f"Unsupported pillar: {pillar!r}", gate_id)
    passed, blocking = record["passed"], record["blocking"]
    if type(passed) is not bool or type(blocking) is not bool:
        raise ValidationError("invalid_bool_type", "passed/blocking must be bool", gate_id)
    return gate_id, repo, pillar, passed, blocking


def _verify_artifact(
    artifact_sha: Any, artifact_path: Any, evidence_root: Path | None, gate_id: str,
) -> str:
    if not isinstance(artifact_sha, str) or not SHA256_RE.fullmatch(artifact_sha):
        raise ValidationError("invalid_sha256", "artifact_sha256 must be 64 hex", gate_id)
    if artifact_path is None:
        return artifact_sha
    if not isinstance(artifact_path, str) or not artifact_path.strip():
        raise ValidationError("invalid_artifact_path", "Bad artifact_path", gate_id)
    if evidence_root is None:
        raise ValidationError("missing_evidence_root", "evidence_root required", gate_id)
    actual = sha256_file(ensure_safe_file(evidence_root, artifact_path))
    if actual != artifact_sha:
        raise ValidationError("sha256_mismatch", f"SHA-256 mismatch: {artifact_path}", gate_id)
    return artifact_sha


def validate_gate_evidence(
    record: dict[str, Any],
    *,
    evidence_root: Path | None = None,
    now_utc: datetime | None = None,
    max_age_seconds: int = DEFAULT_MAX_AGE_SECONDS,
    max_clock_skew_seconds: int = DEFAULT_MAX_CLOCK_SKEW_SECONDS,
    allowed_gate_ids: frozenset[str] | None = None,
) -> dict[str, Any]:
    if not isinstance(record, dict):
        raise ValidationError("invalid_record", "GateEvidence must be a JSON object")
    gate_id, repo, pillar, passed, blocking = _validate_identity(record, allowed_gate_ids)
    artifact_path = record.get("artifact_path")
    try:
        metrics = validate_metrics(record["metrics"], passed)
        sha = _verify_artifact(record["artifact_sha256"], artifact_path, evidence_root, gate_id)
        ts = validate_timestamp_window(
            record["timestamp_utc"],
            now_utc or datetime.now(timezone.utc),
            max_age_seconds,
            max_clock_skew_seconds,
        )
    except ValidationError as exc:
        if exc.gate_id is None:
            exc.gate_id = gate_id
        raise
    out: dict[str, Any] = {
        "gate_id": gate_id, "repo": repo, "pillar": pillar, "passed": passed,
        "blocking": blocking, "metrics": metrics, "artifact_sha256": sha, "timestamp_utc": ts,
    }
    if artifact_path is not None:
        out["artifact_path"] = artifact_path
    return out


def _adapt_phase18(p: dict[str, Any]) -> dict[str, Any]:
    counts = p["counts"]
    summary = p.get("summary") if isinstance(p.get("summary"), dict) else {}
    failed, not_run = int(counts.get("failed", 0)), int(counts.get("not_run", 0))
    return {
        "gate_id": p.get("gate_id", "legacy_phase18_evidence_index"),
        "repo": "kritika123", "pillar": "integrity", "passed": failed == 0 and not_run == 0,
        "blocking": True,
        "metrics": {"failed": failed, "not_run": not_run},
        "artifact_sha256": p.get("artifact_sha256") or summary.get("P18_VERIFICATION.json"),
        "timestamp_utc": p.get("timestamp_utc") or p.get("generated_at"),
        "artifact_path": p.get("artifact_path"),
    }


def _adapt_l109(p: dict[str, Any]) -> dict[str, Any]:
    s = p["summary"]
    act = int(s["active_findings"])
    inv = int(s.get("baseline_invalid_count", 0))
    exp = int(s.get("baseline_expired_count", 0))
    return {
        "gate_id": p.get("gate_id", "L109_java_anticheat"), "repo": "kritika_zero",
        "pillar": "security", "passed": act == 0 and inv == 0 and exp == 0, "blocking": True,
        "metrics": {
            "active_findings": act, "baseline_invalid_count": inv,
            "baseline_expired_count": exp, "files_scanned": int(p.get("files_scanned", 0)),
        },
        "artifact_sha256": p.get("artifact_sha256"),
        "timestamp_utc": p.get("timestamp_utc") or p.get("as_of"),
        "artifact_path": p.get("artifact_path"),
    }


def _adapt_l115(p: dict[str, Any]) -> dict[str, Any]:
    ha = p.get("hash_audit") if isinstance(p.get("hash_audit"), dict) else {}
    err, stale = float(p["baseline_max_java_lua_rel_error"]), bool(ha.get("stale", True))
    return {
        "gate_id": p.get("gate_id", "L115_formula_parity"), "repo": "kritika_zero",
        "pillar": "integrity", "passed": err == 0.0 and not stale, "blocking": True,
        "metrics": {"baseline_max_java_lua_rel_error": err, "hash_stale": stale},
        "artifact_sha256": p.get("artifact_sha256") or ha.get("current_sha256"),
        "timestamp_utc": p.get("timestamp_utc"), "artifact_path": p.get("artifact_path"),
    }


def _adapt_l125(p: dict[str, Any]) -> dict[str, Any]:
    cps = p.get("checkpoints") if isinstance(p.get("checkpoints"), list) else []
    first_sha = cps[0].get("sha256") if cps and isinstance(cps[0], dict) else None
    return {
        "gate_id": p.get("gate_id", "L125_snapshot_dr"), "repo": "kritika_zero",
        "pillar": "reliability", "passed": p.get("passed"), "blocking": True,
        "metrics": {
            "observed_tps": float(p.get("observed_tps", 0.0)),
            "writer_errors": int(p.get("writer_errors", 0)),
            "foreign_key_violations": int(p.get("foreign_key_violations", 0)),
            "torn_transfers": int(p.get("torn_transfers", 0)),
            "hot_backup_success_rate": float(p.get("hot_backup_success_rate", 0.0)),
            "sha256_all_verified": bool(p.get("sha256_all_verified", False)),
            "pitr_watermarks_all_ok": bool(p.get("pitr_watermarks_all_ok", False)),
        },
        "artifact_sha256": p.get("artifact_sha256") or first_sha,
        "timestamp_utc": p.get("timestamp_utc"), "artifact_path": p.get("artifact_path"),
    }


def _adapt_client_perf(p: dict[str, Any]) -> dict[str, Any]:
    src = p.get("frame_summary") if isinstance(p.get("frame_summary"), dict) else p
    keys = ("p95_ms", "p99_ms", "avg_fps", "low_1_percent_fps", "frame_count")
    return {
        "gate_id": p.get("gate_id", "client_perf_metrics"), "repo": "kritika123",
        "pillar": "performance", "passed": p.get("passed"), "blocking": p.get("blocking", True),
        "metrics": {k: src[k] for k in keys if k in src},
        "artifact_sha256": p.get("artifact_sha256"),
        "timestamp_utc": p.get("timestamp_utc"), "artifact_path": p.get("artifact_path"),
    }


def _adapt_l173(p: dict[str, Any]) -> dict[str, Any]:
    diffs, crashes = int(p.get("normal_domain_diffs", 1)), int(p.get("edge_probe_crashes", 1))
    return {
        "gate_id": p.get("gate_id", "L173_GetDisassembleFee"), "repo": "kritika123",
        "pillar": "integrity", "passed": p.get("status") == "PASS" and diffs == 0 and crashes == 0,
        "blocking": True,
        "metrics": {
            "normal_domain_cases": int(p.get("normal_domain_cases", 0)),
            "normal_domain_diffs": diffs, "edge_probe_crashes": crashes,
        },
        "artifact_sha256": p.get("artifact_sha256"),
        "timestamp_utc": p.get("timestamp_utc"), "artifact_path": p.get("artifact_path"),
    }


AdapterFn = Callable[[dict[str, Any]], dict[str, Any]]
MatcherFn = Callable[[dict[str, Any]], bool]
LEGACY_ADAPTERS: tuple[tuple[str, MatcherFn, AdapterFn], ...] = (
    ("phase18_evidence_index", lambda p: "case_sources" in p and "counts" in p, _adapt_phase18),
    ("l109_anticheat", lambda p: p.get("tool") == "L109JavaAntiCheatScanner", _adapt_l109),
    ("l115_formula_parity", lambda p: p.get("gate") == "l115_formula_parity_gate", _adapt_l115),
    ("l125_snapshot_dr", lambda p: "checkpoints" in p and "observed_tps" in p, _adapt_l125),
    ("client_perf_metrics", lambda p: p.get("schema") == "client_perf_metrics", _adapt_client_perf),
    ("l173_formula_parity", lambda p: p.get("gate") == "L173_GetDisassembleFee", _adapt_l173),
)


def adapt_payload_readonly(payload: Any) -> tuple[str, list[dict[str, Any]]]:
    if isinstance(payload, list):
        return "native_list", payload
    if not isinstance(payload, dict):
        raise ValidationError("invalid_payload", "JSON root must be object or list")
    if isinstance(payload.get("records"), list):
        return "native_bundle", payload["records"]
    if all(field in payload for field in REQUIRED_FIELDS):
        return "native", [payload]
    for name, matcher, adapter in LEGACY_ADAPTERS:
        if matcher(payload):
            adapted = adapter(payload)
            if adapted.get("artifact_path") is None:
                adapted.pop("artifact_path", None)
            return name, [adapted]
    return "native", [payload]


def _scan_dir_json(root: Path) -> tuple[list[tuple[Path, str]], list[dict[str, Any]]]:
    root_res = ensure_safe_dir(root)
    discovered: list[tuple[Path, str]] = []
    rejections: list[dict[str, Any]] = []
    for current, dirnames, filenames in os.walk(root_res, followlinks=False):
        dirnames.sort()
        filenames.sort()
        cur = Path(current)
        for dname in list(dirnames):
            cand = cur / dname
            if cand.is_symlink():
                rel = cand.relative_to(root_res).as_posix()
                rejections.append({
                    "source_file": rel, "gate_id": None,
                    "code": "symlink_escape", "reason": f"Symlink dir: {rel}",
                })
                dirnames.remove(dname)
        for fname in filenames:
            if fname.endswith(".json"):
                discovered.append((root_res, (cur / fname).relative_to(root_res).as_posix()))
    return discovered, rejections


def _process_json_file(
    root: Path, rel: str, seen: set[str], now_utc: datetime,
    window: tuple[int, int], whitelist: frozenset[str] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    try:
        safe = ensure_safe_file(root, rel)
        adapter_name, items = adapt_payload_readonly(json.loads(safe.read_text(encoding="utf-8")))
    except (ValidationError, *PARSE_ERRORS) as exc:
        code = exc.code if isinstance(exc, ValidationError) else "invalid_json"
        rejected.append({"source_file": rel, "gate_id": None, "code": code, "reason": str(exc)})
        return valid, rejected
    for item in items:
        try:
            clean = validate_gate_evidence(
                item, evidence_root=root, now_utc=now_utc,
                max_age_seconds=window[0], max_clock_skew_seconds=window[1],
                allowed_gate_ids=whitelist,
            )
            gid = clean["gate_id"]
            if gid in seen:
                raise ValidationError("duplicate_gate_id", f"Duplicate gate: {gid}", gid)
            seen.add(gid)
            clean["source_file"], clean["adapter"] = rel, adapter_name
            valid.append(clean)
        except ValidationError as exc:
            rejected.append({
                "source_file": rel, "gate_id": exc.gate_id, "code": exc.code, "reason": str(exc),
            })
    return valid, rejected


def _collect_all(
    dirs: Iterable[Path], ref_now: datetime,
    window: tuple[int, int], whitelist: frozenset[str] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], set[str], int]:
    records: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    seen: set[str] = set()
    total_files = 0
    for directory in sorted((Path(d) for d in dirs), key=str):
        try:
            discovered, dir_rej = _scan_dir_json(directory)
        except ValidationError as exc:
            rejections.append({
                "source_file": str(directory), "gate_id": None,
                "code": exc.code, "reason": str(exc),
            })
            continue
        rejections.extend(dir_rej)
        total_files += len(discovered)
        for root_res, rel in discovered:
            ok, bad = _process_json_file(root_res, rel, seen, ref_now, window, whitelist)
            records.extend(ok)
            rejections.extend(bad)
    return records, rejections, seen, total_files


def evaluate_scorecard(
    evidence_dirs: Iterable[Path],
    *,
    required_gates: Iterable[str] = (),
    allowed_gate_ids: Iterable[str] | None = None,
    now_utc: datetime | None = None,
    max_age_seconds: int = DEFAULT_MAX_AGE_SECONDS,
    max_clock_skew_seconds: int = DEFAULT_MAX_CLOCK_SKEW_SECONDS,
) -> dict[str, Any]:
    if not (1 <= max_age_seconds <= MAX_ALLOWED_AGE_SECONDS):
        raise ValueError(f"max_age_seconds must be in [1, {MAX_ALLOWED_AGE_SECONDS}]")
    if not (0 <= max_clock_skew_seconds <= MAX_ALLOWED_CLOCK_SKEW_SECONDS):
        raise ValueError(f"max_clock_skew_seconds must be in [0, {MAX_ALLOWED_CLOCK_SKEW_SECONDS}]")
    ref_now = now_utc or datetime.now(timezone.utc)
    whitelist = frozenset(allowed_gate_ids) if allowed_gate_ids is not None else None
    records, rejections, seen, total_files = _collect_all(
        evidence_dirs, ref_now, (max_age_seconds, max_clock_skew_seconds), whitelist
    )
    missing = [g for g in sorted(set(required_gates)) if g not in seen]
    block_fail = [r["gate_id"] for r in records if r["blocking"] and not r["passed"]]
    non_block = [r["gate_id"] for r in records if not r["blocking"] and not r["passed"]]
    reasons = _build_reasons(records, rejections, missing, block_fail)
    passed = not reasons
    return {
        "schema_version": SCHEMA_VERSION,
        "evaluated_at_utc": ref_now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": "PASS" if passed else "BLOCKED", "passed": passed,
        "summary": {
            "total_files_scanned": total_files, "valid_records": len(records),
            "rejected_records": len(rejections), "blocking_failures": len(block_fail),
            "non_blocking_failures": len(non_block),
            "missing_required_count": len(missing), "pillars": _summarize_pillars(records),
        },
        "records": records, "rejections": rejections,
        "missing_required_gates": missing, "blocking_reasons": reasons,
    }


def _build_reasons(
    records: list[dict[str, Any]], rejections: list[dict[str, Any]],
    missing: list[str], block_fail: list[str],
) -> list[str]:
    reasons: list[str] = []
    if not records and not rejections:
        reasons.append("No GateEvidence records found in supplied directories")
    if rejections:
        reasons.append(f"{len(rejections)} record(s) failed anti-forgery/schema validation")
    if missing:
        reasons.append(f"Missing required gate_id(s): {', '.join(missing)}")
    if block_fail:
        reasons.append(f"Blocking gate(s) failed: {', '.join(block_fail)}")
    return reasons


def _summarize_pillars(records: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    pillars = {name: {"total": 0, "passed": 0, "failed": 0} for name in sorted(ALLOWED_PILLARS)}
    for rec in records:
        bucket = pillars[rec["pillar"]]
        bucket["total"] += 1
        bucket["passed" if rec["passed"] else "failed"] += 1
    return pillars


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="L200 GateEvidence anti-forgery scorecard.")
    parser.add_argument("--client-dir", type=Path, action="append", default=[])
    parser.add_argument("--server-dir", type=Path, action="append", default=[])
    parser.add_argument("--required-gate", action="append", default=[])
    parser.add_argument("--allowed-gate", action="append", default=None)
    parser.add_argument("--max-age-seconds", type=int, default=DEFAULT_MAX_AGE_SECONDS)
    parser.add_argument("--max-clock-skew-seconds", type=int, default=DEFAULT_MAX_CLOCK_SKEW_SECONDS)
    parser.add_argument("--output", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    dirs = [*args.client_dir, *args.server_dir]
    if not dirs:
        print("Error: at least one --client-dir or --server-dir is required", file=sys.stderr)
        return 2
    report = evaluate_scorecard(
        dirs, required_gates=args.required_gate, allowed_gate_ids=args.allowed_gate,
        max_age_seconds=args.max_age_seconds, max_clock_skew_seconds=args.max_clock_skew_seconds,
    )
    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
