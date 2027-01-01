# 【模块职责】零外部依赖离线门禁：串联布料支撑、NaN/溢出回归、连续碰撞神谕、惯性逐位见证与只读除零基线探针。
# 【上游入口与下游输出】接收 --output <外置空目录>；冷编并运行全部探针后写入 l162_fabric_receipt.json。
# 【线程模型与不变量】单进程串行冷编与执行，仅用 Python 3 标准库，脱离 numpy 与外部 --selection 资产。
# 【安全修改指南（供人类与轻量 AI 阅读）】编译参数须与 verify.py 保持一致；严禁修改 zenith/physics 只读头文件。
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parents[1]
ENGINE = ROOT / "engine_physics_next"
PHYSICS = ROOT / "zenith" / "physics"
FLAGS = ["-std=c++20", "-O3", "-Wall", "-Wextra", "-Werror"]
STRICT = ["-ffp-contract=off", "-fno-fast-math", "-fno-associative-math"]


def write_json(path: Path, data: dict) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as target:
        json.dump(data, target, allow_nan=False, ensure_ascii=False, indent=2)
        target.write("\n")


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def invoke(output: Path, command: list, label: str) -> str:
    args = [str(item) for item in command]
    stdout_path = output / f"{label}.stdout"
    stderr_path = output / f"{label}.stderr"
    with stdout_path.open("xb") as out, stderr_path.open("xb") as err:
        result = subprocess.run(args, cwd=output, stdout=out, stderr=err, check=False)
    write_json(output / f"{label}.command.json", {"command": args, "exit": result.returncode})
    if result.returncode != 0:
        detail = stderr_path.read_text(encoding="utf-8", errors="replace")
        raise RuntimeError(f"{label}: exit {result.returncode}: {detail[-2000:]}")
    return stdout_path.read_text(encoding="utf-8")


def run_fabric_support(output: Path) -> dict:
    binary = output / "fabric_support_check"
    compile_cmd = [
        "g++", *FLAGS, *STRICT, "-I", ENGINE, "-I", PHYSICS,
        TESTS / "fabric_oracle.cpp", TESTS / "fabric_support_check.cpp", "-o", binary,
    ]
    invoke(output, compile_cmd, "build-fabric-support")
    full_report = json.loads(invoke(output, [binary], "run-fabric-support"))
    single_report = json.loads(invoke(output, [binary, "--seed", "1"], "run-fabric-support-seed-1"))
    full_report["single_seed_check"] = single_report
    full_report["binary_sha256"] = sha256_file(binary)
    return full_report


def run_nan_regression(output: Path) -> dict:
    binary = output / "l162_fabric_nan_regression"
    compile_cmd = [
        "g++", *FLAGS, *STRICT, "-I", ENGINE, "-I", PHYSICS,
        TESTS / "fabric_oracle.cpp", TESTS / "l162_fabric_nan_regression.cpp", "-o", binary,
    ]
    invoke(output, compile_cmd, "build-nan-regression")
    raw = invoke(output, [binary], "run-nan-regression")
    return {
        "exit": 0,
        "passed": True,
        "raw": raw.strip(),
        "binary_sha256": sha256_file(binary),
    }


def run_oracle_probe(output: Path) -> dict:
    binary = output / "l162_fabric_oracle_probe"
    compile_cmd = [
        "g++", *FLAGS, *STRICT, "-I", ENGINE, "-I", PHYSICS,
        TESTS / "fabric_oracle.cpp", TESTS / "l162_fabric_oracle_probe.cpp", "-o", binary,
    ]
    invoke(output, compile_cmd, "build-oracle-probe")
    report = json.loads(invoke(output, [binary], "run-oracle-probe"))
    report["binary_sha256"] = sha256_file(binary)
    return report


def parse_witness_tokens(raw: str) -> dict:
    tokens = {}
    for part in raw.strip().split():
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        if value in ("true", "false"):
            tokens[key] = value == "true"
        elif value.isdigit():
            tokens[key] = int(value)
        else:
            tokens[key] = value
    return tokens


