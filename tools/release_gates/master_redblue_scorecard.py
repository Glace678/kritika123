# 【模块职责】固化四大作战维度加权评分模型与不可绕过一票否决发版裁决状态机。
# 【上游入口与下游输出】读取发版证据包与可选历史基线 JSON；输出裁决结果与 CI 退出码。
# 【线程模型与不变量】纯函数无全局可变状态；维度权重总和恒为 100%，禁用任何绕过开关。
# 【安全修改指南】所有维度权重、必填门禁与硬红线须经 Git 审查固化，严禁外部配置软化。
"""Master red-blue scorecard and unbypassable release-gate veto engine."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

EXIT_GO = 0
EXIT_CLI_ERROR = 1
EXIT_BLOCKED = 2

VERDICT_GO = "GO (RELEASE_READY)"
VERDICT_BLOCKED = "NO-GO (BLOCKED)"


class CliInputError(ValueError):
    """Raised when CLI arguments or input evidence files are invalid."""


@dataclass(frozen=True)
class DimensionSpec:
    """Immutable specification of one weighted combat dimension."""

    key: str
    title: str
    weight: float
    required_gates: tuple[str, ...]


@dataclass(frozen=True)
class MetricRule:
    """Data-driven hard redline metric rule bound to a dimension."""

    dimension: str
    metric: str
    op: str
    threshold: float
    code: str
    label: str


@dataclass(frozen=True)
class VetoReason:
    """Structured blocking root cause emitted by the veto state machine."""

    code: str
    dimension: str
    gate_id: str
    metric: str
    detail: str


DIMENSIONS: tuple[DimensionSpec, ...] = (
    DimensionSpec(
        "redblue_coverage", "红蓝攻防覆盖率", 25.0,
        (
            "L188_FUZZ_PROTOCOL",
            "L189_CONCURRENT_DOUBLE_SPEND",
            "L190_POWEROFF_CHAOS",
            "L191_CONTAINER_BLAST",
        ),
    ),
    DimensionSpec(
        "anti_cheat_closure", "反外挂堵洞率", 25.0,
        (
            "L192_ANTI_INJECT_WHITELIST",
            "L193_TABLE_TAMPER_SHA256",
            "L194_PROTOCOL_OFFSET_GUARD",
            "L195_COMBO_MACRO_STATS",
        ),
    ),
    DimensionSpec(
        "vanilla_protocol_parity", "原版彩蛋与协议完备度", 25.0,
        (
            "L196_OPCODE_S2C_PARITY",
            "L197_VANILLA_FORMULA_PARITY",
            "L198_LOCALIZATION_ACTION_PARITY",
        ),
    ),
    DimensionSpec(
        "perf_stability_redline", "性能与稳定性红线", 25.0,
        (
            "L199_FRAME_TIME_BUDGET",
            "L199_DRAWCALL_VRAM_BUDGET",
            "L199_CROSS_PLATFORM_PHYSICS",
        ),
    ),
)

METRIC_RULES: tuple[MetricRule, ...] = (
    MetricRule("anti_cheat_closure", "closure_rate", "ge", 100.0,
               "ANTI_CHEAT_CLOSURE_BELOW_100", "反外挂堵洞率低于 100%"),
    MetricRule("anti_cheat_closure", "open_holes", "le", 0.0,
               "ANTI_CHEAT_OPEN_HOLES", "反外挂存在未闭环洞口"),
    MetricRule("anti_cheat_closure", "unclosed_items", "le", 0.0,
               "ANTI_CHEAT_UNCLOSED_ITEMS", "反外挂存在未闭环项"),
    MetricRule("vanilla_protocol_parity", "formula_drift_count", "eq", 0.0,
               "VANILLA_FORMULA_DRIFT", "原版公式漂移计数非零"),
    MetricRule("vanilla_protocol_parity", "protocol_drift_count", "eq", 0.0,
               "VANILLA_PROTOCOL_DRIFT", "原版协议漂移计数非零"),
    MetricRule("vanilla_protocol_parity", "gold_delta", "eq", 0.0,
               "VANILLA_GOLD_FORMULA_DELTA", "原版金币公式存在偏差"),
    MetricRule("vanilla_protocol_parity", "damage_delta", "eq", 0.0,
               "VANILLA_DAMAGE_FORMULA_DELTA", "原版伤害公式存在偏差"),
    MetricRule("perf_stability_redline", "p99_frame_ms", "le", 16.67,
               "PERF_P99_FRAME_EXCEEDED", "p99 帧时间突破 16.67ms 红线"),
    MetricRule("perf_stability_redline", "one_percent_low_ms", "le", 20.0,
               "PERF_1PCT_LOW_EXCEEDED", "1%-low 帧时间突破 20.0ms 红线"),
    MetricRule("perf_stability_redline", "draw_calls", "le", 1500.0,
               "PERF_DRAWCALL_EXCEEDED", "DrawCall 突破 1500 红线"),
    MetricRule("perf_stability_redline", "vram_mb", "le", 2048.0,
               "PERF_VRAM_EXCEEDED", "显存占用突破 2048MB 红线"),
    MetricRule("perf_stability_redline", "physics_determinism_drift", "eq", 0.0,
               "PERF_PHYSICS_DRIFT", "跨端物理确定性存在漂移"),
)

METRIC_OPS = {
    "ge": lambda actual, limit: actual >= limit,
    "le": lambda actual, limit: actual <= limit,
    "eq": lambda actual, limit: actual == limit,
}


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_artifact_entry(
    entry: dict[str, Any],
    base_dir: Path,
    dimension: str,
    gate_id: str,
    vetoes: list[VetoReason],
) -> None:
    rel_path = str(entry.get("path", "")).strip()
    expected = str(entry.get("sha256", "")).strip().lower()
    if not rel_path or not expected:
        vetoes.append(VetoReason(
            "ANTI_TAMPER_INVALID_ENTRY", dimension, gate_id, "artifact",
            "证据条目缺少 path 或 sha256 字段",
        ))
        return
    target = Path(rel_path) if Path(rel_path).is_absolute() else (base_dir / rel_path)
    if not target.is_file():
        vetoes.append(VetoReason(
            "ANTI_TAMPER_MISSING_FILE", dimension, gate_id, "artifact",
            f"证据产物不存在: {rel_path}",
        ))
        return
    if target.stat().st_size == 0:
        vetoes.append(VetoReason(
            "ANTI_TAMPER_EMPTY_ARTIFACT", dimension, gate_id, "artifact",
            f"证据产物为空文件: {rel_path}",
        ))
        return
    actual = _sha256_file(target)
    if actual != expected:
        vetoes.append(VetoReason(
            "ANTI_TAMPER_SHA256_MISMATCH", dimension, gate_id, "sha256",
            f"证据 SHA-256 校验失败 ({rel_path}): expected={expected[:12]} actual={actual[:12]}",
        ))


def _verify_bundle_artifacts(
    evidence: dict[str, Any],
    base_dir: Path,
    vetoes: list[VetoReason],
) -> None:
    for entry in evidence.get("artifacts", ()):
        if isinstance(entry, dict):
            _verify_artifact_entry(entry, base_dir, "bundle", "BUNDLE_MANIFEST", vetoes)
    for gate in evidence.get("gates", ()):
        if not isinstance(gate, dict):
            continue
        gate_id = str(gate.get("gate_id", "UNKNOWN_GATE"))
        dimension = str(gate.get("dimension", "unknown"))
        for entry in gate.get("artifacts", ()):
            if isinstance(entry, dict):
                _verify_artifact_entry(entry, base_dir, dimension, gate_id, vetoes)


def _check_metric_rules(
    dimension: str,
    gate_id: str,
    metrics: dict[str, Any],
    vetoes: list[VetoReason],
) -> None:
    for rule in METRIC_RULES:
        if rule.dimension != dimension or rule.metric not in metrics:
            continue
        actual = metrics[rule.metric]
        if not _is_finite_number(actual) or not METRIC_OPS[rule.op](float(actual), rule.threshold):
            vetoes.append(VetoReason(
                rule.code, dimension, gate_id, rule.metric,
                f"{rule.label}: actual={actual}, threshold={rule.op} {rule.threshold}",
            ))
    if dimension == "anti_cheat_closure" and "closed_holes" in metrics and "total_holes" in metrics:
        closed = metrics["closed_holes"]
        total = metrics["total_holes"]
        valid = _is_finite_number(closed) and _is_finite_number(total) and total > 0
        if not valid or float(closed) < float(total):
            vetoes.append(VetoReason(
                "ANTI_CHEAT_HOLE_GAP", dimension, gate_id, "closed_holes",
                f"反外挂堵洞未全闭环: closed={closed}, total={total}",
            ))


def _gate_score(gate: dict[str, Any]) -> float:
    raw = gate.get("score")
    if _is_finite_number(raw):
        return max(0.0, min(100.0, float(raw)))
    return 100.0 if gate.get("passed") is True else 0.0


def _evaluate_dimension(
    spec: DimensionSpec,
    gates_by_id: dict[str, dict[str, Any]],
    vetoes: list[VetoReason],
) -> dict[str, Any]:
    scores: list[float] = []
    missing: list[str] = []
    failed: list[str] = []
    for gate_id in spec.required_gates:
        gate = gates_by_id.get(gate_id)
        if gate is None:
            missing.append(gate_id)
            scores.append(0.0)
            vetoes.append(VetoReason(
                "MISSING_REQUIRED_GATE", spec.key, gate_id, "gate_presence",
                f"维度 {spec.key} 缺失必填门禁报告: {gate_id}",
            ))
            continue
        scores.append(_gate_score(gate))
        if gate.get("passed") is not True:
            failed.append(gate_id)
            vetoes.append(VetoReason(
                "BLOCKING_GATE_FAILED", spec.key, gate_id, "passed",
                f"必填阻断门禁未通过: {gate_id}",
            ))
        metrics = gate.get("metrics")
        if isinstance(metrics, dict):
            _check_metric_rules(spec.key, gate_id, metrics, vetoes)
    dim_score = round(sum(scores) / len(spec.required_gates), 2)
    weighted = round(dim_score * (spec.weight / 100.0), 2)
    return {
        "dimension": spec.key,
        "title": spec.title,
        "weight": spec.weight,
        "score": dim_score,
        "weighted_score": weighted,
        "required_gates": list(spec.required_gates),
        "missing_gates": missing,
        "failed_gates": failed,
    }


def _check_extra_blocking_gates(
    gates: list[dict[str, Any]],
    required_ids: set[str],
    vetoes: list[VetoReason],
) -> None:
    for gate in gates:
        gate_id = str(gate.get("gate_id", "UNKNOWN_GATE"))
        if gate_id in required_ids:
            continue
        dimension = str(gate.get("dimension", "extra"))
        if gate.get("blocking") is True and gate.get("passed") is not True:
            vetoes.append(VetoReason(
                "EXTRA_BLOCKING_GATE_FAILED", dimension, gate_id, "passed",
                f"附加阻断门禁未通过: {gate_id}",
            ))
        metrics = gate.get("metrics")
        if isinstance(metrics, dict):
            _check_metric_rules(dimension, gate_id, metrics, vetoes)


def _check_baseline_regression(
    dim_reports: dict[str, dict[str, Any]],
    total_score: float,
    baseline: dict[str, Any] | None,
    vetoes: list[VetoReason],
) -> None:
    if baseline is None:
        return
    base_total = baseline.get("total_score")
    if _is_finite_number(base_total) and total_score < float(base_total):
        vetoes.append(VetoReason(
            "BASELINE_SCORE_REGRESSION", "baseline", "HISTORY_BASELINE", "total_score",
            f"总分较历史基线回退: current={total_score} < baseline={base_total}",
        ))
    base_dims = baseline.get("dimensions", {})
    if not isinstance(base_dims, dict):
        return
    for key, report in dim_reports.items():
        base_val = base_dims.get(key)
        if _is_finite_number(base_val) and report["score"] < float(base_val):
            vetoes.append(VetoReason(
                "BASELINE_DIMENSION_REGRESSION", key, "HISTORY_BASELINE", "dimension_score",
                f"维度 {key} 分数较历史基线回退: current={report['score']} < baseline={base_val}",
            ))


def evaluate_scorecard(
    evidence: dict[str, Any],
    base_dir: Path | None = None,
    baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate four weighted dimensions and enforce unbypassable hard redlines."""
    if not isinstance(evidence, dict) or not isinstance(evidence.get("gates"), list):
        raise CliInputError("证据包必须是包含 gates 列表的 JSON 对象")
    total_weight = sum(spec.weight for spec in DIMENSIONS)
    if not math.isclose(total_weight, 100.0, rel_tol=0.0, abs_tol=1e-6):
        raise RuntimeError(f"维度权重总和必须为 100.0, 当前为 {total_weight}")

    gates = [item for item in evidence["gates"] if isinstance(item, dict)]
    gates_by_id = {str(g.get("gate_id", "")): g for g in gates if g.get("gate_id")}
    required_ids = {gid for spec in DIMENSIONS for gid in spec.required_gates}
    vetoes: list[VetoReason] = []

    _verify_bundle_artifacts(evidence, base_dir or Path("."), vetoes)
    dim_reports = {
        spec.key: _evaluate_dimension(spec, gates_by_id, vetoes) for spec in DIMENSIONS
    }
    _check_extra_blocking_gates(gates, required_ids, vetoes)

    total_score = round(sum(item["weighted_score"] for item in dim_reports.values()), 2)
    effective_baseline = baseline if baseline is not None else evidence.get("baseline")
    if isinstance(effective_baseline, dict):
        _check_baseline_regression(dim_reports, total_score, effective_baseline, vetoes)

    blocked = len(vetoes) > 0
    return {
        "verdict": VERDICT_BLOCKED if blocked else VERDICT_GO,
        "exit_code": EXIT_BLOCKED if blocked else EXIT_GO,
        "total_score": total_score,
        "dimensions": dim_reports,
        "veto_count": len(vetoes),
        "veto_reasons": [asdict(item) for item in vetoes],
    }


class StrictArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that maps all CLI/bypass errors to CliInputError (exit 1)."""

    def error(self, message: str) -> None:
        raise CliInputError(message)


def build_parser() -> StrictArgumentParser:
    """Build strict CLI parser without any skip/force/allow-fail bypass flags."""
    parser = StrictArgumentParser(
        prog="master_redblue_scorecard.py",
        description="四大作战维度加权评分与不可绕过一票否决发版裁决总台",
    )
    parser.add_argument("--evidence", required=True, help="发版证据包 JSON 路径")
    parser.add_argument("--baseline", default=None, help="可选历史基线 JSON 路径")
    parser.add_argument("--output", default=None, help="可选裁决报告 JSON 输出路径")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出裁决结果")
    return parser


def _load_json_object(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise CliInputError(f"{label}文件不存在: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CliInputError(f"{label} JSON 解析失败: {exc}") from exc
    if not isinstance(payload, dict):
        raise CliInputError(f"{label}根节点必须是 JSON 对象")
    return payload


def format_summary(result: dict[str, Any]) -> str:
    """Render concise human-readable adjudication summary."""
    lines = [
        f"Verdict: {result['verdict']}",
        f"Total Weighted Score: {result['total_score']:.2f} / 100.00",
    ]
    for key, dim in result["dimensions"].items():
        lines.append(
            f"  - {key} ({dim['title']}, {dim['weight']:.0f}%): "
            f"{dim['score']:.2f} -> weighted {dim['weighted_score']:.2f}"
        )
    if result["veto_reasons"]:
        lines.append(f"Blocking Veto Reasons ({result['veto_count']}):")
        for reason in result["veto_reasons"]:
            lines.append(
                f"  * [{reason['code']}] dim={reason['dimension']} "
                f"gate={reason['gate_id']} metric={reason['metric']}: {reason['detail']}"
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint returning 0 (GO), 2 (NO-GO BLOCKED), or 1 (CLI/input error)."""
    try:
        args = build_parser().parse_args(argv)
        evidence_path = Path(args.evidence).resolve()
        evidence = _load_json_object(evidence_path, "证据包")
        baseline = (
            _load_json_object(Path(args.baseline).resolve(), "历史基线")
            if args.baseline
            else None
        )
        result = evaluate_scorecard(evidence, base_dir=evidence_path.parent, baseline=baseline)
    except CliInputError as exc:
        print(f"CLI_INPUT_ERROR: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    if args.output:
        Path(args.output).write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    output_text = (
        json.dumps(result, ensure_ascii=False, indent=2) if args.json else format_summary(result)
    )
    print(output_text)
    return int(result["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
