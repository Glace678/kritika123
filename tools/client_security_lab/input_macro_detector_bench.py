# 【模块职责】提供五类红蓝对抗连招输入宏合成基准台、防御侧多维特征评分器与约束 FPR 的 ROC 阈值自动标定 CLI。
# 【上游入口与下游输出】通过命令行或单元测试调用；输出确定性 JSON/文本评估报告，不修改任何游戏客户端文件。
# 【线程模型与不变量】纯标准库无状态计算，局部 Random 隔离保证同种子字节级复现；异常时间戳与超长序列绝不输出 NaN。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅用于防御侧检测评估，严禁添加对抗规避优化器或引入第三方依赖。

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
import random
import sys
from typing import Any, Sequence

HUMAN_CLASSES = ("normal_human", "pro_human_cancel")
MACRO_CLASSES = ("fixed_ahk_macro", "uniform_jitter_hw_macro_10pct", "recorded_replay_macro")
ALL_CLASSES = HUMAN_CLASSES + MACRO_CLASSES
COMBO_KEYS = ("LMB", "RMB", "Q", "E", "R", "F", "SPACE", "SHIFT")
MAX_ANALYSIS_EVENTS = 512


@dataclass(frozen=True)
class InputEvent:
    t_ms: float
    key: str
    hold_ms: float
    x: float
    y: float


def _lognormal_ms(rng: random.Random, median_ms: float, sigma: float, lo: float = 8.0) -> float:
    return max(lo, median_ms * math.exp(rng.gauss(0.0, sigma)))


def _step_human_mouse(rng: random.Random, x: float, y: float, angle: float, speed: float) -> tuple[float, float, float]:
    angle += rng.gauss(0.0, 0.35)
    step = max(1.0, rng.gauss(speed, speed * 0.35))
    nx = x + math.cos(angle) * step + rng.gauss(0.0, 1.8)
    ny = y + math.sin(angle) * step + rng.gauss(0.0, 1.8)
    return nx, ny, angle


def _gen_normal_human(rng: random.Random, length: int = 40) -> list[InputEvent]:
    events: list[InputEvent] = []
    t_ms = rng.uniform(0.0, 500.0)
    x, y, angle = rng.uniform(400.0, 1200.0), rng.uniform(250.0, 750.0), rng.uniform(0.0, math.tau)
    base_iki = rng.uniform(135.0, 210.0)
    base_hold = rng.uniform(55.0, 95.0)
    for idx in range(length):
        if idx > 0:
            t_ms += _lognormal_ms(rng, base_iki, rng.uniform(0.28, 0.40), 25.0)
        hold = _lognormal_ms(rng, base_hold, 0.28, 18.0)
        x, y, angle = _step_human_mouse(rng, x, y, angle, rng.uniform(10.0, 26.0))
        events.append(InputEvent(t_ms, rng.choice(COMBO_KEYS), hold, x, y))
    return events


def _gen_pro_human_cancel(rng: random.Random, length: int = 40) -> list[InputEvent]:
    events: list[InputEvent] = []
    t_ms = rng.uniform(0.0, 500.0)
    x, y, angle = rng.uniform(400.0, 1200.0), rng.uniform(250.0, 750.0), rng.uniform(0.0, math.tau)
    cancel_seq = tuple(rng.sample(COMBO_KEYS, 4))
    fast_iki = rng.uniform(62.0, 98.0)
    recovery_iki = rng.uniform(155.0, 235.0)
    base_hold = rng.uniform(38.0, 65.0)
    for idx in range(length):
        if idx > 0:
            median = recovery_iki if (idx % 4 == 0) else fast_iki
            t_ms += _lognormal_ms(rng, median, rng.uniform(0.20, 0.28), 22.0)
        hold = _lognormal_ms(rng, base_hold, 0.22, 14.0)
        x, y, angle = _step_human_mouse(rng, x, y, angle, rng.uniform(14.0, 32.0))
        key = cancel_seq[idx % len(cancel_seq)] if rng.random() > 0.15 else rng.choice(COMBO_KEYS)
        events.append(InputEvent(t_ms, key, hold, x, y))
    return events


