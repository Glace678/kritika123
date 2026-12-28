"""【模块职责】区分真实模拟成交价与沿用旧价，揭示名义 CPI 被无成交高价品主导的情况。
【上游入口与下游输出】逐日三品类价格/成交笔数 → 覆盖份额及固定活跃子篮子的独立价格走势。
【线程模型与不变量】不修改订单、角色金币、价格或基期；没有全期成交子篮子就不生成指数。
【安全修改指南】仅统计每个交易日都有双边成交的类别；绝不能用部分篮子冒充完整原版经济。"""

import csv
from collections import Counter
from math import isfinite
from typing import NamedTuple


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

class Book(NamedTuple):
    day: int
    commodity: int
    catalog_unit_gold: float
    sellers: int
    positive_bids: int
    eligible_buyers: int
    poorest_eligible_wallet: int
    richest_eligible_wallet: int
    buyers_affording_lowest_ask: int
    best_ask: int | None
    best_bid: int | None
    outcome: str


def match_outcome(ask, bid, affordable):
    if ask is None:
        return "no_sellers"
    if not affordable:
        return "wallets_below_lowest_ask"
    if bid is None:
        return "no_positive_bid"
    if bid < ask:
        return "bids_below_lowest_ask"
    return "crossed"


def observe_book(day, good, catalog, sells, buys, wallets):
    """Observe the exact sorted book already matched by trade(), before any money changes."""
    buyers = wallets[(day + good) % 2::2]
    ask = sells[0][0] if sells else None
    bid = buys[0][0] if buys else None
    affordable = sum(money >= ask for money in buyers) if ask is not None else 0
    state = match_outcome(ask, bid, affordable)
    return Book(day, good + 1, catalog, len(sells), len(buys), len(buyers),
                min(buyers, default=0), max(buyers, default=0), affordable, ask, bid, state)


def verify_ledger_evidence(rows, observed, books, weights, anchors, expected_days):
    """Before publication, the three observed tables must describe the same complete ledger."""
    days, width = len(rows), len(weights)
    if days != expected_days or len(observed) != days or len(books) != days * width:
        raise ValueError("经济账本缺少完整的日线、价格或订单簿")
    previous, base = anchors, None
    for day, (daily, obs) in enumerate(zip(rows, observed, strict=True), 1):
        prices = obs[1:1 + width]
        volumes = obs[1 + width:]
        check_daily_evidence(day, daily, obs, prices, volumes, width, previous)
        cost = sum(w * p for w, p in zip(weights, prices, strict=True))
        if base is None:
            base = cost
        if daily[10] != 100 * cost / base:
            raise ValueError("经济账本 CPI 与同日实际价格不一致")
        start = (day - 1) * width
        check_book_evidence(day, books[start:start + width], volumes, anchors)
        previous = prices


def check_daily_evidence(day, daily, obs, prices, volumes, width, previous):
    if daily[0] != day or obs[0] != day or len(prices) != width or len(volumes) != width:
        raise ValueError("经济账本日线顺序或品类数不一致")
    if any(not isfinite(price) or price <= 0 for price in prices):
        raise ValueError("经济账本出现无效成交价格")
    if any(type(volume) is not int or volume < 0 for volume in volumes):
        raise ValueError("经济账本出现无效成交量")
    if tuple(daily[13:13 + width]) != tuple(volumes):
        raise ValueError("经济账本同日分品类成交量不一致")
    if daily[11] != sum(volumes) or daily[12] != sum(not n for n in volumes):
        raise ValueError("经济账本成交总数或沿用价数量不一致")
    for price, volume, prior in zip(prices, volumes, previous, strict=True):
        if not volume and price != prior:
            raise ValueError("无成交品类不得改变上一次参考价格")


def check_book_evidence(day, books, volumes, anchors):
    for commodity, (book, volume, anchor) in enumerate(zip(books, volumes, anchors, strict=True), 1):
        if book.day != day or book.commodity != commodity or book.catalog_unit_gold != anchor:
            raise ValueError("经济账本订单簿的日期、品类或原报价不一致")
        if (book.outcome == "crossed") != bool(volume):
            raise ValueError("订单簿双边成交状态与实际成交量不一致")
        if volume > min(book.sellers, book.positive_bids):
            raise ValueError("实际成交量超过订单簿可用订单数")


def write_books(path, books):
    with path.open("x", newline="", encoding="utf-8") as output:
        writer = csv.writer(output)
        writer.writerow(Book._fields)
        writer.writerows(books)


def book_coverage(books):
    result = []
    for good in sorted({row.commodity for row in books}):
        rows = [row for row in books if row.commodity == good]
        asks = [row.best_ask for row in rows if row.best_ask is not None]
        bids = [row.best_bid for row in rows if row.best_bid is not None]
        result.append(dict(
            commodity=good, days=len(rows), outcomes=dict(Counter(row.outcome for row in rows)),
            sellers_min=min(row.sellers for row in rows), sellers_max=max(row.sellers for row in rows),
            minimum_asking_price=min(asks, default=None), maximum_bid=max(bids, default=None),
            eligible_wallet_min=min(row.poorest_eligible_wallet for row in rows),
            eligible_wallet_max=max(row.richest_eligible_wallet for row in rows),
            days_any_wallet_could_meet_ask=sum(row.buyers_affording_lowest_ask > 0 for row in rows),
        ))
    return result
