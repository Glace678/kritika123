"""【模块职责】核对真实市场CSV中的逐角色NPC购销与供给量。
【上游入口与下游输出】既有 stock_market 回归调用新临时合成账本；核对公开报告。
【线程模型与不变量】故障只改待发布私有CSV，保留现金与每日总分录；不得发布残账。
【安全修改指南】不得改变真实报价、规则或历年种子；零价售出只验证保守区间。"""

import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from common.p20_stock_market import DAILY_HEADER, command_run, write_rows


def actor_rows(path):
    with path.open("r", newline="", encoding="utf-8") as stream:
        table = list(csv.reader(stream))
    return table[0], [list(map(int, row)) for row in table[1:]]


def transposition(rows, kind):
    amount_column = 6 if kind == "purchase" else 5
    modulo = 4 if kind == "purchase" else 13
    for start in range(0, len(rows), 24):
        if transpose_day(rows[start:start + 24], amount_column, modulo):
            return
    raise AssertionError("no ordinary balanced posting pair")


def transpose_day(day, amount_column, modulo):
    purchase = amount_column == 6
    for source in day:
        amount = source[amount_column]
        if not amount or (not purchase and source[8] < amount):
            continue
        target = next((row for row in day if row[amount_column] == 0
                       and (not purchase or row[8] >= amount) and sum(row[:2]) % modulo), None)
        if target is None:
            continue
        source[amount_column] = 0
        target[amount_column] = amount
        adjustment = amount if purchase else -amount
        source[8] += adjustment
        target[8] -= adjustment
        return True
    return False


def corrupt_actor_table(directory, kind):
    path = directory / "actors.csv"
    header, rows = actor_rows(path)
    transposition(rows, kind)
    write_table(path, header, rows)


def write_table(path, header, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)


def corrupt_empty_supply(directory, books):
    # This deliberately expensive synthetic good begins with exactly three per actor,
    # never receives any NPC purchase and has exhausted the ordinary vendor resale stock.
    index = (200 - 1) * 3 + 2
    book = books[index]
    assert (book.day, book.commodity, book.outcome, book.sellers) == (200, 3, "no_sellers", 0)
    assert book.richest_eligible_wallet < 1_000_000_000
    books[index] = book._replace(sellers=1, best_ask=1_000_000_000,
                                 buyers_affording_lowest_ask=0, outcome="wallets_below_lowest_ask")
    path = directory / "order_books.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(book._fields)
        writer.writerows(books)


def refuse_supply_fault(fixture, root, mode):
    cfg = fixture()
    if mode == "purchase":
        cfg["weapons"][0]["upgrade_fee"] = 1000
    source = root / (mode + ".json")
    source.write_text(json.dumps(cfg), encoding="utf-8")
    target = root / mode

    def corrupted(directory, values, days, actors):
        rows, observed, books = write_rows(directory, values, days, actors)
        if mode in ("purchase", "resale"):
            corrupt_actor_table(directory, mode)
        else:
            corrupt_empty_supply(directory, books)
        return rows, observed, books

    with patch("common.p20_stock_market.write_rows", corrupted):
        try:
            command_run(SimpleNamespace(inputs=source, output=target, days=365))
        except ValueError as failure:
            assert ("NPC" in str(failure) or "库存供给" in str(failure)) and not target.exists(), str(failure)
            print("MARKET_SUPPLY", mode, "rejected before publication")
            return
    raise AssertionError("balanced but impossible supply evidence was published: " + mode)


def corrupt_source_income(rows, mode):
    for start in range(0, len(rows), 24):
        group = rows[start:start + 24]
        if mode == "quest-source":
            source, target = group[:2]
            amount = source[3]
            if not amount or target[4] < amount:
                continue
            source[3] -= amount
            source[4] += amount
            target[3] += amount
            target[4] -= amount
            return
        source = next((row for row in group if row[4] and row[8]), None)
        if source is not None:
            target = next(row for row in group if row is not source)
            source[4] -= 1
            source[8] -= 1
            target[4] += 1
            target[8] += 1
            return
    raise AssertionError("No compatible source receipt transposition")


def omit_required_purchase(directory, actors, daily):
    row = next(row for row in actors if row[6])
    amount = row[6]
    row[6] = 0
    row[7] += amount
    index = row[0] - 1
    summary = list(daily[index])
    summary[5] -= amount
    summary[6] += amount
    daily[index] = tuple(summary)
    write_table(directory / "daily.csv", DAILY_HEADER, daily)