def _gen_fixed_ahk_macro(rng: random.Random, length: int = 40) -> list[InputEvent]:
    events: list[InputEvent] = []
    t_ms = rng.uniform(0.0, 500.0)
    x, y = rng.uniform(400.0, 1200.0), rng.uniform(250.0, 750.0)
    seq = tuple(rng.sample(COMBO_KEYS, rng.randint(3, 5)))
    period = rng.uniform(50.0, 115.0)
    hold_base = rng.uniform(18.0, 35.0)
    dx, dy = (0.0, 0.0) if rng.random() < 0.6 else (rng.uniform(-4.0, 4.0), rng.uniform(-4.0, 4.0))
    for idx in range(length):
        if idx > 0:
            t_ms += max(4.0, period + rng.uniform(-1.5, 1.5))
        hold = max(4.0, hold_base + rng.uniform(-0.8, 0.8))
        x += dx
        y += dy
        events.append(InputEvent(t_ms, seq[idx % len(seq)], hold, x, y))
    return events


def _gen_uniform_jitter_hw_macro(rng: random.Random, length: int = 40) -> list[InputEvent]:
    events: list[InputEvent] = []
    t_ms = rng.uniform(0.0, 500.0)
    x, y = rng.uniform(400.0, 1200.0), rng.uniform(250.0, 750.0)
    seq = tuple(rng.sample(COMBO_KEYS, rng.randint(3, 5)))
    base_iki = rng.uniform(60.0, 130.0)
    base_hold = rng.uniform(25.0, 50.0)
    step_dx, step_dy = rng.uniform(-3.0, 3.0), rng.uniform(-3.0, 3.0)
    for idx in range(length):
        if idx > 0:
            t_ms += base_iki * (1.0 + rng.uniform(-0.10, 0.10))
        hold = base_hold * (1.0 + rng.uniform(-0.10, 0.10))
        x += step_dx + rng.uniform(-0.25, 0.25)
        y += step_dy + rng.uniform(-0.25, 0.25)
        events.append(InputEvent(t_ms, seq[idx % len(seq)], hold, x, y))
    return events


def _gen_recorded_replay_macro(rng: random.Random, length: int = 40) -> list[InputEvent]:
    tpl_len = rng.randint(6, 10)
    template = _gen_normal_human(rng, tpl_len)
    tpl_ikis = [max(15.0, template[i].t_ms - template[i - 1].t_ms) for i in range(1, tpl_len)]
    tpl_ikis.append(_lognormal_ms(rng, 160.0, 0.30, 30.0))
    tpl_dxy = [(template[i].x - template[i - 1].x, template[i].y - template[i - 1].y) for i in range(1, tpl_len)]
    tpl_dxy.append((0.0, 0.0))
    events: list[InputEvent] = []
    t_ms = rng.uniform(0.0, 500.0)
    x, y = rng.uniform(400.0, 1200.0), rng.uniform(250.0, 750.0)
    for idx in range(length):
        slot = idx % tpl_len
        if idx > 0:
            t_ms += max(5.0, tpl_ikis[(idx - 1) % tpl_len] + rng.uniform(-1.5, 1.5))
            dx, dy = tpl_dxy[(idx - 1) % tpl_len]
            x += dx + rng.uniform(-0.4, 0.4)
            y += dy + rng.uniform(-0.4, 0.4)
        hold = max(5.0, template[slot].hold_ms + rng.uniform(-1.0, 1.0))
        events.append(InputEvent(t_ms, template[slot].key, hold, x, y))
    return events


GENERATORS = {
    "normal_human": _gen_normal_human,
    "pro_human_cancel": _gen_pro_human_cancel,
    "fixed_ahk_macro": _gen_fixed_ahk_macro,
    "uniform_jitter_hw_macro_10pct": _gen_uniform_jitter_hw_macro,
    "recorded_replay_macro": _gen_recorded_replay_macro,
}


def generate_dataset(seed: int, samples_per_class: int) -> list[tuple[str, int, list[InputEvent]]]:
    rng = random.Random(seed)
    dataset: list[tuple[str, int, list[InputEvent]]] = []
    for class_name in ALL_CLASSES:
        label = 1 if class_name in MACRO_CLASSES else 0
        gen_fn = GENERATORS[class_name]
        for _ in range(samples_per_class):
            dataset.append((class_name, label, gen_fn(rng)))
    return dataset


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def _normalize_events(events: Sequence[Any]) -> list[InputEvent]:
    if not events:
        return []
    subset = events[:MAX_ANALYSIS_EVENTS]
    normalized: list[InputEvent] = []
    for item in subset:
        if isinstance(item, InputEvent):
            t_ms, key, hold, x, y = item.t_ms, item.key, item.hold_ms, item.x, item.y
        elif isinstance(item, dict):
            t_ms = item.get("t_ms", item.get("timestamp_ms", 0.0))
            key = item.get("key", "UNKNOWN")
            hold = item.get("hold_ms", 0.0)
            x, y = item.get("x", 0.0), item.get("y", 0.0)
        else:
            t_ms, key, hold, x, y = item[0], item[1], item[2], item[3], item[4]
        normalized.append(
            InputEvent(_safe_float(t_ms), str(key), max(0.0, _safe_float(hold)), _safe_float(x), _safe_float(y))
        )
    return normalized


