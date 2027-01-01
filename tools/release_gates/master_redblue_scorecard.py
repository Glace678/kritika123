#!/usr/bin/env python3
# 【模块职责】统一 L200 双仓 8 字段 GateEvidence 防伪造核验、四维加权评分与确定性双格式战报输出。
# 【上游入口与下游输出】CLI 或单测传入双仓证据目录与可选基线；输出 scorecard.json、SCORECARD.md 与退出码。
# 【线程模型与不变量】纯函数无共享可变状态，只读扫描不改源证据；四维等权恒为 100%，严禁绕过开关与墙钟漂移。
# 【安全修改指南】改动后运行 test_l200_master_redblue_scorecard.py 与可读性检查，严禁放宽路径/红线/防伪造约束。
"""L200 unified red-blue master scorecard, anti-forgery validator, and veto engine."""

from __future__ import annotations
import argparse, hashlib, json, math, os, re, shlex, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable

SCHEMA_VERSION, EXIT_GO, EXIT_CLI_ERROR, EXIT_BLOCKED = "2.0.0", 0, 1, 2
VERDICT_GO, VERDICT_BLOCKED = "GO (RELEASE_READY)", "NO-GO (BLOCKED)"
REQUIRED_FIELDS = (
    "gate_id", "repo", "pillar", "passed", "blocking", "metrics", "artifact_sha256", "timestamp_utc",
)
ALLOWED_REPOS = frozenset({"kritika123", "kritika_zero"})
GATE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RFC3339_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
DEFAULT_MAX_AGE_SECONDS, MAX_ALLOWED_AGE_SECONDS = 86400, 604800
DEFAULT_MAX_CLOCK_SKEW_SECONDS, MAX_ALLOWED_CLOCK_SKEW_SECONDS = 300, 600

DIMENSIONS: tuple[tuple[str, str, float, tuple[str, ...]], ...] = (
    ("redblue_coverage", "红蓝攻防覆盖率", 25.0,
     ("L188_FUZZ_PROTOCOL", "L189_CONCURRENT_DOUBLE_SPEND", "L190_POWEROFF_CHAOS", "L191_CONTAINER_BLAST")),
    ("anti_cheat_closure", "反外挂堵洞率", 25.0,
     ("L192_ANTI_INJECT_WHITELIST", "L193_TABLE_TAMPER_SHA256",
      "L194_PROTOCOL_OFFSET_GUARD", "L195_COMBO_MACRO_STATS")),
    ("vanilla_protocol_parity", "原版彩蛋与协议完备度", 25.0,
     ("L196_OPCODE_S2C_PARITY", "L197_VANILLA_FORMULA_PARITY", "L198_LOCALIZATION_ACTION_PARITY")),
    ("perf_stability_redline", "性能与稳定性红线", 25.0,
     ("L199_FRAME_TIME_BUDGET", "L199_DRAWCALL_VRAM_BUDGET", "L199_CROSS_PLATFORM_PHYSICS")),
)
ALLOWED_PILLARS = frozenset(spec[0] for spec in DIMENSIONS)
METRIC_RULES: tuple[tuple[str, str, str, float, str, str], ...] = (
    ("anti_cheat_closure", "closure_rate", "ge", 100.0, "ANTI_CHEAT_CLOSURE_BELOW_100", "堵洞率<100%"),
    ("anti_cheat_closure", "open_holes", "le", 0.0, "ANTI_CHEAT_OPEN_HOLES", "未闭环洞口"),
    ("anti_cheat_closure", "unclosed_items", "le", 0.0, "ANTI_CHEAT_UNCLOSED_ITEMS", "未闭环项"),
    ("vanilla_protocol_parity", "formula_drift_count", "eq", 0.0, "VANILLA_FORMULA_DRIFT", "公式漂移"),
    ("vanilla_protocol_parity", "protocol_drift_count", "eq", 0.0, "VANILLA_PROTOCOL_DRIFT", "协议漂移"),
    ("vanilla_protocol_parity", "gold_delta", "eq", 0.0, "VANILLA_GOLD_FORMULA_DELTA", "金币偏差"),
    ("vanilla_protocol_parity", "damage_delta", "eq", 0.0, "VANILLA_DAMAGE_FORMULA_DELTA", "伤害偏差"),
    ("perf_stability_redline", "p99_frame_ms", "le", 16.67, "PERF_P99_FRAME_EXCEEDED", "p99超16.67ms"),
    ("perf_stability_redline", "p99_ms", "le", 16.67, "PERF_P99_FRAME_EXCEEDED", "p99超16.67ms"),
    ("perf_stability_redline", "one_percent_low_ms", "le", 20.0, "PERF_1PCT_LOW_EXCEEDED", "1%-low超20ms"),
    ("perf_stability_redline", "draw_calls", "le", 1500.0, "PERF_DRAWCALL_EXCEEDED", "DrawCall超1500"),
    ("perf_stability_redline", "vram_mb", "le", 2048.0, "PERF_VRAM_EXCEEDED", "显存超2048MB"),
    ("perf_stability_redline", "physics_determinism_drift", "eq", 0.0, "PERF_PHYSICS_DRIFT", "物理漂移"),
)
METRIC_OPS: dict[str, Callable[[float, float], bool]] = {
    "ge": lambda a, b: a >= b, "le": lambda a, b: a <= b, "eq": lambda a, b: a == b,
}
POS_TOKENS = frozenset("passed ok verified intact matched valid clean healthy parity success".split())
NEG_TOKENS = frozenset(
    "fail failed error errors crash crashes diff diffs violation violations drift drifts tamper "
    "stale missing torn leak leaks invalid expired breach timeout timeouts mismatch".split()
)
PARSE_ERRORS = (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError)
L125_SPEC = (
    ("observed_tps", float, 0.0), ("writer_errors", int, 0), ("foreign_key_violations", int, 0),
    ("torn_transfers", int, 0), ("hot_backup_success_rate", float, 0.0),
    ("sha256_all_verified", bool, False), ("pitr_watermarks_all_ok", bool, False),
)

