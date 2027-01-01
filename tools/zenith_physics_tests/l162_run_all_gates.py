# 【模块职责】L162 物理与回放离线门禁一键总入口：按固定顺序在隔离目录调度三套子门禁并汇总证据。
# 【上游入口与下游输出】接收 --output <外置空目录>、--continue-on-error、--strict-subnormal；写入 l162_all_gates_receipt.json。
# 【线程模型与不变量】仅使用 Python 3 标准库，单进程串行调度；任何子门禁失败时最终退出码必为非零，绝不静默吞错。
# 【安全修改指南（供人类与轻量 AI 阅读）】python3 tools/zenith_physics_tests/l162_run_all_gates.py --output <外置空目录> [--continue-on-error] [--strict-subnormal]。
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parents[1]

GATE_SPECS = (
    ("replay", "l162_replay_asan_gate.py", "l162_replay_asan_receipt.json"),
    ("fabric", "l162_fabric_gate.py", "l162_fabric_receipt.json"),
    ("trilang", "l162_trilang_fuzz_gate.py", "l162_trilang_receipt.json"),
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def prepare_output(raw_path: Path) -> Path:
    output = raw_path.resolve()
    if output.is_relative_to(ROOT) or any(ch.isspace() for ch in str(output)):
        raise ValueError(f"--output must be an external directory without whitespace: {output}")
    if output.exists():
        if not output.is_dir() or any(output.iterdir()):
            raise ValueError(f"--output directory must be empty or not yet exist: {output}")
    else:
        output.mkdir(parents=True)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    return output


def summarize_sub_receipt(name: str, data: dict) -> dict:
    if name == "replay":
        boundary = data.get("boundary_asan", {})
        portable = data.get("portable_bits_asan", {})
        controls = data.get("replay_controls_rejection", {})
        return {
            "boundary_passed": boundary.get("passed"),
            "boundary_failed": boundary.get("failed"),
            "sanitizer_clean": boundary.get("sanitizer_clean"),
            "portable_bits_vectors": portable.get("vectors"),
            "controls_bit_flips": controls.get("bit_flips"),
            "readonly_warnings": len(data.get("readonly_header_audit_warnings", [])),
        }
    if name == "fabric":
        return {
            "gates": data.get("gates"),
            "support_seeds": data.get("fabric_support", {}).get("seeds"),
            "oracle_seeds": data.get("fabric_oracle", {}).get("seeds"),
            "readonly_solver_nan_baseline_keys": sorted(data.get("readonly_solver_nan_baseline", {}).keys()),
        }
    trilang = data.get("trilang", {})
    baseline = data.get("readonly_contact_boundary_baseline") or {}
    return {
        "samples": trilang.get("samples"),
        "bit_exact_match": trilang.get("bit_exact_match"),
        "library_sha256": data.get("library_sha256"),
        "snapshot_sha256": data.get("snapshot_sha256"),
        "readonly_contact_boundary_baseline": {
            "strict_mode": baseline.get("strict_mode"),
            "status": baseline.get("status"),
            "total_probes": baseline.get("total_probes"),
            "failed_probes": baseline.get("failed_probes"),
            "failed_probe_names": baseline.get("failed_probe_names"),
        },
    }


def load_sub_receipt(name: str, receipt_path: Path) -> tuple[dict | None, str | None, bool]:
    if not receipt_path.is_file():
        return None, None, False
    digest = sha256_file(receipt_path)
    data = json.loads(receipt_path.read_text(encoding="utf-8"))
    summary = summarize_sub_receipt(name, data)
    receipt_ok = data.get("exit") == 0 and data.get("passed", True) is True
    return summary, digest, receipt_ok


def build_gate_command(name: str, script_path: Path, sub_dir: Path, strict_subnormal: bool) -> list[str]:
    cmd = [sys.executable, "-B", str(script_path), "--output", str(sub_dir)]
    if name == "trilang" and strict_subnormal:
        cmd.append("--strict-subnormal")
    return cmd


def run_sub_gate(
    output: Path, name: str, script_name: str, receipt_name: str, strict_subnormal: bool
) -> dict:
    script_path = TESTS / script_name
    sub_dir = output / name
    cmd = build_gate_command(name, script_path, sub_dir, strict_subnormal)
    started = time.monotonic()
    proc = subprocess.run(
        cmd,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    elapsed = round(time.monotonic() - started, 3)
    (output / f"{name}.stdout").write_text(proc.stdout, encoding="utf-8")
    (output / f"{name}.stderr").write_text(proc.stderr, encoding="utf-8")

    receipt_path = sub_dir / receipt_name
    summary, receipt_sha256, receipt_ok = load_sub_receipt(name, receipt_path)
    passed = proc.returncode == 0 and receipt_ok
    stderr_text = proc.stderr.strip()
    stderr_excerpt = stderr_text[-2000:] if stderr_text else None
    return {
        "name": name,
        "script": f"tools/zenith_physics_tests/{script_name}",
        "command": cmd,
        "status": "PASS" if passed else "FAIL",
        "exit_code": proc.returncode,
        "duration_sec": elapsed,
        "output_dir": str(sub_dir),
        "receipt_path": str(receipt_path) if receipt_path.is_file() else None,
        "receipt_sha256": receipt_sha256,
        "summary": summary,
        "stderr_excerpt": stderr_excerpt,
    }


def make_skipped_entry(output: Path, name: str, script_name: str) -> dict:
    return {
        "name": name,
        "script": f"tools/zenith_physics_tests/{script_name}",
        "command": None,
        "status": "SKIPPED",
        "exit_code": None,
        "duration_sec": 0.0,
        "output_dir": str(output / name),
        "receipt_path": None,
        "receipt_sha256": None,
        "summary": None,
        "stderr_excerpt": "skipped_after_prior_gate_failure",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="L162 unified offline physics & replay gate runner (stdlib only)")
    parser.add_argument("--output", required=True, type=Path, help="Fresh external empty output directory")
    parser.add_argument(
        "--continue-on-error",
        action="store_true",
        help="Diagnostic mode: continue running remaining gates on failure (final exit remains non-zero)",
    )
    parser.add_argument(
        "--strict-subnormal",
        action="store_true",
        help="Forward --strict-subnormal to l162_trilang_fuzz_gate.py",
    )
    args = parser.parse_args()
    output = prepare_output(args.output)

    results = {}
    aborted = False
    for name, script_name, receipt_name in GATE_SPECS:
        if aborted:
            results[name] = make_skipped_entry(output, name, script_name)
            continue
        entry = run_sub_gate(output, name, script_name, receipt_name, args.strict_subnormal)
        results[name] = entry
        if entry["status"] != "PASS" and not args.continue_on_error:
            aborted = True

    passed_count = sum(1 for item in results.values() if item["status"] == "PASS")
    failed_count = sum(1 for item in results.values() if item["status"] == "FAIL")
    skipped_count = sum(1 for item in results.values() if item["status"] == "SKIPPED")
    all_passed = passed_count == len(GATE_SPECS) and failed_count == 0 and skipped_count == 0

    receipt = {
        "gate": "l162_all_gates",
        "passed": all_passed,
        "exit": 0 if all_passed else 1,
        "output_dir": str(output),
        "options": {
            "continue_on_error": args.continue_on_error,
            "strict_subnormal": args.strict_subnormal,
        },
        "gates_order": [spec[0] for spec in GATE_SPECS],
        "passed_gates": passed_count,
        "failed_gates": failed_count,
        "skipped_gates": skipped_count,
        "gates": results,
    }
    receipt_path = output / "l162_all_gates_receipt.json"
    receipt_path.write_text(
        json.dumps(receipt, allow_nan=False, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(receipt, allow_nan=False, ensure_ascii=False, indent=2))
    return receipt["exit"]


if __name__ == "__main__":
    raise SystemExit(main())
