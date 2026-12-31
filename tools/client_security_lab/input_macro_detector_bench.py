# 【模块职责】纯标准库多维统计学与分布形态宏检测引擎及 5 类连招基准评测台。
# 【上游入口与下游输出】接收 P18Pulse 同构匿名键鼠事件流，输出多维特征向量、风险分、可解释原因与 JSON 基准报告。
# 【线程模型与不变量】无全局可变状态、纯函数特征提取；仅处理匿名动作槽与相对位移，所有浮点输出保证有限性。
# 【安全修改指南】保持纯标准库零第三方依赖，不改原版连招取消帧窗口，修改后运行 test_l191_input_macro_detector_bench.py。

from __future__ import annotations

import argparse
import collections
import dataclasses
import json
import math
import random
import statistics

MIN_DIST_SAMPLES = 8
MAX_AUTOCORR_LAG = 16
MAX_INTERVAL_MS = 5000.0
DECISION_THRESHOLD = 0.50


@dataclasses.dataclass(frozen=True)
class ActionEvent:
    at_ns: int
    action_slot: int
    is_press: bool


@dataclasses.dataclass(frozen=True)
class MouseDeltaEvent:
    at_ns: int
    dx: int
    dy: int


@dataclasses.dataclass(frozen=True)
class MacroFeatureVector:
    action_count: int
    iki_count: int
    hold_count: int
    mouse_count: int
    monotonic_anomaly_count: int
    iki_shannon_entropy: float
    hold_shannon_entropy: float
    iki_cv: float
    hold_cv: float
    iki_autocorr_peak: float
    hold_autocorr_peak: float
    sub_2ms_burst_ratio: float
    iki_skewness: float
    iki_excess_kurtosis: float
    hold_skewness: float
    hold_excess_kurtosis: float
    iki_ks_uniform: float
    iki_ks_lognormal: float
    iki_chi2_uniform: float
    iki_chi2_lognormal: float
    hold_ks_uniform: float
    hold_ks_lognormal: float
    hold_chi2_uniform: float
    hold_chi2_lognormal: float
    ngram4_repetition_ratio: float
    mouse_dir_entropy: float
    mouse_step_entropy: float


@dataclasses.dataclass(frozen=True)
class DetectionResult:
    score: float
    is_macro: bool
    reasons: list[str]
    features: MacroFeatureVector


def _finite(value: float) -> float:
    return float(value) if math.isfinite(value) else 0.0


def _clamp01(value: float) -> float:
    clean = _finite(value)
    if clean <= 0.0:
        return 0.0
    return min(1.0, clean)


def _extract_action_streams(
    actions: list[ActionEvent],
) -> tuple[list[float], list[float], list[tuple[int, float]], int, int]:
    ikis: list[float] = []
    holds: list[float] = []
    press_pairs: list[tuple[int, float]] = []
    active_press: dict[int, int] = {}
    last_ns: int | None = None
    last_press_ns: int | None = None
    valid_count = 0
    anomalies = 0
    for ev in actions:
        if ev.at_ns < 0 or (last_ns is not None and ev.at_ns < last_ns):
            anomalies += 1
            continue
        last_ns = ev.at_ns
        valid_count += 1
        if ev.is_press:
            iki_ms = -1.0 if last_press_ns is None else (ev.at_ns - last_press_ns) / 1_000_000.0
            if 0.0 <= iki_ms <= MAX_INTERVAL_MS:
                ikis.append(iki_ms)
                press_pairs.append((ev.action_slot, iki_ms))
            last_press_ns = ev.at_ns
            active_press[ev.action_slot] = ev.at_ns
            continue
        start_ns = active_press.pop(ev.action_slot, None)
        hold_ms = 0.0 if start_ns is None else (ev.at_ns - start_ns) / 1_000_000.0
        if 0.0 < hold_ms <= MAX_INTERVAL_MS:
            holds.append(hold_ms)
    return ikis, holds, press_pairs, valid_count, anomalies