def run_inertia_witness(output: Path) -> dict:
    binary = output / "fabric_inertia_witness"
    compile_cmd = [
        "g++", *FLAGS, *STRICT, "-I", ENGINE, "-I", PHYSICS,
        TESTS / "fabric_inertia_witness.cpp", "-o", binary,
    ]
    invoke(output, compile_cmd, "build-inertia-witness")
    raw = invoke(output, [binary], "run-inertia-witness")
    parsed = parse_witness_tokens(raw)
    parsed["raw"] = raw.strip()
    parsed["binary_sha256"] = sha256_file(binary)
    return parsed


def evaluate_gates(support: dict, oracle: dict, witness: dict, nan_regression: dict) -> dict:
    single = support.get("single_seed_check", {})
    support_ok = (
        support.get("seeds") == 10000
        and support.get("negative") == 10000
        and support.get("boxes") == 140000
        and support.get("links") == 595
        and support.get("collapses") == 20000
        and support.get("feasible", 0) > 0
        and support.get("angle_error", 1.0) <= 2e-16
        and support.get("sample_surplus", 1.0) <= 1e-12
        and single.get("seeds") == 1
    )
    oracle_ok = (
        oracle.get("seeds", 0) >= 5000
        and oracle.get("one_ulp_negative_control_detected") is True
        and oracle.get("nan_inputs_rejected") is True
        and oracle.get("t_one_third_grazing_detected") is True
    )
    witness_ok = (
        witness.get("clamp_cases") == 8
        and witness.get("signed_zero") is True
        and witness.get("same_bits") is True
    )
    nan_regression_ok = (
        nan_regression.get("exit") == 0
        and nan_regression.get("passed") is True
        and bool(nan_regression.get("binary_sha256"))
    )
    baseline = oracle.get("readonly_solver_nan_baseline", {})
    baseline_recorded = (
        "sweep_project_zero_delta" in baseline
        and "constraint_pass_shear_zero_length" in baseline
    )
    return {
        "fabric_support": support_ok,
        "fabric_oracle": oracle_ok,
        "fabric_inertia_witness": witness_ok,
        "fabric_nan_regression": nan_regression_ok,
        "readonly_solver_nan_baseline_recorded": baseline_recorded,
    }


def prepare_output(raw_path: Path) -> Path:
    output = raw_path.resolve()
    if output.is_relative_to(ROOT) or any(ch.isspace() for ch in str(output)):
        raise ValueError("fresh external output directory without spaces is required")
    if output.exists():
        if not output.is_dir() or any(output.iterdir()):
            raise ValueError("output directory must be empty or not yet exist")
    else:
        output.mkdir(parents=True)
    work = output / "tmp"
    work.mkdir()
    os.environ.update(TMPDIR=str(work), PYTHONDONTWRITEBYTECODE="1")
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description="L162 offline fabric regression gate (stdlib only)")
    parser.add_argument("--output", type=Path, required=True, help="External empty output directory")
    args = parser.parse_args()
    output = prepare_output(args.output)

    support = run_fabric_support(output)
    nan_regression = run_nan_regression(output)
    oracle_full = run_oracle_probe(output)
    baseline = oracle_full.pop("readonly_solver_nan_baseline")
    witness = run_inertia_witness(output)
    oracle_full["readonly_solver_nan_baseline"] = baseline
    gates = evaluate_gates(support, oracle_full, witness, nan_regression)
    exit_code = int(not all(gates.values()))

    receipt = {
        "compiler_flags": [*FLAGS, *STRICT],
        "offline_mode": True,
        "numpy_required": False,
        "selection_required": False,
        "fabric_support": support,
        "fabric_nan_regression": nan_regression,
        "fabric_oracle": oracle_full,
        "fabric_inertia_witness": witness,
        "readonly_solver_nan_baseline": baseline,
        "gates": gates,
        "exit": exit_code,
    }
    receipt_path = output / "l162_fabric_receipt.json"
    write_json(receipt_path, receipt)
    print(json.dumps({"gates": gates, "receipt": str(receipt_path), "sha256": sha256_file(receipt_path)}, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
