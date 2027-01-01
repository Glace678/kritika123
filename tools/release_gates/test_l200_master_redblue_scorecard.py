#!/usr/bin/env python3
# 【模块职责】验证 L200 统一总计分板的 8 字段契约、防伪造路径守卫、四维加权一票否决与确定性双格式战报。
# 【上游入口与下游输出】由 unittest 执行；在临时目录构造双仓模拟证据并断言裁决、退出码与字节级一致性。
# 【线程模型与不变量】全部测试产物隔离在 TemporaryDirectory，不触碰仓库存量文件，零第三方依赖。
# 【安全修改指南】新增红线、适配器或安全守卫时须同步补充负向阻断用例，严禁弱化断言。
"""Comprehensive unittest suite for tools/release_gates/master_redblue_scorecard.py."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import inspect
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from typing import Any

SCRIPT_PATH = Path(__file__).resolve().parent / "master_redblue_scorecard.py"
FIXED_NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)
VALID_TS = "2026-12-31T11:30:00Z"


def _load_module():
    spec = importlib.util.spec_from_file_location("master_redblue_scorecard", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["master_redblue_scorecard"] = mod
    spec.loader.exec_module(mod)
    return mod


SC = _load_module()

COMPLIANT_GATES: tuple[tuple[str, str, str, dict[str, Any]], ...] = (
    ("kritika_zero", "redblue_coverage", "L188_FUZZ_PROTOCOL", {"fuzz_pass_rate": 100.0}),
    ("kritika_zero", "redblue_coverage", "L189_CONCURRENT_DOUBLE_SPEND", {"double_spend_leaks": 0}),
    ("kritika_zero", "redblue_coverage", "L190_POWEROFF_CHAOS", {"recovery_pass_rate": 100.0}),
    ("kritika_zero", "redblue_coverage", "L191_CONTAINER_BLAST", {"blast_pass_rate": 100.0}),
    ("kritika123", "anti_cheat_closure", "L192_ANTI_INJECT_WHITELIST",
     {"closure_rate": 100.0, "closed_holes": 10, "total_holes": 10, "open_holes": 0}),
    ("kritika123", "anti_cheat_closure", "L193_TABLE_TAMPER_SHA256",
     {"closure_rate": 100.0, "closed_holes": 8, "total_holes": 8, "open_holes": 0}),
    ("kritika_zero", "anti_cheat_closure", "L194_PROTOCOL_OFFSET_GUARD",
     {"closure_rate": 100.0, "closed_holes": 6, "total_holes": 6, "open_holes": 0}),
    ("kritika_zero", "anti_cheat_closure", "L195_COMBO_MACRO_STATS",
     {"closure_rate": 100.0, "closed_holes": 5, "total_holes": 5, "open_holes": 0}),
    ("kritika_zero", "vanilla_protocol_parity", "L196_OPCODE_S2C_PARITY", {"protocol_drift_count": 0}),
    ("kritika123", "vanilla_protocol_parity", "L197_VANILLA_FORMULA_PARITY",
     {"formula_drift_count": 0, "gold_delta": 0, "damage_delta": 0}),
    ("kritika123", "vanilla_protocol_parity", "L198_LOCALIZATION_ACTION_PARITY",
     {"formula_drift_count": 0, "protocol_drift_count": 0}),
    ("kritika123", "perf_stability_redline", "L199_FRAME_TIME_BUDGET",
     {"p99_frame_ms": 14.2, "one_percent_low_ms": 17.8}),
    ("kritika123", "perf_stability_redline", "L199_DRAWCALL_VRAM_BUDGET",
     {"draw_calls": 1120, "vram_mb": 1640.0}),
    ("kritika123", "perf_stability_redline", "L199_CROSS_PLATFORM_PHYSICS",
     {"physics_determinism_drift": 0.0}),
)


def _write_artifact(root: Path, rel_path: str, content: bytes) -> str:
    target = root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _make_record(
    gate_id: str = "L195_COMBO_MACRO_STATS", repo: str = "kritika123",
    pillar: str = "anti_cheat_closure", passed: Any = True, blocking: Any = True,
    metrics: Any = None, artifact_sha256: str | None = None,
    timestamp_utc: str = VALID_TS, artifact_path: str | None = None, score: float | None = None,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "gate_id": gate_id, "repo": repo, "pillar": pillar,
        "passed": passed, "blocking": blocking,
        "metrics": metrics if metrics is not None else {"checks_passed": 10, "errors": 0, "ok": True},
        "artifact_sha256": artifact_sha256 or ("a" * 64), "timestamp_utc": timestamp_utc,
    }
    if artifact_path is not None:
        rec["artifact_path"] = artifact_path
    if score is not None:
        rec["score"] = score
    return rec


def _build_dual_repo_dirs(base: Path) -> tuple[Path, Path]:
    client_dir, server_dir = base / "client_evidence", base / "server_evidence"
    client_dir.mkdir(parents=True, exist_ok=True)
    server_dir.mkdir(parents=True, exist_ok=True)
    for repo, pillar, gid, metrics in COMPLIANT_GATES:
        root = client_dir if repo == "kritika123" else server_dir
        rel = f"artifacts/{gid}.bin"
        sha = _write_artifact(root, rel, f"evidence:{gid}:ok\n".encode("utf-8"))
        _write_json(
            root / f"{gid}.json",
            _make_record(gid, repo, pillar, True, True, dict(metrics), sha, VALID_TS, rel, 100.0),
        )
    return client_dir, server_dir


def _run_cli(args: list[str]) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with redirect_stdout(out_buf), redirect_stderr(err_buf):
        code = SC.main(args)
    return code, out_buf.getvalue(), err_buf.getvalue()


class TestL200UnifiedRedBlueScorecard(unittest.TestCase):
    """Verify unified contract, security guards, 4-pillar scoring, veto rules, and determinism."""

    def test_compliant_dual_repo_returns_go_and_writes_both_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            c_dir, s_dir = _build_dual_repo_dirs(base)
            out_dir = base / "out"
            code, stdout, stderr = _run_cli([
                "--client-dir", str(c_dir), "--server-dir", str(s_dir),
                "--reference-utc", "2026-12-31T12:00:00Z", "--output-dir", str(out_dir), "--json",
            ])
            self.assertEqual(code, SC.EXIT_GO, msg=stderr)
            report = json.loads(stdout)
            self.assertEqual(report["verdict"], SC.VERDICT_GO)
            self.assertEqual(report["total_score"], 100.0)
            self.assertEqual(report["veto_count"], 0)
            self.assertEqual(set(report["dimensions"].keys()), set(SC.ALLOWED_PILLARS))
            self.assertEqual(report["global_sha256"], SC.compute_global_sha256(report))
            self.assertTrue((out_dir / "scorecard.json").is_file())
            md_text = (out_dir / "SCORECARD.md").read_text(encoding="utf-8")
            self.assertIn(SC.VERDICT_GO, md_text)
            self.assertIn(report["global_sha256"], md_text)
            self.assertIn("四大作战维度雷达表", md_text)

    def test_veto_1_anti_cheat_missing_one_hole_blocks_high_score(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c_dir, s_dir = _build_dual_repo_dirs(Path(tmp))
            path = c_dir / "L192_ANTI_INJECT_WHITELIST.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            data["score"] = 95.0
            data["metrics"].update({"closed_holes": 9, "open_holes": 1, "closure_rate": 90.0})
            _write_json(path, data)
            rep = SC.evaluate_scorecard([c_dir, s_dir], now_utc=FIXED_NOW)
            self.assertGreaterEqual(rep["total_score"], 98.0)
            self.assertEqual(rep["verdict"], SC.VERDICT_BLOCKED)
            self.assertEqual(rep["exit_code"], SC.EXIT_BLOCKED)
            codes = {v["code"] for v in rep["veto_reasons"]}
            expected = {"ANTI_CHEAT_CLOSURE_BELOW_100", "ANTI_CHEAT_OPEN_HOLES", "ANTI_CHEAT_HOLE_GAP"}
            self.assertTrue(expected <= codes)

    def test_veto_2_vanilla_formula_off_by_one_gold_blocks_high_score(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c_dir, s_dir = _build_dual_repo_dirs(Path(tmp))
            path = c_dir / "L197_VANILLA_FORMULA_PARITY.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            data["score"] = 99.0
            data["metrics"]["gold_delta"] = 1
            _write_json(path, data)
            rep = SC.evaluate_scorecard([c_dir, s_dir], now_utc=FIXED_NOW)
            self.assertGreaterEqual(rep["total_score"], 99.0)
            self.assertEqual(rep["verdict"], SC.VERDICT_BLOCKED)
            self.assertEqual(rep["exit_code"], SC.EXIT_BLOCKED)
            self.assertIn("VANILLA_GOLD_FORMULA_DELTA", {v["code"] for v in rep["veto_reasons"]})

    def test_veto_3_missing_required_gate_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c_dir, s_dir = _build_dual_repo_dirs(Path(tmp))
            (s_dir / "L190_POWEROFF_CHAOS.json").unlink()
            rep = SC.evaluate_scorecard([c_dir, s_dir], now_utc=FIXED_NOW)
            self.assertEqual(rep["verdict"], SC.VERDICT_BLOCKED)
            self.assertEqual(rep["exit_code"], SC.EXIT_BLOCKED)
            self.assertTrue(any(
                v["code"] == "MISSING_REQUIRED_GATE" and v["gate_id"] == "L190_POWEROFF_CHAOS"
                for v in rep["veto_reasons"]
            ))

    def test_veto_4_sha256_tampering_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c_dir, s_dir = _build_dual_repo_dirs(Path(tmp))
            (c_dir / "artifacts/L193_TABLE_TAMPER_SHA256.bin").write_bytes(b"tampered-bytes")
            rep = SC.evaluate_scorecard([c_dir, s_dir], now_utc=FIXED_NOW)
            self.assertEqual(rep["verdict"], SC.VERDICT_BLOCKED)
            self.assertEqual(rep["exit_code"], SC.EXIT_BLOCKED)
            self.assertIn("sha256_mismatch", {v["code"] for v in rep["veto_reasons"]})

    def test_veto_5_historical_baseline_regression_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            c_dir, s_dir = _build_dual_repo_dirs(base)
            prev_rep = SC.evaluate_scorecard([c_dir, s_dir], now_utc=FIXED_NOW)
            baseline_path = base / "baseline.json"
            _write_json(baseline_path, prev_rep)
            gate_path = s_dir / "L188_FUZZ_PROTOCOL.json"
            data = json.loads(gate_path.read_text(encoding="utf-8"))
            data["score"] = 96.0
            _write_json(gate_path, data)
            code, stdout, _ = _run_cli([
                "--client-dir", str(c_dir), "--server-dir", str(s_dir),
                "--baseline", str(baseline_path), "--reference-utc", "2026-12-31T12:00:00Z", "--json",
            ])
            self.assertEqual(code, SC.EXIT_BLOCKED)
            rep = json.loads(stdout)
            codes = {v["code"] for v in rep["veto_reasons"]}
            self.assertTrue({"BASELINE_SCORE_REGRESSION", "BASELINE_DIMENSION_REGRESSION"} <= codes)
            self.assertLess(rep["baseline_diff"]["total_delta"], 0.0)

    def test_perf_redline_empty_artifact_and_blocking_downgrade_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c_dir, s_dir = _build_dual_repo_dirs(Path(tmp))
            p_path = c_dir / "L199_FRAME_TIME_BUDGET.json"
            p_data = json.loads(p_path.read_text(encoding="utf-8"))
            p_data["metrics"]["p99_frame_ms"] = 18.5
            _write_json(p_path, p_data)
            f_path = s_dir / "L188_FUZZ_PROTOCOL.json"
            f_data = json.loads(f_path.read_text(encoding="utf-8"))
            f_data["blocking"], f_data["passed"] = False, False
            _write_json(f_path, f_data)
            (s_dir / "artifacts/L191_CONTAINER_BLAST.bin").write_bytes(b"")
            rep = SC.evaluate_scorecard([c_dir, s_dir], now_utc=FIXED_NOW)
            self.assertEqual(rep["exit_code"], SC.EXIT_BLOCKED)
            codes = {v["code"] for v in rep["veto_reasons"]}
            self.assertTrue({"PERF_P99_FRAME_EXCEEDED", "BLOCKING_GATE_FAILED", "empty_artifact"} <= codes)

    def test_absolute_path_symlink_and_traversal_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            outside = base / "secret.txt"
            outside.write_bytes(b"secret")
            out_sha = hashlib.sha256(b"secret").hexdigest()
            root = base / "ev"
            root.mkdir()
            os.symlink(outside, root / "sym_art.txt")
            _write_json(
                root / "a_abs.json",
                _make_record("L200_abs", artifact_sha256=out_sha, artifact_path=str(outside)),
            )
            _write_json(
                root / "b_trav.json",
                _make_record("L200_trav", artifact_sha256=out_sha, artifact_path="../secret.txt"),
            )
            _write_json(
                root / "c_sym.json",
                _make_record("L200_sym", artifact_sha256=out_sha, artifact_path="sym_art.txt"),
            )
            ext_json = base / "ext.json"
            _write_json(ext_json, _make_record("L200_ext"))
            os.symlink(ext_json, root / "d_sym.json")
            rep = SC.evaluate_scorecard([root], required_gates=[], now_utc=FIXED_NOW)
            self.assertEqual(rep["exit_code"], SC.EXIT_BLOCKED)
            codes = {v["code"] for v in rep["veto_reasons"]}
            self.assertTrue({"path_traversal", "symlink_escape"} <= codes)
            self.assertEqual(rep["valid_records"], 0)
            sym_dir = base / "sym_root"
            os.symlink(root, sym_dir)
            rep2 = SC.evaluate_scorecard([sym_dir], required_gates=[], now_utc=FIXED_NOW)
            self.assertEqual(rep2["veto_reasons"][0]["code"], "symlink_escape")

    def test_timestamp_forged_greenlight_and_contract_validation(self) -> None:
        for field in SC.REQUIRED_FIELDS:
            rec = _make_record()
            del rec[field]
            with self.assertRaises(SC.ValidationError) as ctx:
                SC.validate_gate_evidence(rec, now_utc=FIXED_NOW)
            self.assertEqual(ctx.exception.code, "missing_required_field")
        expired = (FIXED_NOW - timedelta(hours=25)).strftime("%Y-%m-%dT%H:%M:%SZ")
        future = (FIXED_NOW + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.assertRaises(SC.ValidationError) as ctx_e:
            SC.validate_gate_evidence(_make_record(timestamp_utc=expired), now_utc=FIXED_NOW)
        self.assertEqual(ctx_e.exception.code, "stale_timestamp")
        with self.assertRaises(SC.ValidationError) as ctx_f:
            SC.validate_gate_evidence(_make_record(timestamp_utc=future), now_utc=FIXED_NOW)
        self.assertEqual(ctx_f.exception.code, "future_timestamp")
        forged_cases = (
            {"errors": 1}, {"edge_probe_crashes": 2}, {"sha256_verified": False},
            {"pass_rate": 0.95}, {"hash_stale": True},
        )
        for forged in forged_cases:
            with self.assertRaises(SC.ValidationError) as ctx_m:
                SC.validate_gate_evidence(_make_record(passed=True, metrics=forged), now_utc=FIXED_NOW)
            self.assertEqual(ctx_m.exception.code, "metrics_passed_contradiction")

    def test_readonly_heterogeneous_adapters_cover_all_six_formats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "legacy"
            sha = _write_artifact(root, "artifacts/ev.bin", b"legacy-ok")
            fixtures = {
                "p18.json": {
                    "counts": {"failed": 0, "not_run": 0}, "case_sources": {},
                    "artifact_sha256": sha, "artifact_path": "artifacts/ev.bin", "timestamp_utc": VALID_TS,
                },
                "l109.json": {
                    "tool": "L109JavaAntiCheatScanner", "files_scanned": 12,
                    "summary": {"active_findings": 0}, "artifact_sha256": sha, "timestamp_utc": VALID_TS,
                },
                "l115.json": {
                    "gate": "l115_formula_parity_gate", "baseline_max_java_lua_rel_error": 0.0,
                    "hash_audit": {"stale": False, "current_sha256": sha}, "timestamp_utc": VALID_TS,
                },
                "l125.json": {
                    "observed_tps": 320.0, "writer_errors": 0, "hot_backup_success_rate": 1.0,
                    "sha256_all_verified": True, "pitr_watermarks_all_ok": True,
                    "checkpoints": [{"sha256": sha}], "passed": True, "timestamp_utc": VALID_TS,
                },
                "perf.json": {
                    "schema": "client_perf_metrics", "passed": True,
                    "frame_summary": {"p99_ms": 13.5, "avg_fps": 120.0},
                    "artifact_sha256": sha, "timestamp_utc": VALID_TS,
                },
                "l173.json": {
                    "gate": "L173_GetDisassembleFee", "status": "PASS", "normal_domain_cases": 50,
                    "normal_domain_diffs": 0, "edge_probe_crashes": 0,
                    "artifact_sha256": sha, "timestamp_utc": VALID_TS,
                },
            }
            for fname, payload in fixtures.items():
                _write_json(root / fname, payload)
            before = {f: (root / f).read_bytes() for f in fixtures}
            req = ["PHASE18_FINAL_EVIDENCE_INDEX", "L109_java_anticheat", "L115_formula_parity",
                   "L125_snapshot_dr", "ClientPerfMetrics", "L173_GetDisassembleFee"]
            rep = SC.evaluate_scorecard([root], required_gates=req, now_utc=FIXED_NOW)
            self.assertEqual(rep["verdict"], SC.VERDICT_GO, msg=rep["veto_reasons"])
            self.assertEqual(rep["valid_records"], 6)
            self.assertEqual({f: (root / f).read_bytes() for f in fixtures}, before)
            bad_dir = Path(tmp) / "incomplete"
            _write_json(bad_dir / "p18.json", {"counts": {"failed": 0, "not_run": 0}, "case_sources": {}})
            bad_rep = SC.evaluate_scorecard([bad_dir], required_gates=[], now_utc=FIXED_NOW)
            self.assertEqual(bad_rep["exit_code"], SC.EXIT_BLOCKED)

    def test_bypass_switches_rejected_and_signature_clean(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            c_dir, s_dir = _build_dual_repo_dirs(Path(tmp))
            for flag in ("--skip", "--force", "--allow-fail", "--ignore-blocking", "--no-verify", "--force-pass"):
                code, _, stderr = _run_cli(["--client-dir", str(c_dir), "--server-dir", str(s_dir), flag])
                self.assertEqual(code, SC.EXIT_CLI_ERROR, msg=f"{flag} must exit 1")
                self.assertIn("CLI_INPUT_ERROR", stderr)
            sig = inspect.signature(SC.evaluate_scorecard)
            forbidden = {"skip", "force", "allow_fail", "ignore_blocking", "override"}
            self.assertTrue(forbidden.isdisjoint(sig.parameters))

    def test_byte_determinism_across_two_subprocess_runs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            c_dir, s_dir = _build_dual_repo_dirs(base)
            out1, out2 = base / "run1", base / "run2"
            for out_dir in (out1, out2):
                proc = subprocess.run(
                    [
                        sys.executable, str(SCRIPT_PATH),
                        "--client-dir", str(c_dir), "--server-dir", str(s_dir),
                        "--reference-utc", "2026-12-31T12:00:00Z", "--output-dir", str(out_dir),
                    ],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(proc.returncode, SC.EXIT_GO, msg=proc.stderr)
            for fname in ("scorecard.json", "SCORECARD.md"):
                b1, b2 = (out1 / fname).read_bytes(), (out2 / fname).read_bytes()
                self.assertEqual(hashlib.sha256(b1).hexdigest(), hashlib.sha256(b2).hexdigest())
            parsed = json.loads((out1 / "scorecard.json").read_text(encoding="utf-8"))
            self.assertEqual(parsed["global_sha256"], SC.compute_global_sha256(parsed))


if __name__ == "__main__":
    unittest.main()
