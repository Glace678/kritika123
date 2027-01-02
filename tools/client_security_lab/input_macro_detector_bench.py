# 【模块职责】纯标准库多维统计学宏检测引擎、五类对抗基准标定门禁与 FairPlay 匿名风险 JSON 适配器。
# 【上游入口与下游输出】消费 P18Pulse 同构匿名键鼠流，输出统计特征、ROC 标定报告与对齐服务端 FairPlay 的匿名 JSON。
# 【线程模型与不变量】无全局可变态、纯函数计算；仅含匿名动作槽与相对位移，所有输出有限且 hard 恒为 false。
# 【安全修改指南】保持纯标准库零依赖与 450/50/3 红线，不改原版连招取消窗口，改后跑 test_l191_input_macro_detector_bench.py。

from __future__ import annotations

import argparse
import collections
import dataclasses
import json
import math
import random
import statistics
from typing import Any, Mapping, Sequence

MIN_DIST_SAMPLES, MAX_AUTOCORR_LAG, MAX_INTERVAL_MS, WINDOW_SIZE = 8, 16, 5000.0, 512
DECISION_THRESHOLD, HIGH_RATE_INTERVAL_SEC, SCHEMA_VERSION = 0.50, 0.035, "l191.fairplay.macro_risk.v1"
POLICY_THRESHOLDS = {"watch": 30.0, "correct": 60.0, "quarantine": 85.0, "suspend": 100.0}
ALLOWED_SIGNAL_KINDS = frozenset({"OK", "SEQUENCE", "RATE", "CLOCK"})
HUMAN_CLASSES, MACRO_CLASSES = ("normal_human", "pro_human_cancel"), ("fixed_ahk_macro", "uniform_jitter_hw_macro_10pct", "recorded_replay_macro")
ALL_CLASSES = HUMAN_CLASSES + MACRO_CLASSES
WITNESS_SPECS = (
    ("min_ipi_std_us", 3), ("min_dwell_std_us", 3), ("iki_shannon_entropy", 4), ("iki_cv", 4),
    ("iki_autocorr_peak", 4), ("ngram4_repetition_ratio", 4), ("sub_2ms_burst_ratio", 4),
    ("mouse_dir_entropy", 4), ("mouse_step_entropy", 4),
)
FORBIDDEN_PII_KEYS = frozenset(
    "account account_id account_key player player_id character character_id char_id owner user user_id uid "
    "ip ip_address window_title hwnd device_id hwid mac mac_address serial raw_key raw_keys scancode vk_code "
    "key_name key x y cursor_x cursor_y raw_x raw_y text".split()
)

ActionEvent = dataclasses.make_dataclass("ActionEvent", "at_ns action_slot is_press".split(), frozen=True)
MouseDeltaEvent = dataclasses.make_dataclass("MouseDeltaEvent", "at_ns dx dy".split(), frozen=True)
TimingStats = dataclasses.make_dataclass(
    "TimingStats", "count std_us shannon_entropy cv autocorr_peak skewness excess_kurtosis ks_uniform ks_lognormal chi2_uniform chi2_lognormal".split(), frozen=True
)
MacroFeatureVector = dataclasses.make_dataclass(
    "MacroFeatureVector",
    "action_count mouse_count monotonic_anomaly_count mean_interval_sec min_interval_sec max_interval_sec sub_2ms_burst_ratio ngram4_repetition_ratio mouse_dir_entropy mouse_step_entropy iki hold".split(),
    frozen=True,
)
DetectionResult = dataclasses.make_dataclass("DetectionResult", "score is_macro reasons features".split(), frozen=True)

def _finite(value: float) -> float:
    return float(value) if math.isfinite(value) else 0.0

def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value))) if math.isfinite(value) else 0.0

def _nonneg(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) and num >= 0.0 else default

