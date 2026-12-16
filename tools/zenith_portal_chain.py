# 【模块职责】用二态瞬态与多个吸收出口预测传送预取顺序，既不遥移也不修改游戏状态。
# 【上游入口与下游输出】输入当前坐标、剩余血量、扇区已知出口及已发生的历史；输出有限时窗概率。
# 【线程模型与不变量】转移率单位为每秒，概率未到达部分单列；不使用下一个实际门作预测。
# 【安全修改指南（供人类与轻量 AI 阅读）】先跑 test_zenith_portal_chain.py。阈值为严格小于，改动转移结构需对照解析解。

from collections import Counter
from dataclasses import dataclass
import math

from zenith_preload_sdb import require


@dataclass(frozen=True)
class Door:
    gate: str
    target: str
    arrival: str
    x: float
    z: float


@dataclass(frozen=True)
class Forecast:
    triggered: bool
    waiting: float
    moving: float
    distribution: dict
    omitted_mass: float


def number(value, lower, upper):
    return type(value) in (int, float) and lower <= value <= upper and math.isfinite(value)


def evaluate(p_wait, p_walk, forward, return_rate, rates, horizon):
    # 统一化 P = I + Q / λ。候选门均为吸收态，转入门后不再回流。
    departure = math.fsum(rates)
    step = max(forward, return_rate + departure)
    mean = horizon * step
    require(0 < mean <= 64 and departure > 0, "unsafe Poisson scale")
    masses = [p_wait, p_walk] + [0.0] * len(rates)
    total = [0.0] * len(masses)
    weight = math.exp(-mean)
    for order in range(256):
        for i, mass in enumerate(masses):
            total[i] += weight * mass
        if order + 2 > mean:
            upper = weight * mean / (order + 1) / (1.0 - mean / (order + 2))
            if upper <= 1e-14:
                return total, upper
        advance, retreat = masses[0] * forward / step, masses[1] * return_rate / step
        for i, rate in enumerate(rates):
            masses[i + 2] += masses[1] * rate / step
        masses[0] = masses[0] - advance + retreat
        masses[1] = advance + masses[1] * max(0.0, 1.0 - (return_rate + departure) / step)
        weight *= mean / (order + 1)
    raise ArithmeticError("Poisson tail bound not met")


def estimate(distances, hp, seen, horizon):
    require(number(hp, 0, 1) and number(horizon, 0.01, 8), "bad horizon or HP fraction")
    require(len(distances) <= 64, "fanout cap")
    for gate, meters in distances.items():
        require(number(meters, 0, 4e7), "invalid entrance distance")
        require(type(seen[gate]) is int and 0 <= seen[gate] <= 1_000_000, "invalid prior")
    if not distances or (hp >= 0.25 and min(distances.values()) >= 18.0):
        return Forecast(False, 1.0, 0.0, {}, 0.0)
    # 先验参数用于排队，不是实测移速或战斗时长。只累加此前已确认到达的门。
    concentration = math.fsum(seen[g] + 0.5 for g in distances)
    rates = [(seen[g] + 0.5) / concentration / (0.25 + d / 6.0) for g, d in distances.items()]
    moving = float(min(distances.values()) < 18.0)
    state, bound = evaluate(1.0 - moving, moving, 1.0 / (0.25 + 4 * hp), hp, rates, horizon)
    require(min(state) >= -1e-14 and abs(math.fsum(state) - 1.0) < 1e-12, "probability drift")
    return Forecast(True, state[0], state[1], dict(zip(distances, state[2:], strict=True)), bound)


def predict(doors, position, hp, seen=None, horizon=3.0):
    x, z = position
    require(number(x, -1e7, 1e7) and number(z, -1e7, 1e7), "invalid horizontal coordinates")
    distances = {d.gate: math.hypot(d.x - x, d.z - z) for d in doors}
    require(len(doors) == len(distances), "duplicate gate")
    return estimate(distances, hp, Counter(seen), horizon)
