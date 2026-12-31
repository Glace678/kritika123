# 【模块职责】验证主裁决脚本四大维度加权评分、5 类必检阻断注入与反绕过契约。
# 【上游入口与下游输出】由 unittest 执行；在临时目录构造模拟证据包并断言裁决与退出码。
# 【线程模型与不变量】所有测试产物写入 TemporaryDirectory，不触碰仓库既有文件。
# 【安全修改指南】新增红线或维度规则时，必须同步补充对应负向阻断用例与退出码断言。
"""Unit tests for tools/release_gates/master_redblue_scorecard.py."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import inspect
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

SCRIPT_PATH = Path(__file__).resolve().parent / "master_redblue_scorecard.py"


def _load_scorecard_module():
    spec = importlib.util.spec_from_file_location("master_redblue_scorecard", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["master_redblue_scorecard"] = module
    spec.loader.exec_module(module)
    return module


SCORECARD = _load_scorecard_module()


def _write_artifact(root: Path, rel_path: str, payload: dict[str, Any]) -> dict[str, str]:
    target = root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    target.write_bytes(raw)
    return {"path": rel_path, "sha256": hashlib.sha256(raw).hexdigest()}


COMPLIANT_GATE_SPECS: tuple[tuple[str, str, dict[str, Any]], ...] = (
    ("redblue_coverage", "L188_FUZZ_PROTOCOL", {"fuzz_pass_rate": 100.0}),
    ("redblue_coverage", "L189_CONCURRENT_DOUBLE_SPEND", {"double_spend_leaks": 0}),
    ("redblue_coverage", "L190_POWEROFF_CHAOS", {"recovery_pass_rate": 100.0}),
    ("redblue_coverage", "L191_CONTAINER_BLAST", {"blast_pass_rate": 100.0}),
    (
        "anti_cheat_closure",
        "L192_ANTI_INJECT_WHITELIST",
        {"closure_rate": 100.0, "closed_holes": 10, "total_holes": 10, "open_holes": 0},
    ),
    (
        "anti_cheat_closure",
        "L193_TABLE_TAMPER_SHA256",
        {"closure_rate": 100.0, "closed_holes": 8, "total_holes": 8, "open_holes": 0},
    ),
    (
        "anti_cheat_closure",
        "L194_PROTOCOL_OFFSET_GUARD",
        {"closure_rate": 100.0, "closed_holes": 6, "total_holes": 6, "open_holes": 0},
    ),
    (
        "anti_cheat_closure",
        "L195_COMBO_MACRO_STATS",
        {"closure_rate": 100.0, "closed_holes": 5, "total_holes": 5, "open_holes": 0},
    ),
    ("vanilla_protocol_parity", "L196_OPCODE_S2C_PARITY", {"protocol_drift_count": 0}),
    (
        "vanilla_protocol_parity",
        "L197_VANILLA_FORMULA_PARITY",
        {"formula_drift_count": 0, "gold_delta": 0, "damage_delta": 0},
    ),
    (
        "vanilla_protocol_parity",
        "L198_LOCALIZATION_ACTION_PARITY",
        {"formula_drift_count": 0, "protocol_drift_count": 0},
    ),
    (
        "perf_stability_redline",
        "L199_FRAME_TIME_BUDGET",
        {"p99_frame_ms": 14.2, "one_percent_low_ms": 17.8},
    ),
    (
        "perf_stability_redline",
        "L199_DRAWCALL_VRAM_BUDGET",
        {"draw_calls": 1120, "vram_mb": 1640.0},
    ),
    (
        "perf_stability_redline",
        "L199_CROSS_PLATFORM_PHYSICS",
        {"physics_determinism_drift": 0.0},
    ),
)


def _build_compliant_bundle(root: Path) -> dict[str, Any]:
    """Create a fully compliant 4-dimension evidence bundle with real SHA-256 artifacts."""
    gates: list[dict[str, Any]] = []
    for dim, gate_id, metrics in COMPLIANT_GATE_SPECS:
        artifact = _write_artifact(root, f"raw/{gate_id}.json", {"gate": gate_id, "ok": True})
        gates.append({
            "gate_id": gate_id,
            "dimension": dim,
            "blocking": True,
            "passed": True,
            "score": 100.0,
            "metrics": copy.deepcopy(metrics),
            "artifacts": [artifact],
        })
    manifest_art = _write_artifact(root, "raw/bundle_manifest.json", {"run_id": "L200-SIM-001"})
    return {
        "run_id": "L200-SIM-001",
        "artifacts": [manifest_art],
        "gates": gates,
    }


def _find_gate(bundle: dict[str, Any], gate_id: str) -> dict[str, Any]:
    for gate in bundle["gates"]:
        if gate["gate_id"] == gate_id:
            return gate
    raise KeyError(gate_id)


def _run_cli(args: list[str]) -> tuple[int, str, str]:
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
        code = SCORECARD.main(args)
    return code, stdout_buf.getvalue(), stderr_buf.getvalue()


class TestMasterRedblueScorecard(unittest.TestCase):
    """Verify four-dimension weighted scoring and unbypassable veto rules."""

    def test_compliant_bundle_returns_go_and_exit_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = _build_compliant_bundle(root)
            evidence_path = root / "evidence.json"
            evidence_path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")

            out_path = root / "verdict.json"
            code, stdout, stderr = _run_cli(
                ["--evidence", str(evidence_path), "--output", str(out_path), "--json"]
            )
            self.assertEqual(code, SCORECARD.EXIT_GO, msg=stderr)
            payload = json.loads(stdout)
            self.assertEqual(payload["verdict"], SCORECARD.VERDICT_GO)
            self.assertEqual(payload["total_score"], 100.0)
            self.assertEqual(payload["veto_count"], 0)
            self.assertEqual(
                set(payload["dimensions"].keys()),
                {
                    "redblue_coverage",
                    "anti_cheat_closure",
                    "vanilla_protocol_parity",
                    "perf_stability_redline",
                },
            )
            for dim in payload["dimensions"].values():
                self.assertEqual(dim["weight"], 25.0)
                self.assertEqual(dim["score"], 100.0)
                self.assertEqual(dim["weighted_score"], 25.0)
            self.assertTrue(out_path.is_file())

    def test_veto_1_anti_cheat_missing_one_hole_blocks_even_with_high_score(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = _build_compliant_bundle(root)
            gate = _find_gate(bundle, "L192_ANTI_INJECT_WHITELIST")
            gate["score"] = 95.0
            gate["metrics"]["closed_holes"] = 9
            gate["metrics"]["open_holes"] = 1
            gate["metrics"]["closure_rate"] = 90.0

            result = SCORECARD.evaluate_scorecard(bundle, base_dir=root)
            self.assertGreaterEqual(result["total_score"], 98.0)
            self.assertEqual(result["verdict"], SCORECARD.VERDICT_BLOCKED)
            self.assertEqual(result["exit_code"], SCORECARD.EXIT_BLOCKED)
            codes = {item["code"] for item in result["veto_reasons"]}
            self.assertIn("ANTI_CHEAT_CLOSURE_BELOW_100", codes)
            self.assertIn("ANTI_CHEAT_OPEN_HOLES", codes)
            self.assertIn("ANTI_CHEAT_HOLE_GAP", codes)

    def test_veto_2_vanilla_formula_off_by_one_gold_blocks_even_with_high_score(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = _build_compliant_bundle(root)
            gate = _find_gate(bundle, "L197_VANILLA_FORMULA_PARITY")
            gate["score"] = 99.0
            gate["metrics"]["gold_delta"] = 1
            gate["metrics"]["formula_drift_count"] = 1

            result = SCORECARD.evaluate_scorecard(bundle, base_dir=root)
            self.assertGreaterEqual(result["total_score"], 99.0)
            self.assertEqual(result["verdict"], SCORECARD.VERDICT_BLOCKED)
            self.assertEqual(result["exit_code"], SCORECARD.EXIT_BLOCKED)
            codes = {item["code"] for item in result["veto_reasons"]}
            self.assertIn("VANILLA_GOLD_FORMULA_DELTA", codes)
            self.assertIn("VANILLA_FORMULA_DRIFT", codes)
            self.assertTrue(
                any(r["gate_id"] == "L197_VANILLA_FORMULA_PARITY" for r in result["veto_reasons"])
            )

    def test_veto_3_missing_required_gate_report_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = _build_compliant_bundle(root)
            bundle["gates"] = [
                g for g in bundle["gates"] if g["gate_id"] != "L190_POWEROFF_CHAOS"
            ]

            result = SCORECARD.evaluate_scorecard(bundle, base_dir=root)
            self.assertEqual(result["verdict"], SCORECARD.VERDICT_BLOCKED)
            self.assertEqual(result["exit_code"], SCORECARD.EXIT_BLOCKED)
            self.assertTrue(
                any(
                    r["code"] == "MISSING_REQUIRED_GATE"
                    and r["gate_id"] == "L190_POWEROFF_CHAOS"
                    and r["dimension"] == "redblue_coverage"
                    for r in result["veto_reasons"]
                )
            )

    def test_veto_4_evidence_sha256_tampering_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = _build_compliant_bundle(root)
            tampered_file = root / "raw/L193_TABLE_TAMPER_SHA256.json"
            tampered_file.write_text('{"gate": "L193_TABLE_TAMPER_SHA256", "ok": false}', "utf-8")

            result = SCORECARD.evaluate_scorecard(bundle, base_dir=root)
            self.assertEqual(result["verdict"], SCORECARD.VERDICT_BLOCKED)
            self.assertEqual(result["exit_code"], SCORECARD.EXIT_BLOCKED)
            self.assertTrue(
                any(
                    r["code"] == "ANTI_TAMPER_SHA256_MISMATCH"
                    and r["gate_id"] == "L193_TABLE_TAMPER_SHA256"
                    for r in result["veto_reasons"]
                )
            )

    def test_veto_5_historical_score_regression_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = _build_compliant_bundle(root)
            gate = _find_gate(bundle, "L188_FUZZ_PROTOCOL")
            gate["score"] = 96.0
            baseline = {
                "total_score": 100.0,
                "dimensions": {
                    "redblue_coverage": 100.0,
                    "anti_cheat_closure": 100.0,
                    "vanilla_protocol_parity": 100.0,
                    "perf_stability_redline": 100.0,
                },
            }
            evidence_path = root / "evidence.json"
            baseline_path = root / "baseline.json"
            evidence_path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
            baseline_path.write_text(json.dumps(baseline, ensure_ascii=False), encoding="utf-8")

            code, stdout, _ = _run_cli(
                ["--evidence", str(evidence_path), "--baseline", str(baseline_path), "--json"]
            )
            self.assertEqual(code, SCORECARD.EXIT_BLOCKED)
            payload = json.loads(stdout)
            self.assertEqual(payload["verdict"], SCORECARD.VERDICT_BLOCKED)
            codes = {item["code"] for item in payload["veto_reasons"]}
            self.assertIn("BASELINE_SCORE_REGRESSION", codes)
            self.assertIn("BASELINE_DIMENSION_REGRESSION", codes)

    def test_perf_redline_and_empty_artifact_and_blocking_downgrade_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = _build_compliant_bundle(root)
            perf_gate = _find_gate(bundle, "L199_FRAME_TIME_BUDGET")
            perf_gate["metrics"]["p99_frame_ms"] = 18.5
            fuzz_gate = _find_gate(bundle, "L188_FUZZ_PROTOCOL")
            fuzz_gate["blocking"] = False
            fuzz_gate["passed"] = False
            empty_file = root / "raw/L191_CONTAINER_BLAST.json"
            empty_file.write_bytes(b"")

            result = SCORECARD.evaluate_scorecard(bundle, base_dir=root)
            self.assertEqual(result["verdict"], SCORECARD.VERDICT_BLOCKED)
            self.assertEqual(result["exit_code"], SCORECARD.EXIT_BLOCKED)
            codes = {item["code"] for item in result["veto_reasons"]}
            self.assertIn("PERF_P99_FRAME_EXCEEDED", codes)
            self.assertIn("BLOCKING_GATE_FAILED", codes)
            self.assertIn("ANTI_TAMPER_EMPTY_ARTIFACT", codes)

    def test_cli_forbids_bypass_switches_and_returns_cli_error_code(self) -> None:
        forbidden_flags = ("--skip", "--force", "--allow-fail", "--ignore-blocking")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = _build_compliant_bundle(root)
            evidence_path = root / "evidence.json"
            evidence_path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")

            for flag in forbidden_flags:
                code, _, stderr = _run_cli(["--evidence", str(evidence_path), flag])
                self.assertEqual(code, SCORECARD.EXIT_CLI_ERROR, msg=f"{flag} must exit 1")
                self.assertIn("CLI_INPUT_ERROR", stderr)

            sig = inspect.signature(SCORECARD.evaluate_scorecard)
            forbidden_params = {"skip", "force", "allow_fail", "ignore_blocking", "override"}
            self.assertTrue(forbidden_params.isdisjoint(sig.parameters.keys()))

    def test_subprocess_cli_exit_codes_for_go_and_nogo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            go_bundle = _build_compliant_bundle(root)
            go_path = root / "go.json"
            go_path.write_text(json.dumps(go_bundle, ensure_ascii=False), encoding="utf-8")

            nogo_bundle = copy.deepcopy(go_bundle)
            _find_gate(nogo_bundle, "L197_VANILLA_FORMULA_PARITY")["metrics"]["gold_delta"] = -1
            nogo_path = root / "nogo.json"
            nogo_path.write_text(json.dumps(nogo_bundle, ensure_ascii=False), encoding="utf-8")

            proc_go = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--evidence", str(go_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_go.returncode, SCORECARD.EXIT_GO)
            self.assertIn(SCORECARD.VERDICT_GO, proc_go.stdout)

            proc_nogo = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--evidence", str(nogo_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_nogo.returncode, SCORECARD.EXIT_BLOCKED)
            self.assertIn(SCORECARD.VERDICT_BLOCKED, proc_nogo.stdout)


if __name__ == "__main__":
    unittest.main()