def _extract_action_streams(actions: Sequence[ActionEvent]) -> tuple[list[float], list[float], list[tuple[int, float]], int, int]:
    ikis, holds, press_pairs, active_press = [], [], [], {}
    last_ns = last_press_ns = None
    valid_count = anomalies = 0
    for ev in actions:
        if ev.at_ns < 0 or (last_ns is not None and ev.at_ns < last_ns):
            anomalies += 1
            continue
        last_ns, valid_count = ev.at_ns, valid_count + 1
        if ev.is_press:
            iki_ms = -1.0 if last_press_ns is None else (ev.at_ns - last_press_ns) / 1_000_000.0
            if 0.0 <= iki_ms <= MAX_INTERVAL_MS:
                ikis.append(iki_ms)
                press_pairs.append((ev.action_slot, iki_ms))
            last_press_ns = active_press[ev.action_slot] = ev.at_ns
            continue
        start_ns = active_press.pop(ev.action_slot, None)
        hold_ms = 0.0 if start_ns is None else (ev.at_ns - start_ns) / 1_000_000.0
        if 0.0 < hold_ms <= MAX_INTERVAL_MS:
            holds.append(hold_ms)
    return ikis, holds, press_pairs, valid_count, anomalies

def _shannon_entropy(counts: collections.Counter[int], total: int) -> float:
    return _finite(-sum((c / total) * math.log2(c / total) for c in counts.values() if c > 0)) if total > 0 else 0.0

def _extract_mouse_entropies(mouse_deltas: Sequence[MouseDeltaEvent]) -> tuple[float, float, int, int]:
    dir_c, step_c = collections.Counter(), collections.Counter()
    last_ns, valid, anomalies = None, 0, 0
    for ev in mouse_deltas:
        if ev.at_ns < 0 or (last_ns is not None and ev.at_ns < last_ns):
            anomalies += 1
            continue
        last_ns = ev.at_ns
        if ev.dx == 0 and ev.dy == 0:
            continue
        valid += 1
        dir_c[min(15, int((math.atan2(ev.dy, ev.dx) + math.pi) * 16.0 / math.tau))] += 1
        step_c[min(7, int(math.log2(math.hypot(ev.dx, ev.dy) + 1.0)))] += 1
    return _shannon_entropy(dir_c, valid), _shannon_entropy(step_c, valid), valid, anomalies

def _compute_moments(values: Sequence[float]) -> tuple[float, float, float, float]:
    n = len(values)
    if n < 2:
        return 0.0, 0.0, 0.0, 0.0
    mean, std = statistics.fmean(values), statistics.stdev(values)
    cv = std / mean if mean > 1e-9 else 0.0
    if n < 4 or std <= 1e-9:
        return _finite(std), _finite(cv), 0.0, 0.0
    zs = [(val - mean) / std for val in values]
    return _finite(std), _finite(cv), _finite(sum(z * z * z for z in zs) / n), _finite(sum(z * z * z * z for z in zs) / n - 3.0)

def _iter_bounded_windows(values: Sequence[float]) -> list[Sequence[float]]:
    if len(values) <= WINDOW_SIZE:
        return [values]
    windows = [values[i : i + WINDOW_SIZE] for i in range(0, len(values), WINDOW_SIZE)]
    if len(windows[-1]) < MIN_DIST_SAMPLES and len(windows) >= 2:
        windows[-1] = values[-WINDOW_SIZE:]
    return windows