def corrupt_source_table(directory, rows, mode):
    path = directory / "actors.csv"
    header, actors = actor_rows(path)
    if mode == "required-buy":
        omit_required_purchase(directory, actors, rows)
    else:
        corrupt_source_income(actors, mode)
    write_table(path, header, actors)


def refuse_source_fault(fixture, root, mode):
    source = root / (mode + ".json")
    source.write_text(json.dumps(fixture()), encoding="utf-8")
    target = root / mode

    def corrupted(directory, values, days, actors):
        rows, observed, books = write_rows(directory, values, days, actors)
        corrupt_source_table(directory, rows, mode)
        return rows, observed, books

    with patch("common.p20_stock_market.write_rows", corrupted):
        try:
            command_run(SimpleNamespace(inputs=source, output=target, days=365))
        except ValueError as failure:
            assert ("原始任务" in str(failure) or "NPC购入" in str(failure)), str(failure)
            assert not target.exists()
            print("MARKET_SOURCE", mode, "rejected before publication")
            return
    raise AssertionError("balanced but wrong original income or required purchase was published: " + mode)


def alter_service_rows(actors, rows, mode):
    if mode == "materials":
        first = next(row for row in actors if row[12])
        for row in actors:
            if row[1] == first[1] and row[0] >= first[0]:
                row[12] += 1
                summary = list(rows[row[0] - 1])
                summary[-1] += 1
                rows[row[0] - 1] = tuple(summary)
    else:
        column = {"repair": 7, "enhance": 8, "salvage": 9}[mode]
        other = 7 + ((column - 7 + 1) % 3)
        row = next(row for row in actors if row[column])
        row[column] -= 1
        row[other] += 1
        summary = list(rows[row[0] - 1])
        summary[column - 1] -= 1
        summary[other - 1] += 1
        rows[row[0] - 1] = tuple(summary)


def corrupt_service_fees(directory, rows, mode):
    path = directory / "actors.csv"
    header, actors = actor_rows(path)
    alter_service_rows(actors, rows, mode)
    write_table(path, header, actors)
    write_table(directory / "daily.csv", DAILY_HEADER, rows)


def refuse_service_fault(fixture, root, mode):
    source = root / ("service-" + mode + ".json")
    source.write_text(json.dumps(fixture()), encoding="utf-8")
    target = root / ("service-" + mode)

    def corrupted(directory, cfg, days, actors):
        rows, observed, books = write_rows(directory, cfg, days, actors)
        corrupt_service_fees(directory, rows, mode)
        return rows, observed, books

    with patch("common.p20_stock_market.write_rows", corrupted):
        try:
            command_run(SimpleNamespace(inputs=source, output=target, days=365))
        except ValueError as failure:
            assert "装备费用或分解材料" in str(failure) and not target.exists()
            print("MARKET_SERVICE", mode, "rejected before publication")
            return
    raise AssertionError("balanced but incorrect equipment service or material receipt published: " + mode)


def verify_normal_supply(fixture, root, zero_vendor=False):
    cfg = fixture()
    tag = "zero-vendor" if zero_vendor else "finite-vendor"
    if zero_vendor:
        cfg["shop_lots"][2]["vendor"] = 0
    source = root / (tag + ".json")
    source.write_text(json.dumps(cfg), encoding="utf-8")
    args = SimpleNamespace(inputs=source, output=root / tag, days=365)
    result = command_run(args)
    supply = result["stock_supply"]
    assert supply["first_365"] == supply["full"]
    high = supply["full"]["goods"][2]
    assert high["initial_units"] == 72 and high["purchased_units"] == 0
    if zero_vendor:
        assert high["paid_vendor_resold_units"] == 0
        assert high["closing_units_lower"] == 0 and high["closing_units_upper"] == 72
        assert high["unresolved_zero_value_resale_opportunities"] > 0
    else:
        assert high["paid_vendor_resold_units"] == 72
        assert high["closing_units_lower"] == high["closing_units_upper"] == 0
        assert high["days_definitely_zero"] > 0 and high["no_sellers_days_with_zero_stock"] > 0
    return high


def run(fixture):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for mode in ("purchase", "resale", "oversold-book"):
            refuse_supply_fault(fixture, root, mode)
        for mode in ("quest-source", "clear-source", "required-buy"):
            refuse_source_fault(fixture, root, mode)
        for mode in ("repair", "enhance", "salvage", "materials"):
            refuse_service_fault(fixture, root, mode)
        results = [verify_normal_supply(fixture, root, flag) for flag in (False, True)]
    print("MARKET_SUPPLY ordinary exact and unresolved inventory ranges", json.dumps(results))
    return results
