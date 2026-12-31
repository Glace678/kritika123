#!/usr/bin/env python3
# 【模块职责】验证 L200 GateEvidence 契约校验引擎、防伪造拦截与只读异构适配逻辑。
# 【上游入口与下游输出】通过 unittest 独立执行，在临时目录合成双仓证据包并断言通过与阻断根因。
# 【线程模型与不变量】纯内存与临时目录隔离运行，零外部依赖，不修改任何仓库存量文件。
# 【安全修改指南】保持 7 类防伪造负例与无绕过开关断言，禁止弱化校验条件或删减测试。
"""Standalone unittest suite for L200 master_redblue_scorecard."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

GATE_DIR = Path(__file__).resolve().parent
if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

import master_redblue_scorecard as scorecard  # noqa: E402

FIXED_NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)
VALID_TS = "2026-12-31T11:30:00Z"


def _write_artifact(root: Path, rel_path: str, content: bytes) -> str:
    target = root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _make_record(
    gate_id: str = "L195_client_smoke",
    repo: str = "kritika123",
    pillar: str = "reliability",
    passed: object = True,
    blocking: object = True,
    metrics: object = None,
    artifact_sha256: str | None = None,
    timestamp_utc: str = VALID_TS,
    artifact_path: str | None = None,
) -> dict[str, object]:
    rec: dict[str, object] = {
        "gate_id": gate_id,
        "repo": repo,
        "pillar": pillar,
        "passed": passed,
        "blocking": blocking,
        "metrics": metrics if metrics is not None else {"checks_passed": 10, "errors": 0, "ok": True},
        "artifact_sha256": artifact_sha256 or ("a" * 64),
        "timestamp_utc": timestamp_utc,
    }
    if artifact_path is not None:
        rec["artifact_path"] = artifact_path
    return rec


class TestL200MasterRedBlueScorecard(unittest.TestCase):
    """Contract, anti-forgery, adapter, and CLI guardrail tests."""

    def test_valid_dual_repo_bundle_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client_dir = base / "client_evidence"
            server_dir = base / "server_evidence"
            c_sha = _write_artifact(client_dir, "artifacts/client_smoke.log", b"client-ok-v1\n")
            s_sha = _write_artifact(server_dir, "artifacts/server_sec.sarif", b"server-ok-v1\n")
            _write_json(
                client_dir / "l195_smoke.json",
                _make_record(
                    gate_id="L195_client_smoke",
                    repo="kritika123",
                    pillar="reliability",
                    artifact_sha256=c_sha,
                    artifact_path="artifacts/client_smoke.log",
                ),
            )
            _write_json(
                server_dir / "l109_sec.json",
                _make_record(
                    gate_id="L109_anticheat",
                    repo="kritika_zero",
                    pillar="security",
                    artifact_sha256=s_sha,
                    artifact_path="artifacts/server_sec.sarif",
                ),
            )
            report = scorecard.evaluate_scorecard(
                [client_dir, server_dir],
                required_gates=["L195_client_smoke", "L109_anticheat"],
                now_utc=FIXED_NOW,
            )
            self.assertTrue(report["passed"])
            self.assertEqual(report["verdict"], "PASS")
            self.assertEqual(report["summary"]["valid_records"], 2)
            self.assertEqual(report["summary"]["rejected_records"], 0)
            self.assertEqual(report["missing_required_gates"], [])

    def test_missing_required_fields_rejected(self) -> None:
        for field in scorecard.REQUIRED_FIELDS:
            rec = _make_record()
            del rec[field]
            with self.assertRaises(scorecard.ValidationError) as ctx:
                scorecard.validate_gate_evidence(rec, now_utc=FIXED_NOW)
            self.assertEqual(ctx.exception.code, "missing_required_field")

    def test_type_forgery_rejected(self) -> None:
        bad_cases = [
            _make_record(passed="true"),
            _make_record(passed=1),
            _make_record(blocking="false"),
            _make_record(blocking=0),
            _make_record(repo="unknown_repo"),
            _make_record(pillar="unknown_pillar"),
            _make_record(metrics={"fps": float("nan")}),
            _make_record(metrics={"fps": float("inf")}),
            _make_record(metrics={}),
        ]
        for case in bad_cases:
            with self.assertRaises(scorecard.ValidationError):
                scorecard.validate_gate_evidence(case, now_utc=FIXED_NOW)

    def test_metrics_passed_contradiction_forged_greenlight_rejected(self) -> None:
        forged_metrics_list = [
            {"errors": 1, "checks_passed": 9},
            {"edge_probe_crashes": 2},
            {"normal_domain_diffs": 1},
            {"sha256_verified": False},
            {"pass_rate": 0.95},
            {"hash_stale": True},
            {"foreign_key_violations": 3},
        ]
        for metrics in forged_metrics_list:
            rec = _make_record(passed=True, metrics=metrics)
            with self.assertRaises(scorecard.ValidationError) as ctx:
                scorecard.validate_gate_evidence(rec, now_utc=FIXED_NOW)
            self.assertEqual(ctx.exception.code, "metrics_passed_contradiction")

    def test_red_gate_with_failure_metrics_is_accepted_and_blocks_verdict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "client"
            _write_json(
                root / "red_gate.json",
                _make_record(
                    gate_id="L190_red_gate",
                    passed=False,
                    blocking=True,
                    metrics={"errors": 2, "verified": False},
                ),
            )
            report = scorecard.evaluate_scorecard([root], now_utc=FIXED_NOW)
            self.assertFalse(report["passed"])
            self.assertEqual(report["verdict"], "BLOCKED")
            self.assertEqual(report["summary"]["valid_records"], 1)
            self.assertEqual(report["summary"]["blocking_failures"], 1)

    def test_artifact_sha256_tampering_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "bundle"
            good_sha = _write_artifact(root, "artifacts/report.bin", b"authentic-bytes")
            (root / "artifacts/report.bin").write_bytes(b"tampered-bytes")
            _write_json(
                root / "gate.json",
                _make_record(
                    gate_id="L188_dll_manifest",
                    artifact_sha256=good_sha,
                    artifact_path="artifacts/report.bin",
                ),
            )
            report = scorecard.evaluate_scorecard([root], now_utc=FIXED_NOW)
            self.assertFalse(report["passed"])
            self.assertEqual(report["rejections"][0]["code"], "sha256_mismatch")

    def test_symlink_escape_and_path_traversal_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            outside = base / "outside_secret.txt"
            outside.write_bytes(b"secret")
            outside_sha = hashlib.sha256(b"secret").hexdigest()
            root = base / "evidence"
            root.mkdir()
            sym_artifact = root / "link_artifact.txt"
            os.symlink(outside, sym_artifact)
            _write_json(
                root / "sym_artifact_gate.json",
                _make_record(
                    gate_id="L200_sym_artifact",
                    artifact_sha256=outside_sha,
                    artifact_path="link_artifact.txt",
                ),
            )
            _write_json(
                root / "traversal_gate.json",
                _make_record(
                    gate_id="L200_traversal",
                    artifact_sha256=outside_sha,
                    artifact_path="../outside_secret.txt",
                ),
            )
            outside_json = base / "outside_gate.json"
            _write_json(outside_json, _make_record(gate_id="L200_sym_json"))
            os.symlink(outside_json, root / "sym_gate.json")
            report = scorecard.evaluate_scorecard([root], now_utc=FIXED_NOW)
            self.assertFalse(report["passed"])
            codes = {item["code"] for item in report["rejections"]}
            self.assertIn("symlink_escape", codes)
            self.assertIn("path_traversal", codes)
            self.assertEqual(report["summary"]["valid_records"], 0)

    def test_symlink_root_directory_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            real_dir = base / "real_dir"
            _write_json(real_dir / "g1.json", _make_record(gate_id="L200_real"))
            sym_dir = base / "sym_dir"
            os.symlink(real_dir, sym_dir)
            report = scorecard.evaluate_scorecard([sym_dir], now_utc=FIXED_NOW)
            self.assertFalse(report["passed"])
            self.assertEqual(report["rejections"][0]["code"], "symlink_escape")

    def test_expired_future_and_non_utc_timestamps_rejected(self) -> None:
        expired_ts = (FIXED_NOW - timedelta(hours=25)).strftime("%Y-%m-%dT%H:%M:%SZ")
        future_ts = (FIXED_NOW + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.assertRaises(scorecard.ValidationError) as ctx_exp:
            scorecard.validate_gate_evidence(_make_record(timestamp_utc=expired_ts), now_utc=FIXED_NOW)
        self.assertEqual(ctx_exp.exception.code, "stale_timestamp")
        with self.assertRaises(scorecard.ValidationError) as ctx_fut:
            scorecard.validate_gate_evidence(_make_record(timestamp_utc=future_ts), now_utc=FIXED_NOW)
        self.assertEqual(ctx_fut.exception.code, "future_timestamp")
        for bad_ts in ("2026-12-31T11:30:00+08:00", "2026-12-31T11:30:00", "2026-12-31"):
            with self.assertRaises(scorecard.ValidationError) as ctx_fmt:
                scorecard.validate_gate_evidence(_make_record(timestamp_utc=bad_ts), now_utc=FIXED_NOW)
            self.assertEqual(ctx_fmt.exception.code, "invalid_timestamp")

    def test_missing_required_gate_and_duplicate_gate_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "gates"
            _write_json(root / "a.json", _make_record(gate_id="L195_client_smoke"))
            _write_json(root / "b.json", _make_record(gate_id="L195_client_smoke"))
            report = scorecard.evaluate_scorecard(
                [root],
                required_gates=["L195_client_smoke", "L196_sbox_handshake"],
                now_utc=FIXED_NOW,
            )
            self.assertFalse(report["passed"])
            self.assertEqual(report["missing_required_gates"], ["L196_sbox_handshake"])
            self.assertEqual(report["rejections"][0]["code"], "duplicate_gate_id")

    def test_readonly_heterogeneous_adapters_and_no_forgery_completion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "legacy"
            l109_sha = _write_artifact(root, "artifacts/l109.sarif", b"sarif-data")
            l125_sha = _write_artifact(root, "artifacts/l125.sqlite", b"sqlite-snap")
            l109_raw = {
                "tool": "L109JavaAntiCheatScanner",
                "files_scanned": 42,
                "summary": {
                    "total_findings": 0,
                    "active_findings": 0,
                    "baseline_invalid_count": 0,
                    "baseline_expired_count": 0,
                },
                "artifact_sha256": l109_sha,
                "artifact_path": "artifacts/l109.sarif",
                "timestamp_utc": VALID_TS,
            }
            l125_raw = {
                "observed_tps": 310.5,
                "writer_errors": 0,
                "foreign_key_violations": 0,
                "torn_transfers": 0,
                "hot_backup_success_rate": 1.0,
                "integrity_check": "ok",
                "sha256_all_verified": True,
                "pitr_watermarks_all_ok": True,
                "checkpoints": [{"sha256": l125_sha}],
                "passed": True,
                "artifact_path": "artifacts/l125.sqlite",
                "timestamp_utc": VALID_TS,
            }
            l109_file = root / "l109_report.json"
            l125_file = root / "l125_report.json"
            _write_json(l109_file, l109_raw)
            _write_json(l125_file, l125_raw)
            before_bytes = (l109_file.read_bytes(), l125_file.read_bytes())
            report = scorecard.evaluate_scorecard(
                [root],
                required_gates=["L109_java_anticheat", "L125_snapshot_dr"],
                now_utc=FIXED_NOW,
            )
            self.assertTrue(report["passed"])
            self.assertEqual((l109_file.read_bytes(), l125_file.read_bytes()), before_bytes)

            incomplete_dir = Path(tmp) / "incomplete_legacy"
            _write_json(
                incomplete_dir / "phase18.json",
                {"run_id": "P18", "counts": {"failed": 0, "not_run": 0}, "case_sources": {}},
            )
            bad_report = scorecard.evaluate_scorecard([incomplete_dir], now_utc=FIXED_NOW)
            self.assertFalse(bad_report["passed"])
            self.assertEqual(bad_report["summary"]["valid_records"], 0)

    def test_no_bypass_cli_switches_and_cli_exit_codes(self) -> None:
        parser = scorecard.build_arg_parser()
        option_strings = {opt for action in parser._actions for opt in action.option_strings}
        forbidden = {
            "--skip-verify",
            "--allow-stale",
            "--ignore-sha256",
            "--no-verify",
            "--force-pass",
        }
        self.assertTrue(option_strings.isdisjoint(forbidden))
        with self.assertRaises(ValueError):
            scorecard.evaluate_scorecard([], max_age_seconds=scorecard.MAX_ALLOWED_AGE_SECONDS + 1)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cli_ok"
            out_file = Path(tmp) / "scorecard.json"
            now_str = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            _write_json(root / "ok.json", _make_record(gate_id="L200_cli_ok", timestamp_utc=now_str))
            with patch("sys.stdout", new=io.StringIO()):
                code = scorecard.main([
                    "--client-dir", str(root),
                    "--required-gate", "L200_cli_ok",
                    "--output", str(out_file),
                ])
            self.assertEqual(code, 0)
            self.assertTrue(out_file.is_file())


if __name__ == "__main__":
    unittest.main()
