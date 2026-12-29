# 【模块职责】用自建报价独立核对每个合成角色两年的余额、材料及无成交品类披露。
# 【上游入口与下游输出】调用正式 CLI 的同一账本函数，独立解析 CSV 而不是复制模拟器。
# 【线程模型与不变量】只在新临时目录运行；不打开任何商业表、真实角色或物品。
# 【安全修改指南】对比两档期限前缀，不得为了 CPI 合格而改动无成交品类的收盘口径。
import csv
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.p20_stock_market import command_run, daily_postings, write_rows
from common.p20_trade_coverage import coverage, observe_book


def fixture():
    weapon = dict(
        max_durability=100,
        repair_rate=2,
        equip_price=90,
        upgrade_fee=30,
        salvage_fee=9,
        clear_gold=[15, 25],
        recipes=[dict(probability=1, outputs=[["fixture", 2, 4]])],
    )
    lots = [dict(item=f"sample_{index}", gold=price, stack=1, vendor=1,
                 bind_type="NONE", item_definition_xml=["Item/fixture.xml"])
            for index, price in enumerate((100, 150, 1_000_000_000))]
    return dict(
        format="p20-static-market-v2",
        weapons=[weapon],
        shop_lots=lots,
        wear_per_hit=0.01,
        quest_rewards=[10, 12, 14, 16, 18, 20],
    )


def verify(path):
    previous, net, collected = {}, {}, {}
    with path.open() as stream:
        for text in csv.DictReader(stream):
            row = {key: int(value) for key, value in text.items()}
            actor, day = row["actor"], row["day"]
            assert row["opening"] == previous.get(actor, 160_000 + 1000 * (actor % 4))
            earned = row["quest"] + row["clear"] + row["resale"] + row["net_market"]
            fees = sum(row[x] for x in ("purchase", "repair", "enhance", "salvage"))
            assert row["closing"] == row["opening"] + earned - fees and row["closing"] >= 0
            previous[actor] = row["closing"]
            net[day] = net.get(day, 0) + row["net_market"]
            collected[actor] = row["material_units"]
    assert len(previous) == 24 and len(net) == 730 and not any(net.values())
    assert set(collected.values()) == {9}


def verify_coverage():
    # First good trades every day; the much dearer good is always only a carried reference.
    rows = [(1, 10, 100, 1, 0), (2, 13, 100, 2, 0), (3, 8, 100, 1, 0)]
    result = coverage(rows, (2, 3))
    assert result["every_day_traded_goods"] == [1]
    assert result["day_one_value_share_with_daily_trades"] == 20 / 320
    assert (result["subbasket_low"], result["subbasket_high"]) == (80, 130)
    assert result["subbasket_outside_12pct_days"] == 2
    missing = coverage([(1, 10, 100, 1, 0), (2, 10, 100, 0, 1)], (2, 3))
    assert missing["every_day_traded_goods"] == []
    assert missing["subbasket_low"] is None and missing["subbasket_outside_12pct_days"] is None


def invalid_shop_quote(condition):
    case = fixture()
    first = case["shop_lots"][0]
    if condition == "legacy":
        case["format"] = "p20-static-market-v1"
    elif condition == "unconfirmed":
        del first["item_definition_xml"]
    elif condition == "duplicate":
        case["shop_lots"][1]["item"] = first["item"]
    else:
        first["bind_type"] = condition
    return case


def reject_unverified_trades(root, inputs):
    for condition in ("legacy", "BIND_ON_PICKUP", "unconfirmed", "duplicate"):
        inputs.write_text(json.dumps(invalid_shop_quote(condition)))
        output = root / condition
        try:
            command_run(SimpleNamespace(inputs=inputs, output=output, days=365))
        except ValueError as failure:
            assert str(failure) and not output.exists()
        else:
            raise AssertionError(f"unverified or duplicate tradable good was accepted: {condition}")


