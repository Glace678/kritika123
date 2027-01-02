#!/usr/bin/env python3
# 【模块职责】统一编排 L196 四大协议支柱并输出对齐 L200 总计分板契约的 JSON 放行报告。
# 【上游入口与下游输出】支持离线与双仓 CLI 调用，调用三大引擎并输出标准 JSON 与退出码。
# 【线程模型与不变量】单进程纯内存与临时目录只读校验，双仓缺参 fail-closed 禁止静默降级。
# 【安全修改指南（供人类与轻量 AI 阅读）】严禁更改 gate_id、dimension 或放宽零漂移硬红线。
"""Unified L196 protocol handshake parity release gate aligned with L200 scorecard."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

_GATE_DIR = Path(__file__).resolve().parent
if str(_GATE_DIR) not in sys.path:
    sys.path.insert(0, str(_GATE_DIR))

import l196_adversarial_matrix as adv  # noqa: E402
import l196_golden_frames as gf  # noqa: E402
import l196_sbox_engine as sbox  # noqa: E402

GATE_ID = "L196_OPCODE_S2C_PARITY"
DIMENSION = "vanilla_protocol_parity"
BLOCKING = True
DEFAULT_CLIENT_BASELINE = "170e164"


def _detect_client_commit() -> str:
    root = Path(__file__).resolve().parents[2]
    res = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return res.stdout.strip() if res.returncode == 0 and res.stdout.strip() else DEFAULT_CLIENT_BASELINE


def _compute_drift_count(
    mode: str,
    sbox_res: dict[str, Any],
    golden_res: dict[str, Any],
    adv_res: dict[str, Any],
    dual_audit: dict[str, Any] | None,
    diagnostics: list[str],
) -> int:
    drift = 0
    drift += int(sbox_res["sbox_bit_mismatches"])
    drift += max(0, 256 - int(sbox_res["sbox_vectors_matched"]))
    drift += max(0, 100 - int(sbox_res["seq_100_frames_matched"]))
    table_ok = (
        sbox_res["table_bijection_ok"]
        and sbox_res["table_inverse_ok"]
        and sbox_res["table_sha256_ok"]
        and sbox_res["wraparound_185_verified"]
    )
    if not table_ok:
        drift += 1
    drift += int(golden_res["trailing_bytes_total"])
    if not golden_res["passed"]:
        drift += 1
    adv_failed = int(adv_res["adversarial_classes_total"]) - int(adv_res["adversarial_classes_passed"])
    drift += max(0, adv_failed)
    if mode == "dual":
        byte_diffs = sbox_res.get("sbox_table_byte_diffs")
        if byte_diffs is None:
            drift += 1
        elif byte_diffs != 0:
            drift += abs(int(byte_diffs))
        if sbox_res.get("java_cross_check_passed") is not True:
            drift += 1
        if dual_audit is None or dual_audit.get("passed") is not True:
            drift += 1
    if diagnostics and drift == 0:
        drift = len(diagnostics)
    return drift


def _run_golden_safe(diagnostics: list[str]) -> dict[str, Any]:
    try:
        return gf.run_golden_frames_pillar()
    except gf.ProtocolParityError as exc:
        diagnostics.append(f"Golden frames pillar failed: {exc}")
        return {
            "passed": False,
            "login_chain_trailing_bytes": 1,
            "enter_town_snapshot_trailing_bytes": 0,
            "trailing_bytes_total": 1,
            "lzma_contract_passed": False,
            "stages": {},
        }


def _run_dual_audit(
    mode: str, server_repo: Path | None, diagnostics: list[str]
) -> dict[str, Any] | None:
    if mode != "dual":
        return None
    if server_repo is None or not server_repo.is_dir():
        return {"passed": False, "error": f"Invalid --server-repo path: {server_repo}"}
    audit = adv.audit_server_replay_wiring(server_repo)
    if not audit.get("passed"):
        diagnostics.append(str(audit.get("error", "Dual server replay audit failed")))
    return audit


def _build_metrics(
    drift_count: int,
    trailing_total: int,
    sbox_res: dict[str, Any],
    adv_res: dict[str, Any],
) -> dict[str, Any]:
    sbox_matched = int(sbox_res["sbox_vectors_matched"])
    return {
        "protocol_drift_count": drift_count,
        "sbox_vectors_matched": sbox_matched,
        "sbox_bit_mismatches": int(sbox_res["sbox_bit_mismatches"]),
        "seq_100_frames_matched": int(sbox_res["seq_100_frames_matched"]),
        "sbox_vector_match_rate": round(sbox_matched / 256.0, 6),
        "trailing_bytes_total": trailing_total,
        "adversarial_classes_passed": int(adv_res["adversarial_classes_passed"]),
        "adversarial_classes_total": int(adv_res["adversarial_classes_total"]),
        "adversarial_rejection_rate": float(adv_res["adversarial_rejection_rate"]),
    }


def _build_report(
    mode: str,
    server_repo: Path | None,
    started: float,
    sbox_res: dict[str, Any],
    golden_res: dict[str, Any],
    adv_res: dict[str, Any],
    dual_audit: dict[str, Any] | None,
    diagnostics: list[str],
) -> dict[str, Any]:
    trailing_total = int(golden_res["trailing_bytes_total"])
    zero_trailing = {
        "passed": bool(golden_res["passed"]) and trailing_total == 0,
        "trailing_bytes_total": trailing_total,
        "login_chain_trailing_bytes": int(golden_res["login_chain_trailing_bytes"]),
        "enter_town_snapshot_trailing_bytes": int(golden_res["enter_town_snapshot_trailing_bytes"]),
    }
    drift_count = _compute_drift_count(
        mode, sbox_res, golden_res, adv_res, dual_audit, diagnostics
    )
    dual_ok = mode != "dual" or (
        sbox_res["sbox_table_byte_diffs"] == 0
        and sbox_res["java_cross_check_passed"] is True
        and dual_audit is not None
        and dual_audit.get("passed") is True
    )
    passed = bool(
        sbox_res["passed"] and golden_res["passed"] and zero_trailing["passed"]
        and adv_res["passed"] and dual_ok and drift_count == 0 and not diagnostics
    )
    metrics = _build_metrics(drift_count, trailing_total, sbox_res, adv_res)
    return {
        "gate_id": GATE_ID, "dimension": DIMENSION, "blocking": BLOCKING,
        "passed": passed, "verdict": "PASS" if passed else "FAIL",
        "score": 100.0 if passed else 0.0, "mode": mode,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
        "sbox_table_byte_diffs": sbox_res["sbox_table_byte_diffs"],
        "java_cross_check_passed": sbox_res["java_cross_check_passed"],
        "baseline": {
            "client_repo": "Glace678/kritika123",
            "client_commit": _detect_client_commit(),
            "server_repo": str(server_repo) if server_repo is not None else None,
            "server_audit": dual_audit,
        },
        "metrics": metrics, "sbox_parity": sbox_res, "golden_frames": golden_res,
        "zero_trailing_bytes": zero_trailing, "adversarial_matrix": adv_res["cases"],
        "diagnostics": diagnostics,
    }


def run_gate(
    mode: str = "offline",
    server_repo: Path | None = None,
    adversarial_cases: tuple[Callable[[], dict[str, Any]], ...] | None = None,
) -> dict[str, Any]:
    """Execute all four L196 pillars and return an L200-compliant JSON report."""
    started = time.perf_counter()
    diagnostics: list[str] = []
    sbox_res = sbox.run_sbox_pillar(mode=mode, server_repo=server_repo)
    diagnostics.extend(sbox_res["diagnostics"])
    golden_res = _run_golden_safe(diagnostics)
    adv_res = adv.run_adversarial_pillar(cases=adversarial_cases)
    if not adv_res["passed"]:
        failed_names = [c["name"] for c in adv_res["cases"] if not c["passed"]]
        diagnostics.append(f"Adversarial classes failed: {', '.join(failed_names)}")
    dual_audit = _run_dual_audit(mode, server_repo, diagnostics)
    return _build_report(
        mode, server_repo, started, sbox_res, golden_res, adv_res, dual_audit, diagnostics
    )


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser supporting --json-out and --output alias."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "dual"), default="offline")
    parser.add_argument("--server-repo", type=Path, default=None)
    parser.add_argument("--json-out", "--output", dest="json_out", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint returning 0 on PASS and 1 on FAIL."""
    args = build_parser().parse_args(argv)
    report = run_gate(mode=args.mode, server_repo=args.server_repo)
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload, encoding="utf-8")
    sys.stdout.write(payload)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