def _shannon_entropy_counts(counts: collections.Counter[int], total: int) -> float:
    if total <= 0:
        return 0.0
    entropy = 0.0
    for count in counts.values():
        if count > 0:
            prob = count / total
            entropy -= prob * math.log2(prob)
    return _finite(entropy)


def _extract_mouse_entropies(
    mouse_deltas: list[MouseDeltaEvent],
) -> tuple[float, float, int, int]:
    dir_counts: collections.Counter[int] = collections.Counter()
    step_counts: collections.Counter[int] = collections.Counter()
    last_ns: int | None = None
    valid = 0
    anomalies = 0
    for ev in mouse_deltas:
        if ev.at_ns < 0 or (last_ns is not None and ev.at_ns < last_ns):
            anomalies += 1
            continue
        last_ns = ev.at_ns
        if ev.dx == 0 and ev.dy == 0:
            continue
        valid += 1
        angle = math.atan2(ev.dy, ev.dx) + math.pi
        dir_counts[min(15, int(angle * 16.0 / (2.0 * math.pi)))] += 1
        step_counts[min(7, int(math.log2(math.hypot(ev.dx, ev.dy) + 1.0)))] += 1
    return (
        _shannon_entropy_counts(dir_counts, valid), _shannon_entropy_counts(step_counts, valid),
        valid, anomalies,
    )


