#!/usr/bin/env python3
"""【模块职责】按 Java 53 位均匀数的实际比较边界计算强化石、费用和全链最坏连败的精确分布。
【上游入口与下游输出】输入 ZenithForgeRun 的 285 行原始档位表，输出独立理论界；不读取角色、物品或存档。
【线程模型与不变量】单进程只读表，概率全程使用整数或分数。所有换档只有成功路径，终点不能有遗漏质量。
【安全修改指南（供人类与轻量 AI 阅读）】这是独立均匀抽样模型，不代替 10 万条真实服务事务或网络回执。
"""
import argparse
import csv
from fractions import Fraction
import hashlib
import io
import json
import math
from pathlib import Path

WIDTH = 1 << 53
STATES = 19
RANKS = 15
POSITION = Fraction(99, 100)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def chance(raw):
    """Count integers k in [0, 2^53) satisfying k/2^53 < the parsed double."""
    p = float(raw)
    require(math.isfinite(p) and 0 < p <= 1, "invalid threshold")
    numerator, denominator = p.as_integer_ratio()
    count = (numerator * WIDTH + denominator - 1) // denominator
    return Fraction(count, WIDTH)


def parse(raw):
    rows = list(csv.reader(io.StringIO(raw.decode("ascii")), delimiter="\t"))
    require(len(rows) == RANKS * STATES, "wrong profile count")
    return [rank(rows[i * STATES: (i + 1) * STATES], i) for i in range(RANKS)]


def rank(rows, index):
    require(all(len(row) == 9 for row in rows), "malformed state")
    target = chance(rows[0][7])
    limit = int(rows[0][8])
    price = int(rows[0][6])
    require(0 < limit < STATES and 0 < price < 1_000_000, "invalid rank")
    require(target >= Fraction(1, 100), "target outside 15-rank audit range")
    rates = []
    for failures, row in enumerate(rows):
        require([int(row[0]), int(row[1])] == [index, failures], "wrong state order")
        require(row[6:] == rows[0][6:], "rank constants changed")
        rates.append(chance(row[2]))
        require(failures + 1 >= limit or rates[-1] < 1, "premature certainty")
        if failures + 1 >= limit:
            require(rates[-1] == 1, "failed hard cap")
    require(rates == sorted(rates), "decreasing success rate")
    return target, price, duration(rates[:limit])


def duration(rates):
    mass = {}
    pending = Fraction(1)
    for tries, p in enumerate(rates, start=1):
        require(isinstance(p, Fraction) and 0 < p <= 1, "incorrect rate")
        mass[tries] = pending * p
        pending -= mass[tries]
    require(not pending and sum(mass.values()) == 1, "unresolved draws")
    return mass


def combined(left, right):
    result = {}
    for old, weight in left.items():
        for tries, probability in right.items():
            key = old + tries
            result[key] = result.get(key, 0) + weight * probability
    require(sum(result.values()) == 1, "probability mass drift")
    return result


def quantile(weights, threshold=POSITION):
    running = 0
    for count, p in sorted(weights.items()):
        running += p
        if running >= threshold:
            return count
    raise ValueError("incomplete distribution")


def below(maximum, ranks, uncapped):
    """P(max failures over all ranks <= maximum). Each new rank resets the counter."""
    if maximum < 0:
        return Fraction(0)
    joint = Fraction(1)
    for target, _, distribution in ranks:
        if uncapped:
            joint *= 1 - (1 - target) ** (maximum + 1)
        else:
            joint *= sum(p for n, p in distribution.items() if n <= maximum + 1)
    return joint


def bracket(ranks, uncapped):
    lower = -1
    upper = 1
    while below(upper, ranks, uncapped) < POSITION:
        require(upper < 4096, "unbounded quantile search")
        upper *= 2
    while upper - lower > 1:
        middle = (upper + lower) // 2
        if below(middle, ranks, uncapped) < POSITION:
            lower = middle
        else:
            upper = middle
    left, right = below(lower, ranks, uncapped), below(upper, ranks, uncapped)
    require(left < POSITION <= right, "ambiguous crossing")
    return dict(p99=upper, cdf_predecessor=float(left), cdf_at_p99=float(right))


def totals(ranks):
    stones = {0: Fraction(1)}
    average_fee = 0
    max_fee = 0
    drift = 0
    for target, price, distribution in ranks:
        stones = combined(stones, distribution)
        mean = sum(count * p for count, p in distribution.items())
        drift = max(drift, abs(mean - 1 / target))
        average_fee += price * mean
        max_fee += price * max(distribution)
    mean_stones = sum(count * p for count, p in stones.items())
    require(drift <= Fraction(1, 10 ** 12), "mean target drift")
    return dict(mean_stones=float(mean_stones), p99_stones=quantile(stones), max_stones=max(stones),
                mean_fee=float(average_fee), max_fee=max_fee, max_rank_mean_error=float(drift))


def analyze(raw):
    ranks = parse(raw)
    pity = bracket(ranks, False)
    regular = bracket(ranks, True)
    require(regular["p99"] > 0, "no reference tail")
    fraction = 1 - Fraction(pity["p99"], regular["p99"])
    return dict(profile_sha256=hashlib.sha256(raw).hexdigest(), ranks=len(ranks), grid=WIDTH,
                scope="independent uniform mathematical model only", theoretical=True,
                measured_chains=0, hard_pity=pity, geometric=regular, costs=totals(ranks),
                relative_reduction=float(fraction), meets_mathematical_bound=fraction >= Fraction(3, 5))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profiles", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    require(args.profiles.is_file() and args.profiles.stat().st_size <= 131072, "expected a small profile table")
    result = analyze(args.profiles.read_bytes())
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(result, stream, sort_keys=True, indent=2)
        stream.write("\n")
    print(result)
    return int(not result["meets_mathematical_bound"])


if __name__ == "__main__":
    raise SystemExit(main())