class CliInputError(ValueError):
    pass
class ValidationError(ValueError):
    def __init__(self, code: str, message: str, gate_id: str | None = None) -> None:
        super().__init__(message)
        self.code, self.gate_id = code, gate_id
def _is_finite_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)
def _veto(code: str, pillar: str, gate_id: str, metric: str, detail: str) -> dict[str, str]:
    return {"code": code, "pillar": pillar, "gate_id": gate_id, "metric": metric, "detail": detail}
def sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()
def ensure_safe_dir(path: Path) -> Path:
    if path.is_symlink():
        raise ValidationError("symlink_escape", f"Evidence dir is symlink: {path}")
    if not path.is_dir():
        raise ValidationError("invalid_directory", f"Evidence dir missing: {path}")
    return path.resolve(strict=True)
def ensure_safe_file(root: Path, rel_path: str | Path) -> Path:
    root_res, raw = ensure_safe_dir(root), str(rel_path).replace("\\", "/")
    parts = PurePosixPath(raw).parts if raw else ()
    if not parts or raw.startswith("/") or ":" in parts[0] or any(p in ("", ".", "..") for p in parts):
        raise ValidationError("path_traversal", f"Illegal path: {rel_path}")
    cursor = root
    for part in parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValidationError("symlink_escape", f"Symlink component: {cursor}")
    resolved = cursor.resolve(strict=False)
    if not resolved.is_relative_to(root_res):
        raise ValidationError("path_traversal", f"Path escapes root: {rel_path}")
    if not resolved.is_file() or resolved.stat().st_size == 0:
        raise ValidationError("missing_artifact" if not resolved.is_file() else "empty_artifact", str(rel_path))
    return resolved