def _binned_shannon_entropy(values: list[float], bin_width: float) -> float:
    if not values or bin_width <= 0.0:
        return 0.0
    counts: collections.Counter[int] = collections.Counter()
    for val in values:
        counts[int(val // bin_width)] += 1
    return _shannon_entropy_counts(counts, len(values))


def _compute_moments(values: list[float]) -> tuple[float, float, float]:
    n = len(values)
    if n < 2:
        return 0.0, 0.0, 0.0
    mean = statistics.fmean(values)
    std = statistics.stdev(values)
    cv = std / mean if mean > 1e-9 else 0.0
    if n < 4 or std <= 1e-9:
        return _finite(cv), 0.0, 0.0
    inv_std = 1.0 / std
    m3 = 0.0
    m4 = 0.0
    for val in values:
        z = (val - mean) * inv_std
        z2 = z * z
        m3 += z2 * z
        m4 += z2 * z2
    return _finite(cv), _finite(m3 / n), _finite((m4 / n) - 3.0)


def _autocorr_peak(values: list[float], max_lag: int = MAX_AUTOCORR_LAG) -> float:
    n = len(values)
    if n < MIN_DIST_SAMPLES:
        return 0.0
    mean = statistics.fmean(values)
    centered = [val - mean for val in values]
    upper_lag = min(max_lag, n // 3)
    peak = 0.0
    for lag in range(1, upper_lag + 1):
        num = 0.0
        d1 = 0.0
        d2 = 0.0
        for idx in range(lag, n):
            a = centered[idx]
            b = centered[idx - lag]
            num += a * b
            d1 += a * a
            d2 += b * b
        denom = math.sqrt(d1 * d2)
        if denom > 1e-12:
            peak = max(peak, num / denom)
    return _finite(peak)


def _lognormal_cdf(x: float, mu: float, sigma: float) -> float:
    if x <= 0.0:
        return 0.0
    if sigma <= 1e-9:
        return 1.0 if math.log(x) >= mu else 0.0
    z = (math.log(x) - mu) / (sigma * math.sqrt(2.0))
    return 0.5 * (1.0 + math.erf(z))


def _binned_chi2(
    obs: list[int], n: int, lo: float, span: float, mu: float, sigma: float
) -> tuple[float, float]:
    bins = len(obs)
    exp_u = n / bins
    chi2_u = 0.0
    chi2_ln = 0.0
    for idx, count in enumerate(obs):
        chi2_u += ((count - exp_u) ** 2) / exp_u
        left = lo + (span * idx) / bins
        right = lo + (span * (idx + 1)) / bins
        p_left = 0.0 if idx == 0 else _lognormal_cdf(left, mu, sigma)
        p_right = 1.0 if idx == bins - 1 else _lognormal_cdf(right, mu, sigma)
        exp_ln = max(n * max(p_right - p_left, 0.0), 0.5)
        chi2_ln += ((count - exp_ln) ** 2) / exp_ln
    return chi2_u, chi2_ln


def _distribution_fit_tests(values: list[float]) -> tuple[float, float, float, float]:
    pos = sorted(val for val in values if val > 1e-6)
    n = len(pos)
    if n < MIN_DIST_SAMPLES:
        return 0.0, 0.0, 0.0, 0.0
    lo, hi = pos[0], pos[-1]
    span = hi - lo
    if span <= 1e-9:
        return 0.0, 0.0, 0.0, 0.0
    logs = [math.log(val) for val in pos]
    mu = statistics.fmean(logs)
    sigma = statistics.stdev(logs)
    ks_u = 0.0
    ks_ln = 0.0
    obs = [0] * 8
    for idx, val in enumerate(pos):
        f_hi = (idx + 1) / n
        f_lo = idx / n
        u_cdf = (val - lo) / span
        ln_cdf = _lognormal_cdf(val, mu, sigma)
        ks_u = max(ks_u, abs(f_hi - u_cdf), abs(u_cdf - f_lo))
        ks_ln = max(ks_ln, abs(f_hi - ln_cdf), abs(ln_cdf - f_lo))
        obs[min(7, int(u_cdf * 8))] += 1
    chi2_u, chi2_ln = _binned_chi2(obs, n, lo, span, mu, sigma)
    return _finite(ks_u), _finite(ks_ln), _finite(chi2_u), _finite(chi2_ln)


def _ngram4_repetition_ratio(press_pairs: list[tuple[int, float]]) -> float:
    if len(press_pairs) < 5:
        return 0.0
    tokens = [(slot, round(iki_ms / 5.0)) for slot, iki_ms in press_pairs]
    total_grams = len(tokens) - 3
    seen = {tuple(tokens[idx : idx + 4]) for idx in range(total_grams)}
    return _clamp01(1.0 - (len(seen) / total_grams))


def extract_features(
    actions: list[ActionEvent], mouse_deltas: list[MouseDeltaEvent] | None = None
) -> MacroFeatureVector:
    ikis, holds, press_pairs, action_cnt, action_anom = _extract_action_streams(actions)
    deltas = mouse_deltas if mouse_deltas is not None else []
    m_dir_ent, m_step_ent, mouse_cnt, mouse_anom = _extract_mouse_entropies(deltas)
    iki_cv, iki_skew, iki_kurt = _compute_moments(ikis)
    hold_cv, hold_skew, hold_kurt = _compute_moments(holds)
    iki_ks_u, iki_ks_ln, iki_chi2_u, iki_chi2_ln = _distribution_fit_tests(ikis)
    hold_ks_u, hold_ks_ln, hold_chi2_u, hold_chi2_ln = _distribution_fit_tests(holds)
    sub_2ms = sum(1 for val in ikis if val < 2.0) / len(ikis) if ikis else 0.0
    return MacroFeatureVector(
        action_count=action_cnt, iki_count=len(ikis), hold_count=len(holds),
        mouse_count=mouse_cnt, monotonic_anomaly_count=action_anom + mouse_anom,
        iki_shannon_entropy=_binned_shannon_entropy(ikis, 5.0),
        hold_shannon_entropy=_binned_shannon_entropy(holds, 4.0),
        iki_cv=iki_cv, hold_cv=hold_cv,
        iki_autocorr_peak=_autocorr_peak(ikis), hold_autocorr_peak=_autocorr_peak(holds),
        sub_2ms_burst_ratio=_finite(sub_2ms),
        iki_skewness=iki_skew, iki_excess_kurtosis=iki_kurt,
        hold_skewness=hold_skew, hold_excess_kurtosis=hold_kurt,
        iki_ks_uniform=iki_ks_u, iki_ks_lognormal=iki_ks_ln,
        iki_chi2_uniform=iki_chi2_u, iki_chi2_lognormal=iki_chi2_ln,
        hold_ks_uniform=hold_ks_u, hold_ks_lognormal=hold_ks_ln,
        hold_chi2_uniform=hold_chi2_u, hold_chi2_lognormal=hold_chi2_ln,
        ngram4_repetition_ratio=_ngram4_repetition_ratio(press_pairs),
        mouse_dir_entropy=m_dir_ent, mouse_step_entropy=m_step_ent,
    )


def _uniform_shape_signal(
    count: int, cv: float, kurt: float, ks_u: float, ks_ln: float, chi2_u: float, chi2_ln: float
) -> float:
    if count < MIN_DIST_SAMPLES or cv <= 0.0:
        return 0.0
    cv_tight = _clamp01((0.105 - cv) / 0.055)
    kurt_flat = _clamp01((-0.55 - kurt) / 0.65)
    ks_edge = _clamp01((ks_ln - ks_u + 0.02) / 0.08)
    chi2_edge = 1.0 if chi2_u < chi2_ln else 0.0
    shape = 0.45 * kurt_flat + 0.40 * ks_edge + 0.15 * chi2_edge
    return _clamp01(cv_tight * (0.35 + 0.65 * shape))


def score_features(f: MacroFeatureVector) -> DetectionResult:
    reasons: list[str] = []
    signals: list[float] = []
    if f.iki_count >= MIN_DIST_SAMPLES:
        mech = max(
            _clamp01((0.045 - min(f.iki_cv, f.hold_cv)) / 0.035),
            _clamp01((1.25 - f.iki_shannon_entropy) / 1.0),
            _clamp01(f.sub_2ms_burst_ratio / 0.12),
        )
        signals.append(mech)
        if mech >= DECISION_THRESHOLD:
            reasons.append("low_variance_or_sub2ms_burst")
    u_iki = _uniform_shape_signal(
        f.iki_count, f.iki_cv, f.iki_excess_kurtosis,
        f.iki_ks_uniform, f.iki_ks_lognormal, f.iki_chi2_uniform, f.iki_chi2_lognormal,
    )
    u_hold = _uniform_shape_signal(
        f.hold_count, f.hold_cv, f.hold_excess_kurtosis,
        f.hold_ks_uniform, f.hold_ks_lognormal, f.hold_chi2_uniform, f.hold_chi2_lognormal,
    )
    unif = _clamp01(max(u_iki, u_hold, 0.55 * (u_iki + u_hold)))
    auto_sig = _clamp01((max(f.iki_autocorr_peak, f.hold_autocorr_peak) - 0.62) / 0.25)
    ngram_sig = _clamp01((f.ngram4_repetition_ratio - 0.25) / 0.35)
    named = [
        (unif, "uniform_jitter_distribution"),
        (auto_sig, "periodic_autocorr_replay"),
        (ngram_sig, "ngram4_sequence_replay"),
    ]
    for sig, label in named:
        signals.append(sig)
        if sig >= DECISION_THRESHOLD:
            reasons.append(label)
    if f.mouse_count >= 32 and f.mouse_dir_entropy < 0.65 and f.mouse_step_entropy < 0.55:
        signals.append(0.85)
        reasons.append("low_entropy_linear_mouse")
    primary = max(signals) if signals else 0.0
    secondary = sum(s for s in signals if s >= 0.35) - (primary if primary >= 0.35 else 0.0)
    score = _clamp01(primary + 0.12 * secondary)
    return DetectionResult(score=score, is_macro=score >= DECISION_THRESHOLD, reasons=reasons, features=f)


def detect_macro(
    actions: list[ActionEvent], mouse_deltas: list[MouseDeltaEvent] | None = None
) -> DetectionResult:
    return score_features(extract_features(actions, mouse_deltas))


def _gen_mouse_human(rng: random.Random, start_ns: int, count: int) -> list[MouseDeltaEvent]:
    events: list[MouseDeltaEvent] = []
    angle = rng.uniform(0.0, 2.0 * math.pi)
    ts = start_ns
    for _ in range(count):
        angle += rng.gauss(0.0, 0.55)
        step = max(1.0, rng.lognormvariate(1.6, 0.55))
        dx = round(math.cos(angle) * step)
        dy = round(math.sin(angle) * step)
        events.append(MouseDeltaEvent(at_ns=ts, dx=1 if (dx == 0 and dy == 0) else dx, dy=dy))
        ts += int(rng.uniform(4.0, 16.0) * 1_000_000)
    return events


def _emit_press(actions: list[ActionEvent], ts_ns: int, slot: int, hold_ms: float) -> None:
    actions.append(ActionEvent(at_ns=ts_ns, action_slot=slot, is_press=True))
    actions.append(ActionEvent(at_ns=ts_ns + max(500_000, int(hold_ms * 1_000_000)), action_slot=slot, is_press=False))


def _gen_human_sample(cls_name: str, rng: random.Random, presses: int) -> list[ActionEvent]:
    actions: list[ActionEvent] = []
    ts = 10_000_000_000
    if cls_name == "normal_human":
        base_iki, base_hold = rng.uniform(115.0, 185.0), rng.uniform(48.0, 82.0)
        next_pause = rng.randint(4, 9)
        for idx in range(presses):
            hold = min(base_iki * 0.65, base_hold * rng.lognormvariate(0.0, 0.25))
            _emit_press(actions, ts, (idx + rng.randint(0, 2)) % 8, hold)
            pause = 0.0
            if idx == next_pause:
                pause = rng.uniform(120.0, 260.0)
                next_pause = idx + rng.randint(4, 9)
            ts += int(max(35.0, base_iki * rng.lognormvariate(0.0, 0.26) + pause) * 1_000_000)
        actions.sort(key=lambda ev: ev.at_ns)
        return actions
    base_iki, base_hold = rng.uniform(58.0, 96.0), rng.uniform(24.0, 44.0)
    iki_s, hold_s = rng.uniform(0.14, 0.22), rng.uniform(0.16, 0.24)
    for idx in range(presses):
        hold = max(12.0, min(base_iki * 0.60, base_hold * rng.lognormvariate(0.0, hold_s)))
        _emit_press(actions, ts, idx % 6, hold)
        ts += int(max(25.0, base_iki * rng.lognormvariate(0.0, iki_s)) * 1_000_000)
    actions.sort(key=lambda ev: ev.at_ns)
    return actions


def _gen_macro_sample(cls_name: str, rng: random.Random, presses: int) -> list[ActionEvent]:
    actions: list[ActionEvent] = []
    ts = 10_000_000_000
    if cls_name == "fixed_ahk_macro":
        period, hold_base = rng.uniform(45.0, 110.0), rng.uniform(16.0, 35.0)
        chord = rng.random() < 0.35
        for idx in range(presses):
            _emit_press(actions, ts, idx % 4, hold_base + rng.uniform(0.0, 0.4))
            step = rng.uniform(0.4, 1.4) if (chord and idx % 4 == 1) else period
            ts += int((step + rng.uniform(0.0, 0.4)) * 1_000_000)
        actions.sort(key=lambda ev: ev.at_ns)
        return actions
    if cls_name == "uniform_jitter_hw_macro_10pct":
        base_iki, base_hold = rng.uniform(65.0, 135.0), rng.uniform(26.0, 52.0)
        for idx in range(presses):
            _emit_press(actions, ts, idx % 6, base_hold * rng.uniform(0.90, 1.10))
            ts += int(base_iki * rng.uniform(0.90, 1.10) * 1_000_000)
        actions.sort(key=lambda ev: ev.at_ns)
        return actions
    loop_len = rng.randint(6, 10)
    slots = [rng.randint(0, 7) for _ in range(loop_len)]
    ikis = [max(35.0, 95.0 * rng.lognormvariate(0.0, 0.32)) for _ in range(loop_len)]
    holds = [max(16.0, 38.0 * rng.lognormvariate(0.0, 0.25)) for _ in range(loop_len)]
    for idx in range(presses):
        k = idx % loop_len
        _emit_press(actions, ts, slots[k], holds[k] + rng.uniform(0.0, 0.6))
        ts += int((ikis[k] + rng.uniform(0.0, 0.8)) * 1_000_000)
    actions.sort(key=lambda ev: ev.at_ns)
    return actions


def compute_roc_auc(labels_and_scores: list[tuple[int, float]]) -> float:
    pos_cnt = sum(1 for label, _ in labels_and_scores if label == 1)
    neg_cnt = len(labels_and_scores) - pos_cnt
    if pos_cnt == 0 or neg_cnt == 0:
        return 0.0
    ordered = sorted(labels_and_scores, key=lambda item: item[1])
    rank_sum = 0.0
    idx = 0
    total = len(ordered)
    while idx < total:
        end = idx + 1
        while end < total and ordered[end][1] == ordered[idx][1]:
            end += 1
        avg_rank = (idx + 1 + end) * 0.5
        rank_sum += avg_rank * sum(1 for pos in range(idx, end) if ordered[pos][0] == 1)
        idx = end
    return _clamp01((rank_sum - pos_cnt * (pos_cnt + 1) * 0.5) / (pos_cnt * neg_cnt))


def run_benchmark(seed: int = 20260191, samples_per_class: int = 200) -> dict[str, object]:
    rng = random.Random(seed)
    classes = [
        ("normal_human", 0),
        ("pro_human_cancel", 0),
        ("fixed_ahk_macro", 1),
        ("uniform_jitter_hw_macro_10pct", 1),
        ("recorded_replay_macro", 1),
    ]
    labels_and_scores: list[tuple[int, float]] = []
    per_class: dict[str, dict[str, object]] = {}
    for cls_name, label in classes:
        flagged = 0
        scores: list[float] = []
        for _ in range(samples_per_class):
            gen = _gen_human_sample if label == 0 else _gen_macro_sample
            result = detect_macro(gen(cls_name, rng, 96), _gen_mouse_human(rng, 10_000_000_000, 48))
            scores.append(result.score)
            labels_and_scores.append((label, result.score))
            flagged += int(result.is_macro)
        rate = flagged / samples_per_class if samples_per_class > 0 else 0.0
        per_class[cls_name] = {
            "is_macro_class": bool(label),
            "samples": samples_per_class,
            "flagged": flagged,
            "detection_rate": round(rate, 6),
            "mean_score": round(statistics.fmean(scores), 6) if scores else 0.0,
        }
    return {
        "seed": seed,
        "samples_per_class": samples_per_class,
        "threshold": DECISION_THRESHOLD,
        "overall_roc_auc": round(compute_roc_auc(labels_and_scores), 6),
        "classes": per_class,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pure-stdlib multi-dimensional macro detector bench")
    parser.add_argument("--seed", type=int, default=20260191)
    parser.add_argument("--samples-per-class", type=int, default=200)
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)
    report = run_benchmark(seed=args.seed, samples_per_class=args.samples_per_class)
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"seed={report['seed']} overall_roc_auc={report['overall_roc_auc']}")
        for name, stats in report["classes"].items():
            print(f"  {name}: {stats['flagged']}/{stats['samples']} ({stats['detection_rate']:.4f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
