# 【模块职责】提供客户端五类连招宏检测离线基准台与对齐服务端 FairPlay 的匿名 JSON 适配器。
# 【上游入口与下游输出】上游消费匿名时序样本，下游输出供 SequentialMonitor 与 FairPlayRiskRegistry 回放标定的 JSON。
# 【线程模型与不变量】纯函数与确定性随机基准无全局可变态；所有输出数值有限非负、零身份字段且 hard 恒为 false。
# 【安全修改指南】改后须过 unittest test_l191_input_macro_detector_bench.py 及 --json 契约校验，严禁引入 PII 或自动封禁语义。

"""客户端输入宏检测离线基准台与 FairPlay 匿名风险特征 JSON 适配器。"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
import random
import statistics
from typing import Any, Mapping, Sequence

SCHEMA_VERSION = "l191.fairplay.macro_risk.v1"
MIN_VALID_SAMPLES, ZERO_JITTER_RUN_THRESHOLD = 12, 10
MACRO_MIN_IPI_US, MACRO_MAX_IPI_US = 5_000.0, 250_000.0
ZERO_JITTER_TOL_US, LOW_IPI_STD_THRESHOLD_US = 500.0, 1_200.0
HIGH_RATE_INTERVAL_SEC = 0.035

RISK_FLAG_LOW_IPI_VARIANCE, RISK_FLAG_ZERO_JITTER_RUN, RISK_FLAG_LINEAR_MOUSE_TRAJ = 1, 2, 4
POLICY_WATCH, POLICY_CORRECT, POLICY_QUARANTINE, POLICY_SUSPEND = 30.0, 60.0, 85.0, 100.0
POLICY_STANDARD_THRESHOLDS = {"watch": 30.0, "correct": 60.0, "quarantine": 85.0, "suspend": 100.0}

ALLOWED_SIGNAL_KINDS = frozenset({"OK", "SEQUENCE", "RATE", "CLOCK"})
ALLOWED_GRADES = frozenset({"PASS", "OBSERVE", "CORRECT", "QUARANTINE", "AUTO_SUSPEND"})
FORBIDDEN_PII_KEYS = frozenset({
    "account", "account_id", "account_key", "player", "player_id", "character",
    "character_id", "char_id", "owner", "user", "user_id", "uid", "ip", "ip_address",
    "window_title", "hwnd", "device_id", "hwid", "mac", "mac_address", "serial",
    "raw_key", "raw_keys", "scancode", "vk_code", "key_name", "cursor_x", "cursor_y",
    "raw_x", "raw_y", "text",
})
BENCHMARK_CLASSES = (
    "human_normal", "human_burst_pro", "fixed_timer_macro", "randomized_macro", "clock_anomaly_stream",
)


@dataclass(frozen=True)
class MacroFeatureSummary:
    """匿名宏特征汇总，字段单位与 P18WitnessEpoch 及 SequentialMonitor 对齐。"""

    mean_interval_sec: float
    min_interval_sec: float
    max_interval_sec: float
    valid_samples: int
    monotonic_anomaly_count: int
    min_ipi_std_us: float
    min_dwell_std_us: float
    periodic_stability_ratio: float
    max_zero_jitter_run: int
    dir_entropy_bits: float
    step_entropy_bits: float
    risk_flags: int


def _sanitize_nonneg(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(numeric) or numeric < 0.0:
        return default
    return numeric


def _sanitize_count(value: Any) -> int:
    return int(_sanitize_nonneg(value, 0.0))


def _sample_std_dev(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    std = statistics.stdev(values)
    return std if math.isfinite(std) and std > 0.0 else 0.0


def _collect_intervals_us(press_timestamps_ns: Sequence[float | int]) -> tuple[list[float], int]:
    intervals_us: list[float] = []
    anomalies = 0
    last_ts_ns: float | None = None
    for raw_ts in press_timestamps_ns:
        if isinstance(raw_ts, bool) or not isinstance(raw_ts, (int, float)):
            anomalies += 1
            continue
        ts_ns = float(raw_ts)
        if not math.isfinite(ts_ns) or ts_ns <= 0.0:
            anomalies += 1
            continue
        if last_ts_ns is not None and ts_ns <= last_ts_ns:
            anomalies += 1
            continue
        if last_ts_ns is not None:
            intervals_us.append((ts_ns - last_ts_ns) / 1_000.0)
        last_ts_ns = ts_ns
    return intervals_us, anomalies


def _measure_zero_jitter(intervals_us: Sequence[float]) -> tuple[int, float]:
    max_run, current_run, macro_pairs, zero_pairs = 0, 0, 0, 0
    for idx in range(1, len(intervals_us)):
        prev_us, curr_us = intervals_us[idx - 1], intervals_us[idx]
        if not (MACRO_MIN_IPI_US <= prev_us <= MACRO_MAX_IPI_US and MACRO_MIN_IPI_US <= curr_us <= MACRO_MAX_IPI_US):
            current_run = 0
            continue
        macro_pairs += 1
        if abs(curr_us - prev_us) <= ZERO_JITTER_TOL_US:
            current_run += 1
            zero_pairs += 1
            max_run = max(max_run, current_run)
        else:
            current_run = 0
    ratio = (zero_pairs / macro_pairs) if macro_pairs > 0 else 0.0
    return max_run, min(1.0, max(0.0, ratio))


def extract_macro_features(
    press_timestamps_ns: Sequence[float | int],
    dwell_us_samples: Sequence[float] = (),
    dir_entropy_bits: float = 3.2,
    step_entropy_bits: float = 2.1,
) -> MacroFeatureSummary:
    """从匿名按压时间戳（纳秒）与按键驻留时长（微秒）提取无身份统计特征。"""
    intervals_us, anomalies = _collect_intervals_us(press_timestamps_ns)
    clean_dwell = [_sanitize_nonneg(d) for d in dwell_us_samples if _sanitize_nonneg(d) > 0.0]
    intervals_sec = [us / 1_000_000.0 for us in intervals_us]
    mean_sec = (sum(intervals_sec) / len(intervals_sec)) if intervals_sec else 0.0
    min_sec = min(intervals_sec) if intervals_sec else 0.0
    max_sec = max(intervals_sec) if intervals_sec else 0.0
    ipi_std_us = _sample_std_dev(intervals_us)
    dwell_std_us = _sample_std_dev(clean_dwell)
    max_zero_run, stability_ratio = _measure_zero_jitter(intervals_us)
    dir_ent, step_ent = _sanitize_nonneg(dir_entropy_bits), _sanitize_nonneg(step_entropy_bits)

    flags = 0
    if len(intervals_us) >= MIN_VALID_SAMPLES and ipi_std_us < LOW_IPI_STD_THRESHOLD_US:
        flags |= RISK_FLAG_LOW_IPI_VARIANCE
    if max_zero_run >= ZERO_JITTER_RUN_THRESHOLD:
        flags |= RISK_FLAG_ZERO_JITTER_RUN
    if dir_ent < 0.65 and step_ent < 0.55:
        flags |= RISK_FLAG_LINEAR_MOUSE_TRAJ

    return MacroFeatureSummary(
        mean_interval_sec=round(mean_sec, 6),
        min_interval_sec=round(min_sec, 6),
        max_interval_sec=round(max_sec, 6),
        valid_samples=len(intervals_us),
        monotonic_anomaly_count=anomalies,
        min_ipi_std_us=round(ipi_std_us, 3),
        min_dwell_std_us=round(dwell_std_us, 3),
        periodic_stability_ratio=round(stability_ratio, 6),
        max_zero_jitter_run=max_zero_run,
        dir_entropy_bits=round(dir_ent, 4),
        step_entropy_bits=round(step_ent, 4),
        risk_flags=flags,
    )


def recommend_fairplay_grade(score: float) -> str:
    """严格对齐服务端 FairPlayEnforcementEngine.Policy.standard()（30/60/85/100）分级。"""
    safe_score = min(POLICY_SUSPEND, _sanitize_nonneg(score))
    if safe_score >= POLICY_SUSPEND:
        return "AUTO_SUSPEND"
    if safe_score >= POLICY_QUARANTINE:
        return "QUARANTINE"
    if safe_score >= POLICY_CORRECT:
        return "CORRECT"
    if safe_score >= POLICY_WATCH:
        return "OBSERVE"
    return "PASS"


def compute_macro_risk_score(features: MacroFeatureSummary) -> float:
    """将匿名宏特征映射为 0-100 有限非负综合风险分，样本不足或时钟异常时安全降级。"""
    if features.valid_samples < MIN_VALID_SAMPLES:
        return 0.0
    if features.monotonic_anomaly_count >= max(3, features.valid_samples // 2):
        return 0.0

    score = 0.0
    if features.min_ipi_std_us < LOW_IPI_STD_THRESHOLD_US:
        tightness = max(0.0, 1.0 - features.min_ipi_std_us / LOW_IPI_STD_THRESHOLD_US)
        score += 38.0 + 14.0 * tightness
    elif features.min_ipi_std_us < 5_000.0:
        score += 24.0 * (1.0 - (features.min_ipi_std_us - LOW_IPI_STD_THRESHOLD_US) / 3_800.0)

    score += min(28.0, features.periodic_stability_ratio * 28.0)
    score += min(16.0, (features.max_zero_jitter_run / float(ZERO_JITTER_RUN_THRESHOLD)) * 12.0)
    if 0.0 < features.min_dwell_std_us < 2_500.0:
        score += 12.0 * (1.0 - features.min_dwell_std_us / 2_500.0)
    if features.dir_entropy_bits < 0.85 and features.step_entropy_bits < 0.75:
        score += 10.0
    if 0.0 < features.mean_interval_sec < HIGH_RATE_INTERVAL_SEC:
        score += 10.0
    return round(min(100.0, max(0.0, score)), 2)


def _coerce_features(features: MacroFeatureSummary | Mapping[str, Any]) -> MacroFeatureSummary:
    if isinstance(features, MacroFeatureSummary):
        return features
    return MacroFeatureSummary(
        mean_interval_sec=_sanitize_nonneg(features.get("mean_interval_sec", 0.0)),
        min_interval_sec=_sanitize_nonneg(features.get("min_interval_sec", 0.0)),
        max_interval_sec=_sanitize_nonneg(features.get("max_interval_sec", 0.0)),
        valid_samples=_sanitize_count(features.get("valid_samples", 0)),
        monotonic_anomaly_count=_sanitize_count(features.get("monotonic_anomaly_count", 0)),
        min_ipi_std_us=_sanitize_nonneg(features.get("min_ipi_std_us", 0.0)),
        min_dwell_std_us=_sanitize_nonneg(features.get("min_dwell_std_us", 0.0)),
        periodic_stability_ratio=min(1.0, _sanitize_nonneg(features.get("periodic_stability_ratio", 0.0))),
        max_zero_jitter_run=_sanitize_count(features.get("max_zero_jitter_run", 0)),
        dir_entropy_bits=_sanitize_nonneg(features.get("dir_entropy_bits", 0.0)),
        step_entropy_bits=_sanitize_nonneg(features.get("step_entropy_bits", 0.0)),
        risk_flags=_sanitize_count(features.get("risk_flags", 0)),
    )


def _build_witness_metrics(clean: MacroFeatureSummary) -> dict[str, Any]:
    return {
        "min_ipi_std_us": round(_sanitize_nonneg(clean.min_ipi_std_us), 3),
        "min_dwell_std_us": round(_sanitize_nonneg(clean.min_dwell_std_us), 3),
        "periodic_stability_ratio": round(min(1.0, _sanitize_nonneg(clean.periodic_stability_ratio)), 6),
        "max_zero_jitter_run": clean.max_zero_jitter_run,
        "dir_entropy_bits": round(_sanitize_nonneg(clean.dir_entropy_bits), 4),
        "step_entropy_bits": round(_sanitize_nonneg(clean.step_entropy_bits), 4),
        "risk_flags": clean.risk_flags,
    }


def _is_clock_corrupted(features: MacroFeatureSummary, insufficient: bool) -> bool:
    return features.monotonic_anomaly_count > 0 and (
        insufficient or features.monotonic_anomaly_count >= max(3, features.valid_samples // 2)
    )


def _select_signal_kind(
    features: MacroFeatureSummary, score: float, allowed: float, insufficient: bool
) -> str:
    if _is_clock_corrupted(features, insufficient):
        return "CLOCK"
    if insufficient or score < allowed:
        return "OK"
    if 0.0 < features.mean_interval_sec < HIGH_RATE_INTERVAL_SEC:
        return "RATE"
    return "SEQUENCE"


def to_fairplay_risk_payload(
    features: MacroFeatureSummary | Mapping[str, Any],
    risk_score: float | None = None,
    allowed_threshold: float = POLICY_WATCH,
) -> dict[str, Any]:
    """将多维宏特征与风险分映射为对齐服务端 FairPlay 契约的标准匿名 JSON 字典。"""
    clean = _coerce_features(features)
    insufficient = clean.valid_samples < MIN_VALID_SAMPLES
    degraded = insufficient or _is_clock_corrupted(clean, insufficient)
    raw_score = compute_macro_risk_score(clean) if risk_score is None else risk_score
    safe_score = round(0.0 if degraded else min(100.0, _sanitize_nonneg(raw_score)), 2)
    safe_allowed = round(min(100.0, _sanitize_nonneg(allowed_threshold, POLICY_WATCH)), 2)

    min_sec = _sanitize_nonneg(clean.min_interval_sec) if clean.valid_samples > 0 else 0.0
    max_sec = max(min_sec, _sanitize_nonneg(clean.max_interval_sec)) if clean.valid_samples > 0 else 0.0
    mean_sec = min(max_sec, max(min_sec, _sanitize_nonneg(clean.mean_interval_sec))) if clean.valid_samples > 0 else 0.0

    kind = _select_signal_kind(clean, safe_score, safe_allowed, insufficient)
    weight = 0 if kind in {"OK", "CLOCK"} else int(min(100, max(0, round(safe_score))))
    grade = recommend_fairplay_grade(safe_score)
    return {
        "schema_version": SCHEMA_VERSION,
        "privacy_guard": {"anonymous_only": True, "contains_raw_keys_or_device_id": False},
        "risk_score": safe_score,
        "recommended_grade": grade,
        "suggested_signal_kind": kind,
        "telemetry_alignment": {
            "metric": "INTERVAL", "unit": "seconds",
            "mean_interval_sec": round(mean_sec, 6), "min_interval_sec": round(min_sec, 6),
            "max_interval_sec": round(max_sec, 6), "valid_samples": clean.valid_samples,
            "monotonic_anomaly_count": clean.monotonic_anomaly_count, "insufficient_samples": insufficient,
        },
        "signal_projection": {"kind": kind, "weight": weight, "observed": safe_score, "allowed": safe_allowed, "hard": False},
        "registry_projection": {
            "score": safe_score, "recommended_grade": grade,
            "review_only": True, "policy_thresholds": dict(POLICY_STANDARD_THRESHOLDS),
        },
        "witness_metrics": _build_witness_metrics(clean),
    }


def _check_recursive_contract(node: Any, path: str = "$") -> list[str]:
    if isinstance(node, Mapping):
        errors: list[str] = []
        for key, value in node.items():
            if str(key).lower() in FORBIDDEN_PII_KEYS:
                errors.append(f"forbidden PII/device key at {path}.{key}")
            errors.extend(_check_recursive_contract(value, f"{path}.{key}"))
        return errors
    if isinstance(node, list):
        errors = []
        for idx, item in enumerate(node):
            errors.extend(_check_recursive_contract(item, f"{path}[{idx}]"))
        return errors
    if isinstance(node, (int, float)) and not isinstance(node, bool):
        if not math.isfinite(float(node)) or float(node) < 0.0:
            return [f"non-finite or negative numeric value at {path}: {node!r}"]
    return []


def validate_fairplay_risk_payload(payload: Mapping[str, Any]) -> list[str]:
    """校验 fairplay_risk_payload 是否满足 Signal/FairPlayEnforcementEngine/隐私契约。"""
    errors: list[str] = []
    try:
        json.dumps(payload, allow_nan=False)
    except (TypeError, ValueError) as exc:
        errors.append(f"json serialization failed: {exc}")
    errors.extend(_check_recursive_contract(payload))

    guard = payload.get("privacy_guard", {})
    if guard.get("anonymous_only") is not True or guard.get("contains_raw_keys_or_device_id") is not False:
        errors.append("privacy_guard invariants violated")

    sig = payload.get("signal_projection", {})
    if sig.get("kind") not in ALLOWED_SIGNAL_KINDS:
        errors.append(f"invalid signal_projection.kind: {sig.get('kind')!r}")
    weight = sig.get("weight")
    if isinstance(weight, bool) or not isinstance(weight, int) or not (0 <= weight <= 100):
        errors.append(f"invalid signal_projection.weight: {weight!r}")
    if sig.get("hard") is not False:
        errors.append("signal_projection.hard must be False")

    reg = payload.get("registry_projection", {})
    score = reg.get("score")
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not (0.0 <= float(score) <= 100.0):
        errors.append(f"invalid registry_projection.score: {score!r}")
    elif reg.get("recommended_grade") != recommend_fairplay_grade(float(score)):
        errors.append("registry_projection.recommended_grade mismatches Policy.standard()")
    if reg.get("review_only") is not True:
        errors.append("registry_projection.review_only must be True")

    tel = payload.get("telemetry_alignment", {})
    min_s = _sanitize_nonneg(tel.get("min_interval_sec", 0.0))
    mean_s = _sanitize_nonneg(tel.get("mean_interval_sec", 0.0))
    max_s = _sanitize_nonneg(tel.get("max_interval_sec", 0.0))
    if not (min_s <= mean_s <= max_s):
        errors.append("telemetry_alignment interval ordering violated")
    return errors


def _generate_class_sample(class_name: str, rng: random.Random) -> MacroFeatureSummary:
    timestamps_ns: list[int] = []
    dwell_us: list[float] = []
    t_ns, events = 1_000_000_000, 36
    if class_name in {"human_normal", "human_burst_pro"}:
        ipi_mu, ipi_sd = (185_000.0, 28_000.0) if class_name == "human_normal" else (95_000.0, 13_500.0)
        dwell_mu, dwell_sd = (82_000.0, 14_000.0) if class_name == "human_normal" else (48_000.0, 8_500.0)
        for _ in range(events):
            t_ns += int(max(40_000.0, rng.gauss(ipi_mu, ipi_sd)) * 1_000)
            timestamps_ns.append(t_ns)
            dwell_us.append(max(18_000.0, rng.gauss(dwell_mu, dwell_sd)))
        return extract_macro_features(timestamps_ns, dwell_us, rng.uniform(2.2, 3.8), rng.uniform(1.5, 2.7))

    if class_name == "fixed_timer_macro":
        base_us = rng.choice((60_000.0, 80_000.0, 100_000.0))
        for _ in range(events):
            t_ns += int(max(5_000.0, base_us + rng.gauss(0.0, 180.0)) * 1_000)
            timestamps_ns.append(t_ns)
            dwell_us.append(max(5_000.0, 30_000.0 + rng.gauss(0.0, 160.0)))
        return extract_macro_features(timestamps_ns, dwell_us, rng.uniform(0.1, 0.5), rng.uniform(0.1, 0.4))

    if class_name == "randomized_macro":
        base_us = rng.uniform(70_000.0, 110_000.0)
        for _ in range(events):
            t_ns += int(max(10_000.0, base_us + rng.uniform(-2_800.0, 2_800.0)) * 1_000)
            timestamps_ns.append(t_ns)
            dwell_us.append(max(8_000.0, 35_000.0 + rng.uniform(-1_800.0, 1_800.0)))
        return extract_macro_features(timestamps_ns, dwell_us, rng.uniform(0.4, 0.8), rng.uniform(0.3, 0.7))

    timestamps_ns.extend([t_ns, t_ns + 90_000_000, -50_000_000, t_ns + 50_000_000, t_ns + 40_000_000])
    for step in range(4):
        timestamps_ns.extend([t_ns + (step + 2) * 80_000_000, t_ns + (step + 1) * 80_000_000])
    return extract_macro_features(timestamps_ns, [40_000.0, 42_000.0], 2.0, 1.5)


def field_descriptions() -> dict[str, str]:
    """返回标准 fairplay_risk_payload 字段语义、单位与服务端对齐说明。"""
    return {
        "schema_version": "匿名风险特征契约版本号（固定为 l191.fairplay.macro_risk.v1）。",
        "privacy_guard": "显式隐私声明：anonymous_only=true，contains_raw_keys_or_device_id=false。",
        "telemetry_alignment": "对齐 SequentialMonitor/ObservationStream 的秒级（seconds）INTERVAL 摘要与时钟异常计数。",
        "signal_projection": "对齐 Signal.java 的有限非负投影：kind 属 OK/SEQUENCE/RATE/CLOCK，weight 0-100 整数，hard 恒为 false。",
        "registry_projection": "对齐 FairPlayEnforcementEngine.Policy.standard()（30/60/85/100）与 FairPlayRiskRegistry 的 review_only 建议。",
        "witness_metrics": "对齐 P18WitnessEpoch 的匿名微秒级（us）IPI/Dwell 标准差、周期稳定度与轨迹熵。",
    }


def run_benchmark(seed: int = 20260191, samples_per_class: int = 200) -> dict[str, Any]:
    """运行五类连招离线基准台并产出各分类统计与标准 fairplay_risk_payload 样例。"""
    rng = random.Random(seed)
    class_reports: dict[str, Any] = {}
    payload_by_class: dict[str, dict[str, Any]] = {}
    for class_name in BENCHMARK_CLASSES:
        scores: list[float] = []
        grades: dict[str, int] = {}
        signals: dict[str, int] = {}
        sample_payload: dict[str, Any] | None = None
        for _ in range(samples_per_class):
            payload = to_fairplay_risk_payload(_generate_class_sample(class_name, rng))
            sample_payload = sample_payload or payload
            scores.append(payload["risk_score"])
            grades[payload["recommended_grade"]] = grades.get(payload["recommended_grade"], 0) + 1
            signals[payload["suggested_signal_kind"]] = signals.get(payload["suggested_signal_kind"], 0) + 1
        class_reports[class_name] = {
            "samples": samples_per_class,
            "mean_risk_score": round(sum(scores) / len(scores), 2) if scores else 0.0,
            "min_risk_score": round(min(scores), 2) if scores else 0.0,
            "max_risk_score": round(max(scores), 2) if scores else 0.0,
            "grade_distribution": grades, "signal_kind_distribution": signals,
        }
        payload_by_class[class_name] = sample_payload or to_fairplay_risk_payload({})
    return {
        "schema_version": SCHEMA_VERSION, "seed": seed, "samples_per_class": samples_per_class,
        "classes": class_reports, "fairplay_risk_payload": payload_by_class["fixed_timer_macro"],
        "fairplay_risk_payload_by_class": payload_by_class, "field_descriptions": field_descriptions(),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L191 客户端宏检测基准台与 FairPlay 风险 JSON 适配器")
    parser.add_argument("--seed", type=int, default=20260191, help="确定性随机种子")
    parser.add_argument("--samples-per-class", type=int, default=200, help="每个连招分类生成的样本数")
    parser.add_argument("--json", action="store_true", help="输出严格 JSON（allow_nan=False）")
    args = parser.parse_args(argv)
    if args.samples_per_class <= 0:
        raise ValueError("samples-per-class must be positive")
    report = run_benchmark(seed=args.seed, samples_per_class=args.samples_per_class)
    if args.json:
        print(json.dumps(report, allow_nan=False, ensure_ascii=False, indent=2))
        return 0
    print(f"[L191] seed={args.seed} samples_per_class={args.samples_per_class}")
    for name, stats in report["classes"].items():
        print(f"  - {name:22s} mean={stats['mean_risk_score']:6.2f} grades={stats['grade_distribution']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
