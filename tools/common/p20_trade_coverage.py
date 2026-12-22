"""【模块职责】区分真实模拟成交价与沿用旧价，揭示名义 CPI 被无成交高价品主导的情况。
【上游入口与下游输出】逐日三品类价格/成交笔数 → 覆盖份额及固定活跃子篮子的独立价格走势。
【线程模型与不变量】不修改订单、角色金币、价格或基期；没有全期成交子篮子就不生成指数。
【安全修改指南】仅统计每个交易日都有双边成交的类别；绝不能用部分篮子冒充完整原版经济。"""

import csv


def write_prices(path, observations):
    with path.open("x", newline="", encoding="utf-8") as output:
        table = csv.writer(output)
        table.writerow(("day", "price_1", "price_2", "price_3", "volume_1", "volume_2", "volume_3"))
        table.writerows(observations)


def coverage(observations, weights):
    width = len(weights)
    active = [i for i in range(width) if all(row[1 + width + i] > 0 for row in observations)]
    base = observations[0][1 : 1 + width]
    full_cost = sum(p * w for p, w in zip(base, weights, strict=True))
    active_cost = sum(base[i] * weights[i] for i in active)
    result = {
        "every_day_traded_goods": [i + 1 for i in active],
        "day_one_value_share_with_daily_trades": active_cost / full_cost,
        "subbasket_low": None,
        "subbasket_high": None,
        "subbasket_outside_12pct_days": None,
    }
    if active:
        index = [100 * sum(row[1 + i] * weights[i] for i in active) / active_cost
                 for row in observations]
        result.update(subbasket_low=min(index), subbasket_high=max(index),
                      subbasket_outside_12pct_days=sum(not 88 <= value <= 112 for value in index))
    return result