def refuse_invalid_market_amounts(root, inputs, field, value):
    case = fixture()
    case["shop_lots"][0][field] = value
    inputs.write_text(json.dumps(case))
    output = root / f"invalid-{field}-{value}"
    try:
        command_run(SimpleNamespace(inputs=inputs, output=output, days=365))
    except ValueError as failure:
        assert field in str(failure) and not output.exists()
        return
    raise AssertionError(f"invalid quote published a ledger: {field}={value}")


def service_quote_case(field, value):
    data = fixture()
    weapon = data["weapons"][0]
    if field == "material_units":
        weapon["recipes"][0]["outputs"][0][1:] = value
    elif field == "probability":
        weapon["recipes"][0]["probability"] = value
    elif field == "wear_per_hit":
        data[field] = value
    elif field == "quest_rewards":
        data[field][0] = value
    else:
        weapon[field] = value
    return data


def reject_unfunded_service_quotes(root, inputs):
    cases = (("upgrade_fee", -30), ("salvage_fee", -9), ("equip_price", -60), ("repair_rate", -2),
             ("material_units", [-5, -3]), ("clear_gold", [50, 10]), ("wear_per_hit", -0.1),
             ("probability", 1.2), ("quest_rewards", -5), ("max_durability", 0))
    for field, value in cases:
        inputs.write_text(json.dumps(service_quote_case(field, value)))
        out = root / f"rejected-{field}"
        try:
            command_run(SimpleNamespace(inputs=inputs, output=out, days=365))
        except ValueError as failure:
            assert field in str(failure) and not out.exists()
        else:
            raise AssertionError(f"invalid service quote published a ledger: {field}")


def reject_probability_mass(root, inputs):
    for index, chances in enumerate(([0.999999], [0.8, 0.8], [])):
        case = fixture()
        case["weapons"][0]["recipes"] = [
            dict(probability=chance, outputs=[["fixture", 2, 4]]) for chance in chances
        ]
        inputs.write_text(json.dumps(case))
        output = root / f"bad-mass-{index}"
        try:
            command_run(SimpleNamespace(inputs=inputs, output=output, days=365))
        except ValueError as failure:
            assert "probability" in str(failure) and not output.exists()
        else:
            raise AssertionError("incomplete or overfull recipe probability mass published a ledger")


def refuse_incomplete_summary(root, inputs):
    output = root / "summary-failure"
    with patch("common.p20_stock_market.report", side_effect=ValueError("incomplete summary")):
        try:
            command_run(SimpleNamespace(inputs=inputs, output=output, days=365))
        except ValueError as failure:
            assert str(failure) == "incomplete summary"
        else:
            raise AssertionError("summary error was hidden")
    assert not output.exists(), "a rejected summary still published a ledger"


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


def reject_persisted_table_fault(root, inputs, issue):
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


def verify_order_books():
    # day 2, first good: seats 0 and 2 can buy. An expensive seller's cash isn't buyer demand.
    money = [11, 1000, 9, 800]
    sales = [(12, 1), (13, 3)]
    assert observe_book(2, 0, 10, [], [(9, 2)], money).outcome == "no_sellers"
    short = observe_book(2, 0, 10, sales, [(11, 0), (9, 2)], money)
    assert (short.eligible_buyers, short.richest_eligible_wallet) == (2, 11)
    assert short.outcome == "wallets_below_lowest_ask"
    money[0] = 30
    gap = observe_book(2, 0, 10, sales, [(10, 0)], money)
    assert gap.outcome == "bids_below_lowest_ask" and gap.buyers_affording_lowest_ask == 1
    assert observe_book(2, 0, 10, sales, [], money).outcome == "no_positive_bid"
    assert observe_book(2, 0, 10, sales, [(12, 0)], money).outcome == "crossed"


def refuse_inconsistent_actor_report(root, inputs, issue):
    """模拟生成器遗漏一位角色或只改了 CSV 明细；失败不得发布残账本。"""
    output = root / issue

    def incomplete(state, day):
        result = daily_postings(state, day)
        if day != 2:
            return result
        details = result[0]
        if issue == "missing-actor":
            details.pop()
        else:
            *unchanged, salvage = details[-1]
            details[-1] = (*unchanged, salvage + 1)
        return result

    with patch("common.p20_stock_market.daily_postings", incomplete):
        try:
            command_run(SimpleNamespace(inputs=inputs, output=output, days=365))
        except ValueError:
            assert not output.exists()
            return
    raise AssertionError(f"published inconsistent actor report: {issue}")


