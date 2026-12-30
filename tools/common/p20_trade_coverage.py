"""【模块职责】区分真实模拟成交价与沿用旧价，揭示名义 CPI 被无成交高价品主导的情况。
【上游入口与下游输出】逐日三品类价格/成交笔数 → 覆盖份额及固定活跃子篮子的独立价格走势。
【线程模型与不变量】不修改订单、角色金币、价格或基期；没有全期成交子篮子就不生成指数。
【安全修改指南】仅统计每个交易日都有双边成交的类别；绝不能用部分篮子冒充完整原版经济。"""

import csv
from collections import Counter
from math import isfinite
from typing import NamedTuple
from .p20_market_supply import SupplyAudit


PRICE_HEADER = ("day", "price_1", "price_2", "price_3", "volume_1", "volume_2", "volume_3")


def write_prices(path, observations):
    with path.open("x", newline="", encoding="utf-8") as output:
        table = csv.writer(output)
        table.writerow(PRICE_HEADER)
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


def verify_ledger_evidence(rows, observed, books, weights, anchors, expected_days, actors):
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
        check_book_evidence(day, books[start:start + width], prices, volumes, anchors, actors)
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


def check_book_evidence(day, books, prices, volumes, anchors, actors):
    entries = zip(books, prices, volumes, anchors, strict=True)
    for commodity, (book, price, volume, anchor) in enumerate(entries, 1):
        if book.day != day or book.commodity != commodity or book.catalog_unit_gold != anchor:
            raise ValueError("经济账本订单簿的日期、品类或原报价不一致")
        check_book_summary(book, actors)
        if (book.outcome == "crossed") != bool(volume):
            raise ValueError("订单簿双边成交状态与实际成交量不一致")
        if volume > min(book.sellers, book.positive_bids):
            raise ValueError("实际成交量超过订单簿可用订单数")
        if volume:
            check_executable_mean(book, price, volume)


def check_executable_mean(book, price, volume):
    # Sorted matching always consumes the best ask and best bid first, at their integer midpoint.
    # Remaining fills are bounded by these quotes; the published average must represent whole gold.
    ask, bid = book.best_ask, book.best_bid
    first = (ask + bid) // 2
    minimum = first + (volume - 1) * ask
    maximum = first + (volume - 1) * bid
    if maximum >= 2 ** 53:
        raise ValueError("成交额超过浮点记录可独立核对的精确整数范围")
    amount = price * volume
    if not isfinite(amount):
        raise ValueError("成交额不是有限数值")
    total = round(amount)
    if not minimum <= total <= maximum or total / volume != price:
        raise ValueError("成交均价不可能由同日订单簿的整数成交组成")


def check_book_summary(book, actors):
    # Registered 24/500 actor markets allocate exactly one half to each side.
    buyers = actors // 2
    counts = (book.sellers, book.positive_bids, book.eligible_buyers, book.buyers_affording_lowest_ask)
    cash = (book.poorest_eligible_wallet, book.richest_eligible_wallet)
    if any(type(value) is not int or value < 0 for value in (*counts, *cash)):
        raise ValueError("订单簿人数、订单数或钱包无效")
    if (book.eligible_buyers != buyers or book.sellers > actors - buyers
            or book.positive_bids > buyers or book.buyers_affording_lowest_ask > buyers):
        raise ValueError("订单簿订单数量超出已登记参与人数")
    if cash[0] > cash[1]:
        raise ValueError("订单簿最小钱包与最大钱包顺序不一致")
    ask, bid = book.best_ask, book.best_bid
    for count, price in ((book.sellers, ask), (book.positive_bids, bid)):
        if (price is None) != (count == 0) or (price is not None and (type(price) is not int or price <= 0)):
            raise ValueError("订单簿订单数量与最优报价不一致")
    if bid is not None and bid > cash[1]:
        raise ValueError("订单簿最高买价超过可用钱包")
    if not affordable_count_matches(book, buyers):
        raise ValueError("订单簿可购买人数与钱包边界不一致")
    if book.outcome != match_outcome(ask, bid, book.buyers_affording_lowest_ask):
        raise ValueError("订单簿无成交原因与实际报价或钱包不一致")


