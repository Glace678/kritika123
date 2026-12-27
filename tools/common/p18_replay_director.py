"""【模块职责】分析本工程匿名回放的已观测承伤、造成伤害、技能段与姿态，生成复盘时间轴。
【上下游】已核对的 KD2 读取器；向自由镜头、POV、自动导演和导出工具提供同一份观测。
【不变量】没有伤害归因就不报告 DPS；未知韧性、技能与原声节拍不拿零或猜测来代替。
【修改指南】打击标记属于受击者，不把被打写成输出。红点回看最多退三秒，永远夹在档案起点。
"""

from fractions import Fraction
from .p18_replay_reader import UNKNOWN


def aggregate(n):
    return {"out": [0] * n, "out_frames": [0] * n, "toughness": [None] * n}


def mark(i, t, row, critical_known):
    flags = row[9]
    incoming = row[8] if row[8] != UNKNOWN else None
    outgoing = row[10] if row[10] != UNKNOWN else None
    critical = bool(flags & 8) if critical_known and flags != UNKNOWN else None
    tension = max(incoming or 0, outgoing or 0) + int(bool(critical)) * 40
    if incoming and incoming > 0 and row[5] != UNKNOWN:
        tension += max(0, 30 - row[5])
    return {
        "tick": i,
        "track": t,
        "received": incoming,
        "dealt": outgoing,
        "strength": tension,
        "critical": critical,
    }


def skill_change(ledger, active, i, t, v):
    prev = active[t]
    if prev is not None and prev[0] == v:
        return
    if prev is not None:
        ledger["skill_count"] += 1
        if len(ledger["skills"]) < 8000:
            ledger["skills"].append([t, prev[0], prev[1], i])
    active[t] = (v, i) if v not in (UNKNOWN, 0) else None


def save_mark(ledger, m, rate):
    ledger["mark_count"] += 1
    if len(ledger["marks"]) < 8000:
        ledger["marks"].append(m)
    slot = m["tick"] // (2 * rate)
    old = ledger["buckets"].get(slot)
    if old is None or old["strength"] < m["strength"]:
        ledger["buckets"][slot] = m


def sample_actor(i, t, row, bin, ledger, active, rate):
    if row[10] != UNKNOWN:
        bin["out"][t] += row[10]
        bin["out_frames"][t] += 1
    if row[7] != UNKNOWN:
        bin["toughness"][t] = row[7]
    if row[8] > 0 or row[10] > 0:
        save_mark(ledger, mark(i, t, row, ledger["critical_known"]), rate)
    skill_change(ledger, active, i, t, row[4])


def analyse(r):
    n = r.actors
    seconds = []
    if r.frames / r.rate > 7200:
        raise ValueError("use frame lookup for archives over two hours")
    ledger = {"marks": [], "skills": [], "buckets": {}, "mark_count": 0, "skill_count": 0}
    ledger["critical_known"] = r.source == "controlled_fixture"
    active = [None] * n
    for i in range(r.frames):
        if i % r.rate == 0:
            seconds.append(aggregate(n))
        for t, row in enumerate(r.frame(i)):
            sample_actor(i, t, row, seconds[-1], ledger, active, r.rate)
    for t in range(n):
        skill_change(ledger, active, r.frames, t, UNKNOWN)
    dps = []
    for i, b in enumerate(seconds):
        frames = min(r.rate, r.frames - i * r.rate)
        observed_time = frames / r.rate
        ds = [
            round(value / observed_time, 3) if known == frames else None
            for value, known in zip(b["out"], b["out_frames"])
        ]
        dps.append({"second": i, "dps": ds, "toughness": b["toughness"]})
    peaks = []
    for m in sorted(ledger["buckets"].values(), key=lambda v: (-v["strength"], v["tick"], v["track"])):
        if all(abs(m["tick"] - p["tick"]) >= r.rate * 2 for p in peaks):
            peaks.append(m)
        if len(peaks) == 12:
            break
    return {
        "seconds": dps,
        "skill_spans": ledger["skills"],
        "skill_spans_total": ledger["skill_count"],
        "damage_markers": ledger["marks"],
        "damage_markers_total": ledger["mark_count"],
        "peak_marks": sorted(peaks, key=lambda x: x["tick"]),
        "critical_observed": r.source == "controlled_fixture",
        "observed_damage_dealt": any(any(b["out_frames"]) for b in seconds),
        "note": "Source-limited telemetry; no original model, music beat or hidden combat fields.",
    }


def focus(analysis, tick, rate, default=0):
    candidates = [m for m in analysis["peak_marks"] if abs(tick - m["tick"]) <= rate * 2]
    if not candidates:
        return default
    return max(candidates, key=lambda m: m["strength"] / (1 + abs(m["tick"] - tick) / rate))["track"]


def shot(analysis, rate, total, seconds):
    peaks = analysis["peak_marks"]
    pick = (
        max(peaks, key=lambda m: m["strength"])
        if peaks
        else {"tick": total // 2, "track": 0, "strength": 0}
    )
    length = Fraction(str(seconds))
    latest = Fraction(total, rate) - length
    peak_start = Fraction(pick["tick"], rate) - length * 9 / 20
    start = max(0, min(latest, peak_start))
    return start, pick