def _moments(values: Sequence[float]) -> tuple[float, float, float, float]:
    n = len(values)
    if n < 2:
        return 0.0, 0.0, 0.0, 0.0
    mean = sum(values) / n
    diffs = [v - mean for v in values]
    var = sum(d * d for d in diffs) / n
    std = math.sqrt(max(0.0, var))
    if std <= 1e-9:
        return mean, 0.0, 0.0, 0.0
    skew = sum((d / std) ** 3 for d in diffs) / n
    kurt = (sum((d / std) ** 4 for d in diffs) / n) - 3.0
    return mean, std, skew, kurt


def _lag_replay_similarity(keys: Sequence[str], ikis: Sequence[float], holds: Sequence[float]) -> float:
    n = len(ikis)
    if n < 6:
        return 0.0
    best = 0.0
    max_lag = min(14, n // 2)
    for lag in range(2, max_lag + 1):
        pairs = n - lag
        key_hits = sum(1 for i in range(pairs) if keys[i] == keys[i + lag]) / pairs
        if key_hits < 0.75:
            continue
        rel_iki = sum(abs(ikis[i] - ikis[i + lag]) / max(ikis[i], ikis[i + lag], 1.0) for i in range(pairs)) / pairs
        rel_hold = sum(abs(holds[i] - holds[i + lag]) / max(holds[i], holds[i + lag], 1.0) for i in range(pairs)) / pairs
        sim = key_hits * max(0.0, 1.0 - 4.0 * rel_iki) * max(0.0, 1.0 - 3.0 * rel_hold)
        if sim > best:
            best = sim
    return best


def _mouse_rigidity(events: Sequence[InputEvent]) -> float:
    if len(events) < 4:
        return 0.0
    angles: list[float] = []
    lengths: list[float] = []
    for i in range(1, len(events)):
        dx = events[i].x - events[i - 1].x
        dy = events[i].y - events[i - 1].y
        dist = math.hypot(dx, dy)
        lengths.append(dist)
        if dist > 1e-6:
            angles.append(math.atan2(dy, dx))
    if sum(lengths) / len(lengths) < 0.5 or len(angles) < 3:
        return 1.0
    turns = []
    for i in range(1, len(angles)):
        delta = (angles[i] - angles[i - 1] + math.pi) % math.tau - math.pi
        turns.append(abs(delta))
    mean_turn = sum(turns) / len(turns)
    return max(0.0, min(1.0, 1.0 - mean_turn / 0.35))


def extract_features(raw_events: Sequence[Any]) -> dict[str, float]:
    events = _normalize_events(raw_events)
    if len(events) < 3:
        return {
            "event_count": float(len(events)), "iki_cv": 0.0, "hold_cv": 0.0, "iki_skew": 0.0,
            "iki_kurt": 0.0, "replay_sim": 0.0, "mouse_rigidity": 0.0, "rollback_count": 0.0,
        }
    ikis: list[float] = []
    rollbacks = 0
    for i in range(1, len(events)):
        dt = events[i].t_ms - events[i - 1].t_ms
        if dt < 0.0:
            rollbacks += 1
            dt = 0.0
        ikis.append(dt)
    holds = [e.hold_ms for e in events]
    keys = [e.key for e in events]
    iki_mean, iki_std, iki_skew, iki_kurt = _moments(ikis)
    hold_mean, hold_std, _, _ = _moments(holds)
    iki_cv = iki_std / max(iki_mean, 1e-6) if iki_mean > 0.0 else 0.0
    hold_cv = hold_std / max(hold_mean, 1e-6) if hold_mean > 0.0 else 0.0
    return {
        "event_count": float(len(events)), "iki_cv": iki_cv, "hold_cv": hold_cv, "iki_skew": iki_skew,
        "iki_kurt": iki_kurt, "replay_sim": _lag_replay_similarity(keys, ikis, holds),
        "mouse_rigidity": _mouse_rigidity(events), "rollback_count": float(rollbacks),
    }


def score_sequence(raw_events: Sequence[Any]) -> float:
    feats = extract_features(raw_events)
    if feats["event_count"] < 3.0:
        return 0.0
    iki_reg = max(0.0, (0.16 - feats["iki_cv"]) / 0.16) * 32.0
    hold_reg = max(0.0, (0.15 - feats["hold_cv"]) / 0.15) * 28.0
    platy = max(0.0, (-0.35 - feats["iki_kurt"]) / 1.2) * 10.0
    low_skew = max(0.0, (0.20 - feats["iki_skew"]) / 0.40) * 6.0
    replay = feats["replay_sim"] * 52.0
    mouse = feats["mouse_rigidity"] * 18.0
    score = iki_reg + hold_reg + platy + low_skew + replay + mouse
    return round(score, 6) if math.isfinite(score) else 0.0


def compute_roc_and_auc(labels: Sequence[int], scores: Sequence[float]) -> tuple[list[dict[str, float]], float]:
    total_pos = sum(1 for y in labels if y == 1)
    total_neg = sum(1 for y in labels if y == 0)
    if total_pos == 0 or total_neg == 0 or len(labels) != len(scores):
        return [{"threshold": 0.0, "fpr": 0.0, "tpr": 0.0}, {"threshold": 0.0, "fpr": 1.0, "tpr": 1.0}], 0.5
    paired = sorted(zip(scores, labels), key=lambda item: item[0], reverse=True)
    points: list[dict[str, float]] = [{"threshold": paired[0][0] + 1e-6, "fpr": 0.0, "tpr": 0.0}]
    tp, fp, idx = 0, 0, 0
    n = len(paired)
    while idx < n:
        thr = paired[idx][0]
        while idx < n and paired[idx][0] == thr:
            if paired[idx][1] == 1:
                tp += 1
            else:
                fp += 1
            idx += 1
        points.append({"threshold": thr, "fpr": fp / total_neg, "tpr": tp / total_pos})
    auc = 0.0
    for i in range(1, len(points)):
        prev, curr = points[i - 1], points[i]
        auc += (curr["fpr"] - prev["fpr"]) * (prev["tpr"] + curr["tpr"]) * 0.5
    return points, max(0.0, min(1.0, auc))


def compute_confusion_matrix(labels: Sequence[int], scores: Sequence[float], threshold: float) -> dict[str, int]:
    counts = {(1, 1): 0, (0, 1): 0, (0, 0): 0, (1, 0): 0}
    for label, score in zip(labels, scores):
        pred = 1 if score >= threshold else 0
        counts[(1 if label == 1 else 0, pred)] += 1
    return {"tp": counts[(1, 1)], "fp": counts[(0, 1)], "tn": counts[(0, 0)], "fn": counts[(1, 0)]}


def calibrate_threshold(
    pro_human_scores: Sequence[float],
    all_human_scores: Sequence[float],
    macro_scores: Sequence[float],
    max_pro_fpr: float = 0.005,
) -> float:
    if not pro_human_scores or not macro_scores:
        return 0.0
    unique_scores = sorted(set(pro_human_scores) | set(all_human_scores) | set(macro_scores))
    candidates = [unique_scores[-1] + 1e-4]
    for i in range(len(unique_scores) - 1):
        candidates.append((unique_scores[i] + unique_scores[i + 1]) * 0.5)
    candidates.append(unique_scores[0] - 1e-4)
    best_key: tuple[float, float, float] | None = None
    best_thr = unique_scores[-1] + 1e-4
    n_pro, n_hum, n_mac = len(pro_human_scores), max(1, len(all_human_scores)), len(macro_scores)
    for thr in candidates:
        pro_fpr = sum(1 for s in pro_human_scores if s >= thr) / n_pro
        if pro_fpr > max_pro_fpr + 1e-12:
            continue
        macro_tpr = sum(1 for s in macro_scores if s >= thr) / n_mac
        hum_fpr = sum(1 for s in all_human_scores if s >= thr) / n_hum
        key = (macro_tpr, -hum_fpr, -thr)
        if best_key is None or key > best_key:
            best_key = key
            best_thr = thr
    return round(best_thr, 6)


def _summarize_roc(points: Sequence[dict[str, float]], max_points: int = 12) -> list[dict[str, float]]:
    if len(points) <= max_points:
        sampled = list(points)
    else:
        step = (len(points) - 1) / (max_points - 1)
        sampled = [points[round(i * step)] for i in range(max_points)]
    return [{"threshold": round(p["threshold"], 4), "fpr": round(p["fpr"], 6), "tpr": round(p["tpr"], 6)} for p in sampled]


def evaluate_strict_gate(report: dict[str, Any], max_pro_fpr: float) -> dict[str, Any]:
    per_class = report["per_class"]
    checks = {
        "overall_roc_auc_ge_0_99": report["overall_roc_auc"] >= 0.99,
        "pro_human_cancel_fpr_le_limit": per_class["pro_human_cancel"]["rate_pct"] <= max_pro_fpr * 100.0 + 1e-9,
        "fixed_ahk_macro_tpr_eq_100": per_class["fixed_ahk_macro"]["rate_pct"] == 100.0,
        "recorded_replay_macro_tpr_eq_100": per_class["recorded_replay_macro"]["rate_pct"] == 100.0,
        "uniform_jitter_hw_macro_10pct_tpr_ge_98": per_class["uniform_jitter_hw_macro_10pct"]["rate_pct"] >= 98.0,
    }
    return {"passed": all(checks.values()), "checks": checks}


def run_benchmark(seed: int = 20260191, samples_per_class: int = 200, max_pro_fpr: float = 0.005) -> dict[str, Any]:
    dataset = generate_dataset(seed, samples_per_class)
    by_class: dict[str, list[float]] = {name: [] for name in ALL_CLASSES}
    labels: list[int] = []
    scores: list[float] = []
    for class_name, label, events in dataset:
        score = score_sequence(events)
        by_class[class_name].append(score)
        labels.append(label)
        scores.append(score)
    all_human_scores = [s for c in HUMAN_CLASSES for s in by_class[c]]
    all_macro_scores = [s for c in MACRO_CLASSES for s in by_class[c]]
    threshold = calibrate_threshold(by_class["pro_human_cancel"], all_human_scores, all_macro_scores, max_pro_fpr)
    roc_points, auc = compute_roc_and_auc(labels, scores)
    cm = compute_confusion_matrix(labels, scores, threshold)
    per_class: dict[str, dict[str, Any]] = {}
    for class_name in ALL_CLASSES:
        cls_scores = by_class[class_name]
        flagged = sum(1 for s in cls_scores if s >= threshold)
        total = len(cls_scores)
        rate_pct = round((flagged / total) * 100.0, 4) if total else 0.0
        per_class[class_name] = {
            "label": "macro" if class_name in MACRO_CLASSES else "human",
            "metric": "tpr" if class_name in MACRO_CLASSES else "fpr",
            "total": total, "flagged": flagged, "rate_pct": rate_pct,
            "mean_score": round(sum(cls_scores) / total, 4) if total else 0.0,
        }
    report: dict[str, Any] = {
        "seed": seed, "samples_per_class": samples_per_class, "total_samples": len(dataset),
        "max_pro_fpr": max_pro_fpr, "calibrated_threshold": threshold, "overall_roc_auc": round(auc, 6),
        "confusion_matrix": cm, "per_class": per_class, "roc_summary": _summarize_roc(roc_points),
    }
    report["strict_gate"] = evaluate_strict_gate(report, max_pro_fpr)
    return report


def _format_text_report(report: dict[str, Any]) -> str:
    cm = report["confusion_matrix"]
    lines = [
        f"Input Macro Detector Benchmark (seed={report['seed']}, total={report['total_samples']})",
        f"Calibrated Threshold: {report['calibrated_threshold']} (max_pro_fpr={report['max_pro_fpr']})",
        f"Overall ROC-AUC: {report['overall_roc_auc']:.6f}",
        f"Confusion Matrix: TP={cm['tp']} FP={cm['fp']} TN={cm['tn']} FN={cm['fn']}",
    ]
    for name in ALL_CLASSES:
        entry = report["per_class"][name]
        lines.append(
            f"  - {name:30s} [{entry['metric'].upper()}] {entry['flagged']:3d}/{entry['total']:3d} "
            f"({entry['rate_pct']:6.2f}%) mean_score={entry['mean_score']:.2f}"
        )
    lines.append(f"Strict Gate Passed: {report['strict_gate']['passed']}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="5-class red/blue input macro detector benchmark.")
    parser.add_argument("--seed", type=int, default=20260191, help="Fixed RNG seed.")
    parser.add_argument("--samples-per-class", type=int, default=200, help="Sequences generated per class.")
    parser.add_argument("--max-pro-fpr", type=float, default=0.005, help="Upper bound on pro_human_cancel FPR.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit deterministic JSON report.")
    parser.add_argument("--strict-gate", action="store_true", help="Exit non-zero if acceptance gates fail.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = run_benchmark(seed=args.seed, samples_per_class=args.samples_per_class, max_pro_fpr=args.max_pro_fpr)
    print(json.dumps(report, indent=2, sort_keys=True) if args.as_json else _format_text_report(report))
    return 1 if (args.strict_gate and not report["strict_gate"]["passed"]) else 0


if __name__ == "__main__":
    sys.exit(main())
