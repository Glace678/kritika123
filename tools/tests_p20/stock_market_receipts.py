"""【模块职责】核对实际合成市场发布前的现金、成交与订单簿持久回执。
【上游入口与下游输出】原 stock_market 注册回归使用独立临时目录，故障应拒绝发布。
【线程模型与不变量】不改变真实市场参数；仅对已写合成CSV的指定字段注入错误。
【安全修改指南】保留原7类CSV与7类完整市场证据测试。"""

import csv
import json
from types import SimpleNamespace
from unittest.mock import patch
from common.p20_stock_market import command_run, write_rows


def corrupt_persisted_table(directory, issue):
    table, action = issue.split(":")
    path = directory / (table + ".csv")
    with path.open("r", newline="", encoding="utf-8") as source:
        rows = list(csv.reader(source))
    mutate_table_rows(rows, action)
    with path.open("w", newline="", encoding="utf-8") as output:
        csv.writer(output).writerows(rows)


def mutate_table_rows(rows, action):
    if action == "missing":
        rows.pop(25)
        return
    if action == "repeat":
        rows.insert(2, rows[1])
        return
    if action == "balance":
        rows[1][11] = str(int(rows[1][11]) + 1)
        return
    if action == "balanced":
        for row_index, column in ((1, 3), (1, 11), (25, 2)):
            row = rows[row_index]
            row[column] = str(int(row[column]) + 1)
        return
    if action == "header":
        rows[0][1] = "wrong"
        return
    if action == "value":
        rows[1][1] = "9999999"
        return
    raise AssertionError("unknown persisted table fault")


PERSISTED_FAULTS = (
    "actors:missing", "actors:repeat", "actors:balance", "actors:balanced",
    "daily:header", "prices:value", "order_books:missing",
)


def reject_persisted_table_fault(root, inputs, issue, fixture):
    inputs.write_text(json.dumps(fixture()))
    output = root / issue.replace(":", "-")
    def broken(directory, cfg, days, actors):
        evidence = write_rows(directory, cfg, days, actors)
        corrupt_persisted_table(directory, issue)
        return evidence
    with patch("common.p20_stock_market.write_rows", broken):
        try:
            command_run(SimpleNamespace(inputs=inputs, output=output, days=365))
        except ValueError:
            assert not output.exists()
            return
    raise AssertionError(f"published inconsistent persisted CSV: {issue}")


def mismatched_market_evidence(rows, observed, books, issue):
    match issue:
        case "missing-book":
            books.pop(4)
        case "duplicate-book":
            books[4] = books[3]
        case "wrong-volume":
            changed = list(observed[3])
            changed[4] += 1
            observed[3] = tuple(changed)
        case "wrong-cpi":
            changed = list(rows[2])
            changed[10] += 0.01
            rows[2] = tuple(changed)
        case "carried-price":
            change_carried_price(rows, observed)
        case "truncated-year":
            assert len(rows) == len(observed) == 730 and len(books) == 2190
            return rows[:365], observed[:365], books[:1095]
        case "wrong-book-outcome":
            assert observed[0][-1] == 0
            books[2] = books[2]._replace(outcome="crossed")
        case _:
            raise ValueError(issue)
    return rows, observed, books


def change_carried_price(rows, observed):
    # The expensive third commodity has no trade. Even an internally consistent fake CPI
    # cannot transform a carried quote into an observed market price.
    assert observed[1][-1] == 0
    changed = list(observed[1])
    changed[3] += 1
    observed[1] = tuple(changed)
    base = sum(w * p for w, p in zip((4, 2, 1), observed[0][1:4]))
    cost = sum(w * p for w, p in zip((4, 2, 1), observed[1][1:4]))
    daily = list(rows[1])
    daily[10] = 100 * cost / base
    rows[1] = tuple(daily)


def refuse_inconsistent_market_evidence(root, inputs, issue):
    target = root / issue

    def incomplete(*args):
        return mismatched_market_evidence(*write_rows(*args), issue)

    with patch("common.p20_stock_market.write_rows", incomplete):
        reject_market_evidence(inputs, target, issue, 730 if issue == "truncated-year" else 365)


def reject_market_evidence(inputs, target, issue, days):
    try:
        command_run(SimpleNamespace(inputs=inputs, output=target, days=days))
    except ValueError as error:
        assert str(error) and not target.exists()
        return
    raise AssertionError(f"published inconsistent market evidence: {issue}")