def _autocorr_window(values: Sequence[float]) -> float:
    n = len(values)
    if n < MIN_DIST_SAMPLES:
        return 0.0
    mean = statistics.fmean(values)
    c = [val - mean for val in values]
    peak = 0.0
    for lag in range(1, min(MAX_AUTOCORR_LAG, n // 3) + 1):
        xs, ys = c[lag:], c[:-lag]
        denom = math.sqrt(sum(a * a for a in xs) * sum(b * b for b in ys))
        if denom > 1e-12:
            peak = max(peak, sum(a * b for a, b in zip(xs, ys, strict=True)) / denom)
    return _finite(peak)

def _lognormal_cdf(x: float, mu: float, sigma: float) -> float:
    if x <= 0.0:
        return 0.0
    if sigma <= 1e-9:
        return float(math.log(x) >= mu)
    return 0.5 * (1.0 + math.erf((math.log(x) - mu) / (sigma * math.sqrt(2.0))))

def _distribution_fit_window(values: Sequence[float]) -> tuple[float, float, float, float]:
    pos = sorted(val for val in values if val > 1e-6)
    n = len(pos)
    if n < MIN_DIST_SAMPLES or pos[-1] - pos[0] <= 1e-9:
        return 0.0, 0.0, 0.0, 0.0
    lo, span, logs = pos[0], pos[-1] - pos[0], [math.log(val) for val in pos]
    mu, sigma = statistics.fmean(logs), statistics.stdev(logs)
    ks_u, ks_ln, obs = 0.0, 0.0, [0] * 8
    for idx, val in enumerate(pos):
        u_cdf, ln_cdf = (val - lo) / span, _lognormal_cdf(val, mu, sigma)
        ks_u = max(ks_u, abs((idx + 1) / n - u_cdf), abs(u_cdf - idx / n))
        ks_ln = max(ks_ln, abs((idx + 1) / n - ln_cdf), abs(ln_cdf - idx / n))
        obs[min(7, int(u_cdf * 8))] += 1
    exp_u, chi2_u, chi2_ln = n / 8.0, 0.0, 0.0
    for idx, count in enumerate(obs):
        chi2_u += ((count - exp_u) ** 2) / exp_u
        p_l = 0.0 if idx == 0 else _lognormal_cdf(lo + span * idx / 8.0, mu, sigma)
        p_r = 1.0 if idx == 7 else _lognormal_cdf(lo + span * (idx + 1) / 8.0, mu, sigma)
        exp_ln = max(n * max(p_r - p_l, 0.0), 0.5)
        chi2_ln += ((count - exp_ln) ** 2) / exp_ln
    return _finite(ks_u), _finite(ks_ln), _finite(chi2_u), _finite(chi2_ln)

def _extract_timing_stats(values: Sequence[float], bin_width: float) -> TimingStats:
    std_ms, cv, skew, kurt = _compute_moments(values)
    ent = _shannon_entropy(collections.Counter(int(v // bin_width) for v in values), len(values))
    chunks = _iter_bounded_windows(values)
    autocorr = max((_autocorr_window(c) for c in chunks), default=0.0)
    ks_u, ks_ln, chi2_u, chi2_ln = (statistics.fmean(col) for col in zip(*(_distribution_fit_window(c) for c in chunks), strict=True))
    return TimingStats(len(values), _finite(std_ms * 1000.0), ent, cv, autocorr, skew, kurt, ks_u, ks_ln, chi2_u, chi2_ln)

def _ngram4_repetition_ratio(press_pairs: Sequence[tuple[int, float]]) -> float:
    if len(press_pairs) < 5:
        return 0.0
    tokens = [(slot, round(iki_ms / 5.0)) for slot, iki_ms in press_pairs]
    total = len(tokens) - 3
    return _clamp01(1.0 - len({tuple(tokens[idx : idx + 4]) for idx in range(total)}) / total)

def extract_features(actions: Sequence[ActionEvent], mouse_deltas: Sequence[MouseDeltaEvent] | None = None) -> MacroFeatureVector:
    ikis, holds, press_pairs, action_cnt, action_anom = _extract_action_streams(actions)
    m_dir, m_step, mouse_cnt, mouse_anom = _extract_mouse_entropies(mouse_deltas or ())
    sub_2ms = sum(1 for val in ikis if val < 2.0) / len(ikis) if ikis else 0.0
    return MacroFeatureVector(
        action_cnt, mouse_cnt, action_anom + mouse_anom,
        _finite(statistics.fmean(ikis) / 1000.0) if ikis else 0.0,
        _finite(min(ikis) / 1000.0) if ikis else 0.0,
        _finite(max(ikis) / 1000.0) if ikis else 0.0,
        _finite(sub_2ms), _ngram4_repetition_ratio(press_pairs), m_dir, m_step,
        _extract_timing_stats(ikis, 5.0), _extract_timing_stats(holds, 4.0),
    )

def _uniform_shape_signal(stats: TimingStats) -> float:
    if stats.count < MIN_DIST_SAMPLES or stats.cv <= 0.0:
        return 0.0
    cv_tight, kurt_flat = _clamp01((0.105 - stats.cv) / 0.055), _clamp01((-0.55 - stats.excess_kurtosis) / 0.65)
    ks_edge, chi2_edge = _clamp01((stats.ks_lognormal - stats.ks_uniform + 0.02) / 0.08), float(stats.chi2_uniform < stats.chi2_lognormal)
    return _clamp01(cv_tight * (0.35 + 0.65 * (0.45 * kurt_flat + 0.40 * ks_edge + 0.15 * chi2_edge)))

def score_features(f: MacroFeatureVector, threshold: float = DECISION_THRESHOLD) -> DetectionResult:
    reasons, signals = [], []
    if f.iki.count >= MIN_DIST_SAMPLES:
        mech = max(
            _clamp01((0.045 - min(f.iki.cv, f.hold.cv)) / 0.035),
            _clamp01((1.25 - f.iki.shannon_entropy) / 1.0), _clamp01(f.sub_2ms_burst_ratio / 0.12),
        )
        signals.append(mech)
        if mech >= threshold:
            reasons.append("low_variance_or_sub2ms_burst")
    u_iki, u_hold = _uniform_shape_signal(f.iki), _uniform_shape_signal(f.hold)
    for sig, label in (
        (_clamp01(max(u_iki, u_hold, 0.55 * (u_iki + u_hold))), "uniform_jitter_distribution"),
        (_clamp01((max(f.iki.autocorr_peak, f.hold.autocorr_peak) - 0.62) / 0.25), "periodic_autocorr_replay"),
        (_clamp01((f.ngram4_repetition_ratio - 0.25) / 0.35), "ngram4_sequence_replay"),
    ):
        signals.append(sig)
        if sig >= threshold:
            reasons.append(label)
    if f.mouse_count >= 32 and f.mouse_dir_entropy < 0.65 and f.mouse_step_entropy < 0.55:
        signals.append(0.85)
        reasons.append("low_entropy_linear_mouse")
    primary = max(signals) if signals else 0.0
    secondary = sum(s for s in signals if s >= 0.35) - (primary if primary >= 0.35 else 0.0)
    score = _clamp01(primary + 0.12 * secondary)
    return DetectionResult(score, score >= threshold, reasons, f)

def detect_macro(actions: Sequence[ActionEvent], mouse_deltas: Sequence[MouseDeltaEvent] | None = None, threshold: float = DECISION_THRESHOLD) -> DetectionResult:
    return score_features(extract_features(actions, mouse_deltas), threshold=threshold)

def recommend_fairplay_grade(score: float) -> str:
    safe = min(POLICY_THRESHOLDS["suspend"], _nonneg(score))
    return next((g for thr, g in ((100.0, "AUTO_SUSPEND"), (85.0, "QUARANTINE"), (60.0, "CORRECT"), (30.0, "OBSERVE")) if safe >= thr), "PASS")

def _flatten_fairplay_source(source: DetectionResult | MacroFeatureVector | Mapping[str, Any]) -> tuple[dict[str, Any], float]:
    if isinstance(source, Mapping):
        return dict(source), 0.0
    f = source.features if isinstance(source, DetectionResult) else source
    default_score = (source.score if isinstance(source, DetectionResult) else score_features(f).score) * 100.0
    return {
        "valid_samples": f.iki.count, "monotonic_anomaly_count": f.monotonic_anomaly_count,
        "mean_interval_sec": f.mean_interval_sec, "min_interval_sec": f.min_interval_sec, "max_interval_sec": f.max_interval_sec,
        "min_ipi_std_us": f.iki.std_us, "min_dwell_std_us": f.hold.std_us, "iki_shannon_entropy": f.iki.shannon_entropy,
        "iki_cv": f.iki.cv, "iki_autocorr_peak": f.iki.autocorr_peak, "ngram4_repetition_ratio": f.ngram4_repetition_ratio,
        "sub_2ms_burst_ratio": f.sub_2ms_burst_ratio, "mouse_dir_entropy": f.mouse_dir_entropy, "mouse_step_entropy": f.mouse_step_entropy,
    }, default_score

def _select_signal_kind(clock_bad: bool, insuff: bool, score: float, allowed: float, sub2ms: float, mean_s: float) -> str:
    if clock_bad:
        return "CLOCK"
    if insuff or score < allowed:
        return "OK"
    return "RATE" if (sub2ms >= 0.10 or 0.0 < mean_s < HIGH_RATE_INTERVAL_SEC) else "SEQUENCE"

def to_fairplay_risk_payload(
    source: DetectionResult | MacroFeatureVector | Mapping[str, Any], risk_score: float | None = None, allowed_threshold: float = POLICY_THRESHOLDS["watch"]
) -> dict[str, Any]:
    fm, default_score = _flatten_fairplay_source(source)
    valid, anom = int(_nonneg(fm.get("valid_samples", fm.get("iki_count", 0)))), int(_nonneg(fm.get("monotonic_anomaly_count", 0)))
    insuff, clock_bad = valid < MIN_DIST_SAMPLES, anom > 0 and (valid < MIN_DIST_SAMPLES or anom >= max(3, valid // 2))
    raw_score = default_score if risk_score is None else risk_score
    score = round(0.0 if (insuff or clock_bad) else min(100.0, _nonneg(raw_score)), 2)
    allowed = round(min(100.0, _nonneg(allowed_threshold, POLICY_THRESHOLDS["watch"])), 2)
    min_s = _nonneg(fm.get("min_interval_sec", 0.0)) if valid > 0 else 0.0
    max_s = max(min_s, _nonneg(fm.get("max_interval_sec", 0.0))) if valid > 0 else 0.0
    mean_s = min(max_s, max(min_s, _nonneg(fm.get("mean_interval_sec", 0.0)))) if valid > 0 else 0.0
    kind = _select_signal_kind(clock_bad, insuff, score, allowed, _nonneg(fm.get("sub_2ms_burst_ratio", 0.0)), mean_s)
    weight, grade = 0 if kind in {"OK", "CLOCK"} else int(min(100, max(0, round(score)))), recommend_fairplay_grade(score)
    return {
        "schema_version": SCHEMA_VERSION, "privacy_guard": {"anonymous_only": True, "contains_raw_keys_or_device_id": False},
        "risk_score": score, "recommended_grade": grade, "suggested_signal_kind": kind,
        "telemetry_alignment": {
            "metric": "INTERVAL", "unit": "seconds", "mean_interval_sec": round(mean_s, 6), "min_interval_sec": round(min_s, 6),
            "max_interval_sec": round(max_s, 6), "valid_samples": valid, "monotonic_anomaly_count": anom, "insufficient_samples": insuff,
        },
        "signal_projection": {"kind": kind, "weight": weight, "observed": score, "allowed": allowed, "hard": False},
        "registry_projection": {"score": score, "recommended_grade": grade, "review_only": True, "policy_thresholds": dict(POLICY_THRESHOLDS)},
        "witness_metrics": {k: round(_nonneg(fm.get(k, 0.0)), prec) for k, prec in WITNESS_SPECS},
    }

def _check_recursive_contract(node: Any, path: str = "$") -> list[str]:
    if isinstance(node, Mapping):
        pii = [f"forbidden PII/device key at {path}.{k}" for k in node if str(k).lower() in FORBIDDEN_PII_KEYS]
        return pii + [err for k, v in node.items() for err in _check_recursive_contract(v, f"{path}.{k}")]
    if isinstance(node, list):
        return [err for idx, item in enumerate(node) for err in _check_recursive_contract(item, f"{path}[{idx}]")]
    if isinstance(node, (int, float)) and not isinstance(node, bool) and (not math.isfinite(float(node)) or float(node) < 0.0):
        return [f"non-finite or negative numeric value at {path}: {node!r}"]
    return []

def validate_fairplay_risk_payload(payload: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    try:
        json.dumps(payload, allow_nan=False)
    except (TypeError, ValueError) as exc:
        errors.append(f"json serialization failed: {exc}")
    errors.extend(_check_recursive_contract(payload))
    guard, sig = payload.get("privacy_guard", {}), payload.get("signal_projection", {})
    reg, tel = payload.get("registry_projection", {}), payload.get("telemetry_alignment", {})
    weight, score = sig.get("weight"), reg.get("score")
    score_bad = isinstance(score, bool) or not isinstance(score, (int, float)) or not (0.0 <= float(score) <= 100.0)
    checks = (
        (guard.get("anonymous_only") is not True or guard.get("contains_raw_keys_or_device_id") is not False, "privacy_guard invariants violated"),
        (sig.get("kind") not in ALLOWED_SIGNAL_KINDS or sig.get("hard") is not False, "signal_projection kind invalid or hard must be False"),
        (isinstance(weight, bool) or not isinstance(weight, int) or not (0 <= weight <= 100), f"invalid signal_projection.weight: {weight!r}"),
        (score_bad, f"invalid registry_projection.score: {score!r}"),
        (not score_bad and reg.get("recommended_grade") != recommend_fairplay_grade(float(score)), "registry_projection.recommended_grade mismatches Policy.standard()"),
        (reg.get("review_only") is not True or reg.get("policy_thresholds") != POLICY_THRESHOLDS, "registry_projection review_only or policy_thresholds invalid"),
        (tel.get("metric") != "INTERVAL" or not (_nonneg(tel.get("min_interval_sec")) <= _nonneg(tel.get("mean_interval_sec")) <= _nonneg(tel.get("max_interval_sec"))), "telemetry_alignment contract violated"),
    )
    return errors + [msg for failed, msg in checks if failed]

def _gen_mouse_human(rng: random.Random, start_ns: int, count: int) -> list[MouseDeltaEvent]:
    events, angle, ts = [], rng.uniform(0.0, math.tau), start_ns
    for _ in range(count):
        angle += rng.gauss(0.0, 0.55)
        step = max(1.0, rng.lognormvariate(1.6, 0.55))
        dx, dy = round(math.cos(angle) * step), round(math.sin(angle) * step)
        events.append(MouseDeltaEvent(ts, 1 if (dx == 0 and dy == 0) else dx, dy))
        ts += int(rng.uniform(4.0, 16.0) * 1_000_000)
    return events

def _emit_press(actions: list[ActionEvent], ts_ns: int, slot: int, hold_ms: float) -> None:
    actions.extend((ActionEvent(ts_ns, slot, True), ActionEvent(ts_ns + max(500_000, int(hold_ms * 1_000_000)), slot, False)))

def _gen_sample(cls_name: str, rng: random.Random, presses: int = 96) -> list[ActionEvent]:
    actions, ts = [], 10_000_000_000
    if cls_name == "normal_human":
        base_iki, base_hold, next_pause = rng.uniform(115.0, 185.0), rng.uniform(48.0, 82.0), rng.randint(4, 9)
        for idx in range(presses):
            _emit_press(actions, ts, (idx + rng.randint(0, 2)) % 8, min(base_iki * 0.65, base_hold * rng.lognormvariate(0.0, 0.25)))
            pause = rng.uniform(120.0, 260.0) if idx == next_pause else 0.0
            next_pause = idx + rng.randint(4, 9) if idx == next_pause else next_pause
            ts += int(max(35.0, base_iki * rng.lognormvariate(0.0, 0.26) + pause) * 1_000_000)
        return sorted(actions, key=lambda ev: ev.at_ns)
    if cls_name == "pro_human_cancel":
        base_iki, base_hold, iki_s, hold_s = rng.uniform(58.0, 96.0), rng.uniform(24.0, 44.0), rng.uniform(0.14, 0.22), rng.uniform(0.16, 0.24)
        for idx in range(presses):
            _emit_press(actions, ts, idx % 6, max(12.0, min(base_iki * 0.60, base_hold * rng.lognormvariate(0.0, hold_s))))
            ts += int(max(25.0, base_iki * rng.lognormvariate(0.0, iki_s)) * 1_000_000)
        return sorted(actions, key=lambda ev: ev.at_ns)
    if cls_name == "fixed_ahk_macro":
        period, hold_base, chord = rng.uniform(45.0, 110.0), rng.uniform(16.0, 35.0), rng.random() < 0.35
        for idx in range(presses):
            _emit_press(actions, ts, idx % 4, hold_base + rng.uniform(0.0, 0.4))
            ts += int(((rng.uniform(0.4, 1.4) if (chord and idx % 4 == 1) else period) + rng.uniform(0.0, 0.4)) * 1_000_000)
        return sorted(actions, key=lambda ev: ev.at_ns)
    if cls_name == "uniform_jitter_hw_macro_10pct":
        base_iki, base_hold = rng.uniform(65.0, 135.0), rng.uniform(26.0, 52.0)
        for idx in range(presses):
            _emit_press(actions, ts, idx % 6, base_hold * rng.uniform(0.90, 1.10))
            ts += int(base_iki * rng.uniform(0.90, 1.10) * 1_000_000)
        return sorted(actions, key=lambda ev: ev.at_ns)
    loop_len = rng.randint(6, 10)
    slots = [rng.randint(0, 7) for _ in range(loop_len)]
    ikis = [max(35.0, 95.0 * rng.lognormvariate(0.0, 0.32)) for _ in range(loop_len)]
    holds = [max(16.0, 38.0 * rng.lognormvariate(0.0, 0.25)) for _ in range(loop_len)]
    for idx in range(presses):
        _emit_press(actions, ts, slots[idx % loop_len], holds[idx % loop_len] + rng.uniform(0.0, 0.6))
        ts += int((ikis[idx % loop_len] + rng.uniform(0.0, 0.8)) * 1_000_000)
    return sorted(actions, key=lambda ev: ev.at_ns)

def compute_roc_and_auc(labels: Sequence[int], scores: Sequence[float]) -> tuple[list[dict[str, float]], float]:
    total_pos, total_neg = sum(1 for y in labels if y == 1), sum(1 for y in labels if y != 1)
    if total_pos == 0 or total_neg == 0 or len(labels) != len(scores):
        return [{"threshold": 0.0, "fpr": 0.0, "tpr": 0.0}, {"threshold": 0.0, "fpr": 1.0, "tpr": 1.0}], 0.5
    paired = sorted(zip(scores, labels, strict=True), key=lambda item: item[0], reverse=True)
    points, tp, fp, idx = [{"threshold": paired[0][0] + 1e-6, "fpr": 0.0, "tpr": 0.0}], 0, 0, 0
    while idx < len(paired):
        thr = paired[idx][0]
        while idx < len(paired) and paired[idx][0] == thr:
            tp, fp, idx = tp + int(paired[idx][1] == 1), fp + int(paired[idx][1] != 1), idx + 1
        points.append({"threshold": thr, "fpr": fp / total_neg, "tpr": tp / total_pos})
    auc = sum((points[i]["fpr"] - points[i - 1]["fpr"]) * (points[i - 1]["tpr"] + points[i]["tpr"]) * 0.5 for i in range(1, len(points)))
    return points, _clamp01(auc)

def compute_confusion_matrix(labels: Sequence[int], scores: Sequence[float], threshold: float) -> dict[str, int]:
    c = {(1, 1): 0, (0, 1): 0, (0, 0): 0, (1, 0): 0}
    for label, score in zip(labels, scores, strict=True):
        c[(int(label == 1), int(score >= threshold))] += 1
    return {"tp": c[(1, 1)], "fp": c[(0, 1)], "tn": c[(0, 0)], "fn": c[(1, 0)]}

def calibrate_threshold(pro_scores: Sequence[float], human_scores: Sequence[float], macro_scores: Sequence[float], max_pro_fpr: float = 0.005) -> float:
    if not pro_scores or not macro_scores:
        return DECISION_THRESHOLD
    uniq = sorted(set(pro_scores) | set(human_scores) | set(macro_scores))
    cands = [uniq[-1] + 1e-4, *((uniq[i] + uniq[i + 1]) * 0.5 for i in range(len(uniq) - 1)), uniq[0] - 1e-4]
    best_key, best_thr = None, uniq[-1] + 1e-4
    for thr in cands:
        if sum(1 for s in pro_scores if s >= thr) / len(pro_scores) > max_pro_fpr + 1e-12:
            continue
        key = (sum(1 for s in macro_scores if s >= thr) / len(macro_scores), -(sum(1 for s in human_scores if s >= thr) / max(1, len(human_scores))), -thr)
        if best_key is None or key > best_key:
            best_key, best_thr = key, thr
    return round(best_thr, 6)

def evaluate_strict_gate(report: Mapping[str, Any], max_pro_fpr: float) -> dict[str, Any]:
    pc = report["classes"]
    checks = {
        "overall_roc_auc_ge_0_99": report["overall_roc_auc"] >= 0.99,
        "pro_human_cancel_fpr_le_limit": pc["pro_human_cancel"]["detection_rate"] <= max_pro_fpr + 1e-12,
        "fixed_ahk_macro_tpr_eq_1": pc["fixed_ahk_macro"]["detection_rate"] == 1.0,
        "recorded_replay_macro_tpr_eq_1": pc["recorded_replay_macro"]["detection_rate"] == 1.0,
        "uniform_jitter_hw_macro_10pct_tpr_ge_0_98": pc["uniform_jitter_hw_macro_10pct"]["detection_rate"] >= 0.98,
        "fairplay_payload_valid": validate_fairplay_risk_payload(report["fairplay_risk_payload"]) == [],
    }
    return {"passed": all(checks.values()), "checks": checks}

def run_benchmark(seed: int = 191, samples_per_class: int = 200, max_pro_fpr: float = 0.005) -> dict[str, Any]:
    rng, by_class, labels, scores, payloads = random.Random(seed), {name: [] for name in ALL_CLASSES}, [], [], {}
    for cls_name in ALL_CLASSES:
        label = int(cls_name in MACRO_CLASSES)
        for _ in range(samples_per_class):
            res = detect_macro(_gen_sample(cls_name, rng, 96), _gen_mouse_human(rng, 10_000_000_000, 48))
            by_class[cls_name].append(res.score)
            labels.append(label)
            scores.append(res.score)
            payloads.setdefault(cls_name, to_fairplay_risk_payload(res))
    thr = calibrate_threshold(by_class["pro_human_cancel"], [s for c in HUMAN_CLASSES for s in by_class[c]], [s for c in MACRO_CLASSES for s in by_class[c]], max_pro_fpr)
    _, auc = compute_roc_and_auc(labels, scores)
    classes = {
        name: {
            "is_macro_class": name in MACRO_CLASSES, "samples": len(sc), "flagged": (fl := sum(1 for s in sc if s >= thr)),
            "detection_rate": round(fl / len(sc), 6) if sc else 0.0,
            "mean_score": round(statistics.fmean(sc), 6) if sc else 0.0,
        }
        for name, sc in by_class.items()
    }
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "seed": seed, "samples_per_class": samples_per_class,
        "total_samples": len(labels), "max_pro_fpr": max_pro_fpr, "calibrated_threshold": thr,
        "overall_roc_auc": round(auc, 6), "confusion_matrix": compute_confusion_matrix(labels, scores, thr),
        "classes": classes, "fairplay_risk_payload": payloads["fixed_ahk_macro"], "fairplay_risk_payload_by_class": payloads,
    }
    report["strict_gate"] = evaluate_strict_gate(report, max_pro_fpr)
    return report

def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L191 input macro detector benchmark and FairPlay adapter.")
    for flag, kw in (("--seed", {"type": int, "default": 191}), ("--samples-per-class", {"type": int, "default": 200}),
                     ("--max-pro-fpr", {"type": float, "default": 0.005}), ("--json", {"action": "store_true"}), ("--strict-gate", {"action": "store_true"})):
        parser.add_argument(flag, **kw)
    args = parser.parse_args(argv)
    report = run_benchmark(seed=args.seed, samples_per_class=args.samples_per_class, max_pro_fpr=args.max_pro_fpr)
    print(json.dumps(report, allow_nan=False, ensure_ascii=False, indent=2))
    return 1 if (args.strict_gate and not report["strict_gate"]["passed"]) else 0

if __name__ == "__main__":
    raise SystemExit(main())