def refuse_partial_publication(root, inputs):
    """Inject ordinary disk failures; no old or partial set may become the public ledger."""
    output = root / "cannot-publish"
    rename, replace = Path.rename, Path.replace

    def fail_publish(method):
        def run(path, target):
            if path.name in ("daily.csv", "ledger"):
                raise OSError("injected final publish failure")
            return method(path, target)
        return run

    with patch.object(Path, "rename", fail_publish(rename)), patch.object(Path, "replace", fail_publish(replace)):
        try:
            command_run(SimpleNamespace(inputs=inputs, output=output, days=365))
        except OSError as error:
            assert "injected final publish failure" in str(error)
        else:
            raise AssertionError("an incomplete ledger was accepted")
    assert not output.exists(), "partial published ledger survived the failed final move"
    output.mkdir()
    sentinel = output / "owned.txt"
    sentinel.write_text("leave this untouched")
    try:
        command_run(SimpleNamespace(inputs=inputs, output=output, days=365))
    except ValueError:
        assert tuple(output.iterdir()) == (sentinel,) and sentinel.read_text() == "leave this untouched"
    else:
        raise AssertionError("the existing destination was incorrectly replaced")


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


def refuse_short_market(root, inputs):
    target = root / "short-market"
    try:
        command_run(SimpleNamespace(inputs=inputs, output=target, days=12))
    except ValueError as failure:
        assert "365" in str(failure) and not target.exists()
        return
    raise AssertionError("published incomplete annual market evidence")


def main():
    verify_coverage()
    verify_order_books()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        inputs = root / "data.json"
        reject_unverified_trades(root, inputs)
        for field, value in (("vendor", -1), ("vendor", True), ("gold", -90), ("gold", 0), ("stack", -2)):
            refuse_invalid_market_amounts(root, inputs, field, value)
        inputs.write_text(json.dumps(fixture()))
        reject_unfunded_service_quotes(root, inputs)
        reject_probability_mass(root, inputs)
        inputs.write_text(json.dumps(fixture()))
        refuse_incomplete_summary(root, inputs)
        for issue in ("missing-actor", "incorrect-actor-salvage"):
            refuse_inconsistent_actor_report(root, inputs, issue)
        refuse_partial_publication(root, inputs)
        for issue in PERSISTED_FAULTS:
            reject_persisted_table_fault(root, inputs, issue)
        for issue in ("missing-book", "duplicate-book", "wrong-volume", "wrong-cpi",
                      "carried-price", "wrong-book-outcome", "truncated-year"):
            refuse_inconsistent_market_evidence(root, inputs, issue)
        refuse_short_market(root, inputs)
        for days in (365, 730):
            result = command_run(SimpleNamespace(inputs=inputs, output=root / str(days), days=days))
            assert result["full"]["days_with_trade_per_commodity"][-1] == 0
        for name in ("actors.csv", "daily.csv", "prices.csv", "order_books.csv"):
            assert (root / "730" / name).read_bytes().startswith((root / "365" / name).read_bytes())
        verify(root / "730" / "actors.csv")
        stress = command_run(SimpleNamespace(inputs=inputs, output=root / "large", days=365, actors=500))
        assert stress["full"]["actors"] == 500 and stress["full"]["actor_days"] == 182500
        with (root / "large/actors.csv").open() as stream:
            assert sum(1 for _ in stream) == 182501
    print("Stock-ledger 17,520 synthetic actor-days, replay prefix and untraded good: PASS")


def persisted_fault_command(issue):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        reject_persisted_table_fault(root, root / "inputs.json", issue)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--persisted-table-fault":
        persisted_fault_command(sys.argv[2])
        raise SystemExit(0)
    main()