def parse_rfc3339_utc(value: Any) -> datetime:
    if not isinstance(value, str) or not RFC3339_UTC_RE.fullmatch(value):
        raise ValidationError("invalid_timestamp", f"Expected RFC 3339 UTC: {value!r}")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError as exc:
        raise ValidationError("invalid_timestamp", f"Bad UTC time: {value}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValidationError("invalid_timestamp", f"Non-UTC timestamp: {value}")
    return parsed
def validate_timestamp_window(ts: Any, now_utc: datetime, max_age: int, max_skew: int) -> str:
    parsed = parse_rfc3339_utc(ts)
    age = (now_utc - parsed).total_seconds()
    if age > max_age or age < -max_skew:
        raise ValidationError("stale_timestamp" if age > max_age else "future_timestamp", f"Bad window: {ts}")
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def _check_forged_greenlight(key: str, val: Any) -> None:
    low, tokens = key.lower(), set(re.split(r"[^a-z0-9]+", key.lower()))
    if isinstance(val, bool):
        if (not val and (tokens & POS_TOKENS)) or (val and (tokens & NEG_TOKENS)):
            raise ValidationError("metrics_passed_contradiction", f"{key}={val} vs passed=True")
        return
    fval = float(val)
    bad_rate = any(t in low for t in ("pass_rate", "success_rate")) and (fval < 1.0 or 1.0 < fval < 100.0)
    if bad_rate or ((tokens & NEG_TOKENS) and fval > 0.0):
        raise ValidationError("metrics_passed_contradiction", f"{key}={val} contradicts passed=True")
def validate_metrics(metrics: Any, passed: bool) -> dict[str, int | float | bool]:
    if not isinstance(metrics, dict) or not metrics:
        raise ValidationError("invalid_metrics", "metrics must be a non-empty dict")
    for key, val in metrics.items():
        if not isinstance(key, str) or not key.strip() or not (isinstance(val, bool) or _is_finite_num(val)):
            raise ValidationError("invalid_metrics", f"Invalid metric '{key}': {val!r}")
        if passed:
            _check_forged_greenlight(key, val)
    return dict(metrics)
def validate_gate_evidence(
    rec: dict[str, Any], *, evidence_root: Path | None = None, now_utc: datetime | None = None,
    max_age_seconds: int = DEFAULT_MAX_AGE_SECONDS, max_clock_skew_seconds: int = DEFAULT_MAX_CLOCK_SKEW_SECONDS,
) -> dict[str, Any]:
    if not isinstance(rec, dict):
        raise ValidationError("invalid_record", "GateEvidence must be a JSON object")
    missing = [f for f in REQUIRED_FIELDS if f not in rec]
    if missing:
        raise ValidationError("missing_required_field", f"Missing: {', '.join(missing)}")
    gid, repo, pillar, sha = rec["gate_id"], rec["repo"], rec["pillar"], rec["artifact_sha256"]
    passed, blocking, art_path = rec["passed"], rec["blocking"], rec.get("artifact_path")
    if not isinstance(gid, str) or not GATE_ID_RE.fullmatch(gid):
        raise ValidationError("invalid_gate_id", f"Invalid gate_id: {gid!r}")
    if repo not in ALLOWED_REPOS or pillar not in ALLOWED_PILLARS:
        raise ValidationError("invalid_enum", f"Bad repo/pillar: {repo!r}/{pillar!r}", gid)
    if type(passed) is not bool or type(blocking) is not bool:
        raise ValidationError("invalid_bool_type", "passed/blocking must be bool", gid)
    if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha):
        raise ValidationError("invalid_sha256", "artifact_sha256 must be 64 lowercase hex", gid)
    try:
        metrics = validate_metrics(rec["metrics"], passed)
        if art_path is not None:
            if not isinstance(art_path, str) or not art_path.strip() or evidence_root is None:
                raise ValidationError("invalid_artifact_path", "Bad artifact_path", gid)
            if sha256_file(ensure_safe_file(evidence_root, art_path)) != sha:
                raise ValidationError("sha256_mismatch", f"SHA-256 mismatch: {art_path}", gid)
        ts = validate_timestamp_window(
            rec["timestamp_utc"], now_utc or datetime.now(timezone.utc), max_age_seconds, max_clock_skew_seconds)
    except ValidationError as exc:
        exc.gate_id = exc.gate_id or gid
        raise
    out = {k: rec[k] for k in REQUIRED_FIELDS} | {"metrics": metrics, "timestamp_utc": ts}
    if _is_finite_num(rec.get("score")):
        out["score"] = max(0.0, min(100.0, float(rec["score"])))
    return out | ({"artifact_path": art_path} if art_path is not None else {})