def affordable_count_matches(book, buyers):
    ask = book.best_ask
    count = book.buyers_affording_lowest_ask
    if ask is None or book.richest_eligible_wallet < ask:
        return count == 0
    if book.poorest_eligible_wallet >= ask:
        return count == buyers
    return 0 < count < buyers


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

def csv_cells(values):
    return ["" if value is None else str(value) for value in values]


def verify_written_rows(path, header, expected):
    with path.open("r", newline="", encoding="utf-8") as stream:
        reader = csv.reader(stream)
        if next(reader, None) != list(header):
            raise ValueError(f"实际 {path.name} 列名错误")
        for row, wanted in zip(reader, expected, strict=True):
            if row != csv_cells(wanted):
                raise ValueError(f"实际 {path.name} 与已核对的日账本不一致")


def actor_values(reader, day, actor, previous, material):
    row = next(reader, None)
    if row is None or len(row) != 13:
        raise ValueError("实际角色 CSV 记录遗漏或字段数量错误")
    values = tuple(map(int, row))
    if list(map(str, values)) != row or values[:2] != (day, actor):
        raise ValueError("实际角色 CSV 日期、角色或整数格式错误")
    _, _, opening, quest, clear, resale, buy, repair, enhance, salvage, net, closing, units = values
    if min(opening, quest, clear, resale, buy, repair, enhance, salvage, closing, units) < 0:
        raise ValueError("实际角色 CSV 余额、金额或材料为负")
    if opening != previous or units < material:
        raise ValueError("实际角色 CSV 昨日余额或累计材料未衔接")
    if opening + quest + clear + resale - buy - repair - enhance - salvage + net != closing:
        raise ValueError("实际角色 CSV 不满足收支恒等式")
    return values


def verify_written_actors(path, header, daily_rows, starting_wallets, supply):
    wallets = list(starting_wallets)
    materials = [0] * len(wallets)
    with path.open("r", newline="", encoding="utf-8") as stream:
        reader = csv.reader(stream)
        if next(reader, None) != list(header):
            raise ValueError("实际角色 CSV 列名错误")
        for daily in daily_rows:
            verify_actor_day(reader, daily, wallets, materials, supply)
        if next(reader, None) is not None:
            raise ValueError("实际角色 CSV 含额外记录")


def verify_actor_day(reader, daily, wallets, materials, supply):
    sums = [0] * 9
    net_market = 0
    for actor, opening in enumerate(wallets):
        value = actor_values(reader, daily[0], actor, opening, materials[actor])
        supply.actor(value)
        net_market += value[10]
        wallets[actor], materials[actor] = value[11:]
        for index, amount in enumerate(value[2:10]):
            sums[index] += amount
        sums[-1] += value[11]
    if net_market != 0 or tuple(sums) != tuple(daily[1:10]) or sum(materials) != daily[-1]:
        raise ValueError("实际角色 CSV 的每日汇总与已核对日账本不一致")
    supply.finish_day(daily[0])


def verify_persisted_ledger(directory, daily_rows, observations, books, starting_wallets,
                            actor_header, daily_header, lots):
    verify_written_rows(directory / "daily.csv", daily_header, daily_rows)
    verify_written_rows(directory / "prices.csv", PRICE_HEADER, observations)
    verify_written_rows(directory / "order_books.csv", Book._fields, books)
    supply = SupplyAudit(lots, len(starting_wallets), books)
    verify_written_actors(directory / "actors.csv", actor_header, daily_rows, starting_wallets, supply)
    return {"first_365": supply.report(365), "full": supply.report(len(daily_rows))}