def _legacy(p: dict[str, Any], gid: str, repo: str, pillar: str, passed: Any,
            metrics: dict[str, Any], sha: Any = None, ts: Any = None, blk: Any = True) -> dict[str, Any]:
    out = {"gate_id": p.get("gate_id", gid), "repo": repo, "pillar": pillar, "passed": passed, "blocking": blk,
           "metrics": metrics, "artifact_sha256": p.get("artifact_sha256") or sha,
           "timestamp_utc": p.get("timestamp_utc") or ts}
    return out | ({"artifact_path": p["artifact_path"]} if p.get("artifact_path") is not None else {})
def _adapt_legacy(p: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    if "case_sources" in p and "counts" in p:
        c, s = p["counts"], p.get("summary") if isinstance(p.get("summary"), dict) else {}
        fc, nr = int(c.get("failed", 0)), int(c.get("not_run", 0))
        return "phase18_evidence_index", _legacy(
            p, "PHASE18_FINAL_EVIDENCE_INDEX", "kritika123", "vanilla_protocol_parity", fc == 0 and nr == 0,
            {"failed": fc, "not_run": nr}, s.get("P18_VERIFICATION.json"), p.get("generated_at"))
    if p.get("tool") == "L109JavaAntiCheatScanner":
        s = p["summary"]
        a, inv, exp = int(s["active_findings"]), int(s.get("baseline_invalid_count", 0)), int(
            s.get("baseline_expired_count", 0))
        m = {"active_findings": a, "baseline_invalid_count": inv, "baseline_expired_count": exp,
             "files_scanned": int(p.get("files_scanned", 0))}
        return "l109_anticheat", _legacy(p, "L109_java_anticheat", "kritika_zero", "anti_cheat_closure",
                                         a == 0 and inv == 0 and exp == 0, m, ts=p.get("as_of"))
    if p.get("gate") == "l115_formula_parity_gate":
        ha = p.get("hash_audit") if isinstance(p.get("hash_audit"), dict) else {}
        err, st = float(p["baseline_max_java_lua_rel_error"]), bool(ha.get("stale", True))
        return "l115_formula_parity", _legacy(
            p, "L115_formula_parity", "kritika_zero", "vanilla_protocol_parity", err == 0.0 and not st,
            {"baseline_max_java_lua_rel_error": err, "hash_stale": st}, ha.get("current_sha256"))
    if "checkpoints" in p and "observed_tps" in p:
        cps = p.get("checkpoints") if isinstance(p.get("checkpoints"), list) else []
        sha = cps[0].get("sha256") if cps and isinstance(cps[0], dict) else None
        return "l125_snapshot_dr", _legacy(
            p, "L125_snapshot_dr", "kritika_zero", "redblue_coverage", p.get("passed"),
            {k: fn(p.get(k, dv)) for k, fn, dv in L125_SPEC}, sha)
    if p.get("schema") == "client_perf_metrics":
        src = p.get("frame_summary") if isinstance(p.get("frame_summary"), dict) else p
        ks = ("p95_ms", "p99_ms", "p99_frame_ms", "one_percent_low_ms", "draw_calls", "vram_mb", "avg_fps")
        return "client_perf_metrics", _legacy(
            p, "ClientPerfMetrics", "kritika123", "perf_stability_redline",
            p.get("passed"), {k: src[k] for k in ks if k in src}, blk=p.get("blocking", True))
    if p.get("gate") == "L173_GetDisassembleFee":
        d, c = int(p.get("normal_domain_diffs", 1)), int(p.get("edge_probe_crashes", 1))
        m = {"normal_domain_cases": int(p.get("normal_domain_cases", 0)),
             "normal_domain_diffs": d, "edge_probe_crashes": c}
        return "l173_formula_parity", _legacy(
            p, "L173_GetDisassembleFee", "kritika123", "vanilla_protocol_parity",
            p.get("status") == "PASS" and d == 0 and c == 0, m)
    return None
def adapt_payload_readonly(payload: Any) -> tuple[str, list[dict[str, Any]]]:
    if isinstance(payload, list):
        return "native_list", payload
    if not isinstance(payload, dict):
        raise ValidationError("invalid_payload", "JSON root must be object or list")
    for key in ("records", "gates"):
        if isinstance(payload.get(key), list):
            return "native_bundle", payload[key]
    if all(f in payload for f in REQUIRED_FIELDS):
        return "native", [payload]
    matched = _adapt_legacy(payload)
    return (matched[0], [matched[1]]) if matched else ("native", [payload])
def _scan_dir_json(root: Path) -> tuple[list[tuple[Path, str]], list[dict[str, str]]]:
    root_res, found, vetoes = ensure_safe_dir(root), [], []
    for cur_str, dirnames, filenames in os.walk(root_res, followlinks=False):
        dirnames.sort()
        filenames.sort()
        cur = Path(cur_str)
        for dname in list(dirnames):
            if (cur / dname).is_symlink():
                rel = (cur / dname).relative_to(root_res).as_posix()
                vetoes.append(_veto("symlink_escape", "security", rel, "path", f"Symlink dir: {rel}"))
                dirnames.remove(dname)
        for fname in filenames:
            if fname.endswith(".json"):
                found.append((root_res, (cur / fname).relative_to(root_res).as_posix()))
    return found, vetoes
def _ingest_file(root: Path, rel: str, seen: set[str], ref_now: datetime,
                 win: tuple[int, int], records: list[dict[str, Any]], vetoes: list[dict[str, str]]) -> None:
    try:
        raw_text = ensure_safe_file(root, rel).read_text(encoding="utf-8")
        adapter, items = adapt_payload_readonly(json.loads(raw_text))
    except (ValidationError, *PARSE_ERRORS) as exc:
        code = exc.code if isinstance(exc, ValidationError) else "invalid_json"
        vetoes.append(_veto(code, "security", rel, "evidence_file", str(exc)))
        return
    for item in items:
        try:
            clean = validate_gate_evidence(
                item, evidence_root=root, now_utc=ref_now, max_age_seconds=win[0], max_clock_skew_seconds=win[1])
            if clean["gate_id"] in seen:
                raise ValidationError("duplicate_gate_id", f"Duplicate: {clean['gate_id']}", clean["gate_id"])
            seen.add(clean["gate_id"])
            clean["source_file"], clean["adapter"] = rel, adapter
            records.append(clean)
        except ValidationError as exc:
            vetoes.append(_veto(exc.code, "security", exc.gate_id or rel, "contract", str(exc)))
def _check_metric_rules(rec: dict[str, Any], vetoes: list[dict[str, str]]) -> None:
    pillar, gid, metrics = rec["pillar"], rec["gate_id"], rec["metrics"]
    for rp, metric, op, limit, code, label in METRIC_RULES:
        if rp == pillar and metric in metrics:
            val = metrics[metric]
            if not _is_finite_num(val) or not METRIC_OPS[op](float(val), limit):
                vetoes.append(_veto(code, pillar, gid, metric, f"{label}: actual={val} ({op} {limit})"))
    if pillar == "anti_cheat_closure" and "closed_holes" in metrics and "total_holes" in metrics:
        cl, tot = metrics["closed_holes"], metrics["total_holes"]
        if not (_is_finite_num(cl) and _is_finite_num(tot) and float(tot) > 0 and float(cl) >= float(tot)):
            vetoes.append(_veto("ANTI_CHEAT_HOLE_GAP", pillar, gid, "closed_holes", f"未全闭环: {cl}/{tot}"))
def _evaluate_dimensions(
    records: list[dict[str, Any]], req_gates: tuple[str, ...] | None, vetoes: list[dict[str, str]],
) -> dict[str, dict[str, Any]]:
    by_id, out = {r["gate_id"]: r for r in records}, {}
    for key, title, weight, def_req in DIMENSIONS:
        req = def_req if req_gates is None else tuple(
            g for g in req_gates if g in by_id and by_id[g]["pillar"] == key)
        missing = [g for g in req if g not in by_id]
        vetoes.extend(_veto("MISSING_REQUIRED_GATE", key, g, "gate_presence", f"缺失: {g}") for g in missing)
        ev = [by_id[g] for g in req if g in by_id] if req_gates is None else [
            r for r in records if r["pillar"] == key]
        denom = len(req) if req_gates is None else max(1, len(ev))
        raw_scores = [r.get("score", 100.0 if r["passed"] else 0.0) for r in ev]
        score = round(sum(raw_scores) / denom, 2) if (ev or req_gates is None) else 0.0
        out[key] = {
            "title": title, "weight": weight, "score": score, "weighted_score": round(score * (weight / 100.0), 2),
            "missing_gates": missing, "failed_gates": sorted(r["gate_id"] for r in ev if not r["passed"]),
            "passed_gates": sorted(r["gate_id"] for r in ev if r["passed"]),
        }
    vetoes.extend(
        _veto("MISSING_REQUIRED_GATE", "required", g, "gate_presence", f"缺失: {g}")
        for g in sorted(set(req_gates or ())) if g not in by_id)
    return out
def _check_baseline(
    dims: dict[str, dict[str, Any]], total: float, baseline: dict[str, Any] | None, vetoes: list[dict[str, str]],
) -> dict[str, Any]:
    if not isinstance(baseline, dict):
        return {"present": False, "total_delta": 0.0, "dimensions": {}}
    bt = baseline.get("total_score")
    td = round(total - float(bt), 2) if _is_finite_num(bt) else 0.0
    if _is_finite_num(bt) and total < float(bt):
        vetoes.append(_veto("BASELINE_SCORE_REGRESSION", "baseline", "HISTORY_BASELINE",
                            "total_score", f"{total}<{bt}"))
    bdims, deltas = baseline.get("dimensions") if isinstance(baseline.get("dimensions"), dict) else {}, {}
    for key, rep in dims.items():
        raw = bdims.get(key)
        bval = raw.get("score") if isinstance(raw, dict) else raw
        if _is_finite_num(bval):
            deltas[key] = round(rep["score"] - float(bval), 2)
            if rep["score"] < float(bval):
                vetoes.append(_veto("BASELINE_DIMENSION_REGRESSION", key, "HISTORY_BASELINE",
                                    "dimension_score", f"{rep['score']}<{bval}"))
    return {"present": True, "total_delta": td, "dimensions": deltas}
def compute_global_sha256(report: dict[str, Any]) -> str:
    core = {k: v for k, v in report.items() if k != "global_sha256"}
    raw = json.dumps(core, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
def evaluate_scorecard(
    evidence_dirs: Iterable[Path], *, baseline: dict[str, Any] | None = None,
    required_gates: Iterable[str] | None = None, now_utc: datetime | None = None,
    max_age_seconds: int = DEFAULT_MAX_AGE_SECONDS, max_clock_skew_seconds: int = DEFAULT_MAX_CLOCK_SKEW_SECONDS,
    reverify_cmd: str = "python3 tools/release_gates/master_redblue_scorecard.py",
) -> dict[str, Any]:
    if not (1 <= max_age_seconds <= MAX_ALLOWED_AGE_SECONDS):
        raise CliInputError("max_age_seconds out of allowed range")
    if not (0 <= max_clock_skew_seconds <= MAX_ALLOWED_CLOCK_SKEW_SECONDS):
        raise CliInputError("max_clock_skew_seconds out of allowed range")
    ref_now, records, vetoes, seen, total_files = now_utc or datetime.now(timezone.utc), [], [], set(), 0
    for d in sorted((Path(x) for x in evidence_dirs), key=str):
        try:
            found, dir_v = _scan_dir_json(d)
        except ValidationError as exc:
            vetoes.append(_veto(exc.code, "security", str(d), "directory", str(exc)))
            continue
        vetoes.extend(dir_v)
        total_files += len(found)
        for root_res, rel in found:
            _ingest_file(root_res, rel, seen, ref_now, (max_age_seconds, max_clock_skew_seconds), records, vetoes)
    records.sort(key=lambda r: (r["pillar"], r["gate_id"]))
    req_t = tuple(sorted(set(required_gates))) if required_gates is not None else None
    req_s = set(req_t) if req_t is not None else {g for _, _, _, gs in DIMENSIONS for g in gs}
    if not records and not vetoes:
        vetoes.append(_veto("NO_EVIDENCE_FOUND", "bundle", "EVIDENCE_BUNDLE", "count", "未发现任何有效证据"))
    for rec in records:
        if (rec["blocking"] or rec["gate_id"] in req_s) and not rec["passed"]:
            vetoes.append(_veto("BLOCKING_GATE_FAILED", rec["pillar"], rec["gate_id"], "passed", "阻断门禁失败"))
        _check_metric_rules(rec, vetoes)
    dims = _evaluate_dimensions(records, req_t, vetoes)
    total = round(sum(d["weighted_score"] for d in dims.values()), 2)
    b_diff = _check_baseline(dims, total, baseline, vetoes)
    vetoes.sort(key=lambda v: (v["pillar"], v["gate_id"], v["code"], v["metric"], v["detail"]))
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "verdict": VERDICT_BLOCKED if vetoes else VERDICT_GO,
        "exit_code": EXIT_BLOCKED if vetoes else EXIT_GO, "total_score": total,
        "latest_evidence_utc": max((r["timestamp_utc"] for r in records), default=""),
        "total_files_scanned": total_files, "valid_records": len(records), "veto_count": len(vetoes),
        "dimensions": dims, "baseline_diff": b_diff, "veto_reasons": vetoes,
        "records": records, "reverify_cmd": reverify_cmd,
    }
    report["global_sha256"] = compute_global_sha256(report)
    return report
def render_markdown(report: dict[str, Any]) -> str:
    bd, b_dims = report["baseline_diff"], report["baseline_diff"].get("dimensions", {})
    ok_ids = [r["gate_id"] for r in report["records"] if r["passed"]]
    bad_ids = sorted({v["gate_id"] for v in report["veto_reasons"]})
    b_str = f"`{bd['total_delta']:+.2f}`" if bd["present"] else "`未提供`"
    lines = [
        "# L200 双仓红蓝攻防总计分板 (Master Red-Blue Scorecard)\n",
        f"- **最终裁决**: `{report['verdict']}` (Exit Code: `{report['exit_code']}`)",
        f"- **加权总分**: `{report['total_score']:.2f} / 100.00` | **全局指纹**: `{report['global_sha256']}`",
        f"- **最新证据时间 (UTC)**: `{report['latest_evidence_utc'] or 'N/A'}`\n",
        "## 四大作战维度雷达表\n",
        "| 维度 | 中文名称 | 权重 | 得分 | 加权分 | 基线差分 | 状态 |", "|---|---|---:|---:|---:|---:|---|",
    ]
    for key, _, _, _ in DIMENSIONS:
        d = report["dimensions"][key]
        delta = f"{b_dims[key]:+.2f}" if key in b_dims else "N/A"
        st = "PASS" if not d["missing_gates"] and not d["failed_gates"] else "BLOCKED"
        lines.append(f"| `{key}` | {d['title']} | {d['weight']:.0f}% | {d['score']:.2f} | "
                     f"{d['weighted_score']:.2f} | {delta} | {st} |")
    lines.extend([
        "\n## 红黑榜与基线趋势\n",
        f"- **红榜（通过 {len(ok_ids)} 项）**: {', '.join(ok_ids) or '无'}",
        f"- **黑榜（阻断/异常 {len(bad_ids)} 项）**: {', '.join(bad_ids) or '无'}",
        f"- **基线总分差分**: {b_str}\n", "## 阻断根因定位\n",
    ])
    if report["veto_reasons"]:
        lines.extend(["| 阻断码 | 维度 | 门禁 / 文件 | 指标 | 根因详情 |", "|---|---|---|---|---|"])
        lines.extend(f"| `{v['code']}` | `{v['pillar']}` | `{v['gate_id']}` | `{v['metric']}` | {v['detail']} |"
                     for v in report["veto_reasons"])
    else:
        lines.append("无阻断项，满足全维度发版红线。")
    lines.append(f"\n## 一键复验命令\n\n```bash\n{report['reverify_cmd']}\n```\n")
    return "\n".join(lines)
class StrictArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise CliInputError(message)
def build_parser() -> StrictArgumentParser:
    p = StrictArgumentParser(prog="master_redblue_scorecard.py", description="L200 双仓终极发布裁决总台")
    for fl in ("--client-dir", "--server-dir"):
        p.add_argument(fl, type=Path, action="append", default=[])
    for fl in ("--baseline", "--output-dir", "--output-json", "--output-md"):
        p.add_argument(fl, type=Path, default=None)
    p.add_argument("--required-gate", action="append", default=None)
    p.add_argument("--max-age-seconds", type=int, default=DEFAULT_MAX_AGE_SECONDS)
    p.add_argument("--max-clock-skew-seconds", type=int, default=DEFAULT_MAX_CLOCK_SKEW_SECONDS)
    p.add_argument("--reference-utc", type=str, default=None)
    p.add_argument("--json", action="store_true")
    return p
def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        dirs = [*args.client_dir, *args.server_dir]
        if not dirs:
            raise CliInputError("必须至少指定一个 --client-dir 或 --server-dir")
        baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else None
        if args.baseline and not isinstance(baseline, dict):
            raise CliInputError("基线 JSON 根节点必须是对象")
        cmd = ["python3", "tools/release_gates/master_redblue_scorecard.py"]
        for fl, vs in (("--client-dir", args.client_dir), ("--server-dir", args.server_dir)):
            cmd.extend(x for d in sorted(str(p) for p in vs) for x in (fl, shlex.quote(d)))
        if args.baseline:
            cmd.extend(["--baseline", shlex.quote(str(args.baseline))])
        cmd.extend(x for g in sorted(set(args.required_gate or ())) for x in ("--required-gate", shlex.quote(g)))
        report = evaluate_scorecard(
            dirs, baseline=baseline, required_gates=args.required_gate,
            now_utc=parse_rfc3339_utc(args.reference_utc) if args.reference_utc else None,
            max_age_seconds=args.max_age_seconds, max_clock_skew_seconds=args.max_clock_skew_seconds,
            reverify_cmd=" ".join(cmd))
    except (CliInputError, ValidationError, OSError, json.JSONDecodeError) as exc:
        print(f"CLI_INPUT_ERROR: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR
    j_txt, m_txt = json.dumps(report, sort_keys=True, ensure_ascii=False, indent=2) + "\n", render_markdown(report)
    o_json = args.output_json or (args.output_dir / "scorecard.json" if args.output_dir else None)
    o_md = args.output_md or (args.output_dir / "SCORECARD.md" if args.output_dir else None)
    for target, content in ((o_json, j_txt), (o_md, m_txt)):
        if target:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
    print(j_txt if args.json else m_txt, end="")
    return int(report["exit_code"])
if __name__ == "__main__":
    raise SystemExit(main())
