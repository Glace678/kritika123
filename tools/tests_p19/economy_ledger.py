# 【职责】复核独立合成市场的费用支付顺序与年度账本守恒。
# 【输入】完全自建的观测格点和奖金额；不用原作明表或玩家账户。
# 【输出】一年逐日验守恒和非负余额。CPI 可升可降，不用钳位伪造合格。
# 【边界】不能把这个输入的物价或结果称为原版 365 日门禁实测。
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.p18_economy_ledger import BASKET, reconcile, simulate, service_cost
from economy_inputs import check_all_inputs


class Chart(HTMLParser):
    def handle_starttag(self, tag, attributes):
        if tag == "polyline":
            self.points = [tuple(map(float, pair.split(","))) for pair in dict(attributes)["points"].split()]


def check_full_chart():
    from common.p18_economy_page import write_page

    native = dict(level=70, grade="LEGENDARY", step=7, common=100, equip=220, enhance=10)
    with TemporaryDirectory() as directory:
        for count in (365, 730):
            rows = [dict(day=i, quest=0, drops=1, vendor=0, fees=0, trades=0, closing=10, cpi=100 + i % 5)
                    for i in range(1, count + 1)]
            coverage = dict(all_three_traded_days=0, carried_price_days=count, no_trade_days=count)
            proof = dict(native=native, scenario="reference", outside_12pct_days=0, last=rows[-1],
                         observed_price_coverage=coverage)
            path = Path(directory) / f"{count}.html"
            write_page(path, proof, rows)
            html = path.read_text("utf8")
            chart = Chart()
            chart.feed(html)
            assert len(chart.points) == count and chart.points[0][0] == 20 and chart.points[-1][0] == 680
            assert f"第 {count} 日" in html and f"{count} 日合成市场" in html


def check_actor_count():
    check_all_inputs()
    balances = [10, 20]
    rows = [(0, 0, 0, 0), (0, 0, 0, 0)]
    for slot in range(4):
        for delta in (-1, 1):
            vectors = [balances[:], balances[:], rows[:], [0, 0]]
            vector = vectors[slot]
            if delta < 0:
                vector.pop()
            else:
                vector.append(vector[-1])
            try:
                reconcile(*vectors)
            except ValueError:
                continue
            raise AssertionError(f"accepted incomplete or extra actor vector {slot}: {delta}")


def check_economy_grid():
    from common.p18_economy_lab import FIELDS, GRADES, read_stock_grid

    from itertools import product

    grid = product(range(1, 151), GRADES, (0, 7, 15))
    measurements = "\t".join(map(str, range(len(FIELDS))))
    lines = [f"{level}\t{grade}\t{step}\t{measurements}" for level, grade, step in grid]
    assert len(read_stock_grid("\n".join(lines))) == 4500
    for malformed in ("", "1", "1\tLOW", lines[1] + "\t2"):
        try:
            read_stock_grid("\n".join([lines[0], malformed, *lines[2:]]))
        except ValueError as refused:
            assert "第 2 行列数不符" in str(refused), str(refused)
            continue
        raise AssertionError("truncated or extra native row was accepted")
    try:
        read_stock_grid("\n".join([*lines, lines[-1]]))
    except ValueError as refused:
        assert "重复" in str(refused)
        return
    raise AssertionError("an extra copy of a published grid point was silently accepted")


def check_economy_horizon():
    from common.p18_economy_lab import ledger_horizon

    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE daily(day INTEGER)")
        db.execute("INSERT INTO daily VALUES(730)")
        year = [{"day": day} for day in range(1, 731)]
        assert "旧库" in ledger_horizon(db, year)
        db.execute("CREATE TABLE study(id INTEGER PRIMARY KEY,horizon_days INTEGER)")
        db.execute("INSERT INTO study VALUES(1,730)")
        assert "登记" in ledger_horizon(db, year)
        for bad in (year[:365], year[:-1], year[:100] + year[101:] + [{"day":731}]):
            try:
                ledger_horizon(db, bad)
            except ValueError:
                continue
            raise AssertionError("incomplete or gapped annual book reported complete")


def check_saved_market(path, horizon, damage=None):
    from types import SimpleNamespace
    from common.p18_economy_lab import FIELDS, fill, view

    db_path, html = path / "authored-study.sqlite", path / "readout.html"
    values = {}
    for level, grade in BASKET:
        for step in (0, 7, 15):
            values[level, grade, step] = {key: level + step + 1 for key in FIELDS}
    rewards = [(f"owned-{number}", 50 + number) for number in range(6)]
    with closing(sqlite3.connect(db_path)) as db, db:
        fill(db, values, rewards, {"private-input": "authored"}, horizon)
        if damage:
            db.execute("UPDATE daily SET " + damage + " WHERE day=120 AND scenario='reference'")
    args = SimpleNamespace(database=db_path, level=70, grade="LEGENDARY", step=7, scenario="reference",
                           rule_group=None, html=html)
    if not damage:
        answer = view(args)
        cov = answer["observed_price_coverage"]
        goods = answer["observed_product_coverage"]["products"]
        assert sum(product["units"] for product in goods) > 0
        assert all(0 <= product["traded_days"] <= horizon for product in goods)
        assert cov["all_three_traded_days"] + cov["carried_price_days"] == horizon and html.is_file()
        assert f"均成交 {cov['all_three_traded_days']} 天" in html.read_text("utf8")
        return
    try:
        view(args)
    except ValueError:
        assert not html.exists()
        return
    raise AssertionError("published an inconsistent stored annual book: " + damage)


def check_price_carry():
    from common.p18_economy_lab import check_price_carry

    previous = (10, 20, 30)
    valid = [
        (3, 0, 0, previous), (2, 2, 40, previous),
        (2, 2, 45, (10, 22.5, 30)), (1, 3, 60, (11, 19, 30)),
        (0, 3, 65, (11, 21, 33)),
    ]
    invalid = [
        (3, 0, 0, (10, 21, 30)), (2, 2, 42, (11, 21, 30)),
        (2, 2, 40, (10, 21, 30)), (2, 2, 22, previous),
    ]
    for carry, trades, turnover, prices in valid:
        check_price_carry(dict(day=7, carry=carry, trades=trades, turnover=turnover), prices, previous)
    for carry, trades, turnover, prices in invalid:
        try:
            check_price_carry(dict(day=7, carry=carry, trades=trades, turnover=turnover), prices, previous)
        except ValueError:
            continue
        raise AssertionError("accepted an impossible carried price or one-good turnover")


def saved_market_cases():
    edits = ("closing=closing+1", "opening=opening+1,closing=closing+1", "cpi=cpi+0.125",
             "carry=4", "trades=0,turnover=17,carry=3")
    with TemporaryDirectory() as workspace:
        base = Path(workspace)
        for index, (horizon, damage) in enumerate([(365, None), (730, None), *((730, v) for v in edits)]):
            case = base / str(index)
            case.mkdir()
            check_saved_market(case, horizon, damage)


def check_actual_product_receipts():
    from common.p18_economy_lab import confirmed_product_coverage

    row = dict(day=1, trades=3, turnover=60, carry=1, price1=10, price2=20, price3=30)
    rows = [(1, 0, 0, 0), (1, 1, 3, 60), (1, 2, 0, 0)]
    with closing(sqlite3.connect(":memory:")) as db:
        assert confirmed_product_coverage(db, "own", [row])["products"] is None
        db.execute("CREATE TABLE daily_good(scenario,day,good,trades,turnover)")
        # A trade with yesterday's identical quote must count as observed.
        db.executemany("INSERT INTO daily_good VALUES('own',?,?,?,?)", rows)
        row["carry"] = 2
        goods = confirmed_product_coverage(db, "own", [row])["products"]
        assert [p["traded_days"] for p in goods] == [0, 1, 0]
        assert [p["turnover"] for p in goods] == [0, 60, 0]
        for edit in (
            "UPDATE daily_good SET turnover=57 WHERE good=1",
            "UPDATE daily_good SET trades=2,turnover=40 WHERE good=1",
            "DELETE FROM daily_good WHERE good=0",
            "INSERT INTO daily_good VALUES('own',2,0,0,0)",
        ):
            db.execute("SAVEPOINT authored")
            db.execute(edit)
            try:
                confirmed_product_coverage(db, "own", [row])
            except ValueError:
                db.execute("ROLLBACK TO authored")
                db.execute("RELEASE authored")
                continue
            raise AssertionError("inconsistent per-product evidence was published")


def product_carry_fixture(path, days):
    from common.p18_economy_lab import FIELDS, fill

    prices = (10, 20, 30)
    values = {(level, grade, step): {key: price for key in FIELDS}
              for (level, grade), price in zip(BASKET, prices, strict=True) for step in (0, 7, 15)}
    with closing(sqlite3.connect(path)) as db, db:
        fill(db, values, [(f"owned-{i}", 10) for i in range(6)], {"owned": "test"}, days)
        db.execute("""UPDATE daily SET trades=2,turnover=30,carry=1,price1=10,price2=20,price3=30,cpi=100
                      WHERE scenario='reference'""")
        for good, count, amount in ((0, 1, 10), (1, 1, 20), (2, 0, 0)):
            db.execute("UPDATE daily_good SET trades=?,turnover=? WHERE scenario='reference' AND good=?",
                       (count, amount, good))


def check_carried_price_by_product(days):
    from types import SimpleNamespace
    from common.p18_economy_lab import view

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        path, output = root / "authored.sqlite", root / "chart.html"
        product_carry_fixture(path, days)
        args = SimpleNamespace(database=path, level=70, grade="LEGENDARY", step=7,
                               scenario="reference", rule_group=None, html=output)
        clean = view(args)
        assert clean["last"]["cpi"] == 100 and output.is_file()
        output.unlink()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE daily SET price3=31,cpi=? WHERE scenario='reference' AND day=?",
                       (111 / 110 * 100, days))
        try:
            wrong = view(args)
        except ValueError as refused:
            assert "商品 2" in str(refused) and not output.exists()
            print(f"PRODUCT_CARRY {days}: two traded goods retained; untraded high-price edit refused")
            return
        raise AssertionError(f"published an untraded price change at day {days}: {wrong['last']['cpi']}")


def check_opening_cash(days):
    from types import SimpleNamespace
    from common.p18_economy_lab import view

    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "study.sqlite"
        output = Path(tmp) / "chart.html"
        product_carry_fixture(path, days)
        args = SimpleNamespace(database=path, level=70, grade="LEGENDARY", step=7,
                               scenario="reference", rule_group=None, html=output)
        clean = view(args)["opening_cash"]
        assert clean["actors"] == 24 and clean["registered"] == clean["first_day"] == 3_876_000
        assert "24 个合成人物" in output.read_text("utf8")
        output.unlink()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE daily SET opening=opening+53,closing=closing+53 WHERE scenario='reference'")
        try:
            view(args)
        except ValueError as refused:
            assert "期初总额" in str(refused) and not output.exists()
        else:
            raise AssertionError("a balanced but uniformly offset book was presented as reconciled")
        args.scenario = "drop_stress"
        assert view(args)["opening_cash"] == clean
        output.unlink()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DROP TABLE initial_wallet")
        args.scenario = "reference"
        legacy = view(args)["opening_cash"]
        assert legacy["actors"] is None and legacy["registered"] is None and legacy["first_day"] == 3_876_053
        assert "人数未登记" in output.read_text("utf8")


def check_opening_product_price(days, damage=True):
    from types import SimpleNamespace
    from common.p18_economy_lab import view

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        path, output = root / "authored.sqlite", root / "chart.html"
        product_carry_fixture(path, days)
        args = SimpleNamespace(database=path, level=70, grade="LEGENDARY", step=7,
                               scenario="reference", rule_group=None, html=output)
        with closing(sqlite3.connect(path)) as db, db:
            if damage:
                # The high item has no fill. Keeping the wrong price for the *entire* horizon and
                # recomputing its base leaves all adjacent-day/turnover/CPI checks consistent.
                db.execute("UPDATE daily SET price3=31 WHERE scenario='reference'")
            else:
                # A genuine opening fill is allowed to disagree with its static starting quote.
                db.execute("UPDATE daily SET trades=3,turnover=61,carry=0,price3=31 WHERE scenario='reference'")
                db.execute("UPDATE daily_good SET trades=1,turnover=31 WHERE good=2 AND scenario='reference'")
        if not damage:
            answer = view(args)
            assert answer["observed_product_coverage"]["products"][2]["traded_days"] == days and output.is_file()
            print(f"OPENING_TRADED {days}: real 31 bid, original 30, accepted")
            return
        try:
            view(args)
        except ValueError as refused:
            assert "第 1 日" in str(refused) and "商品 2" in str(refused) and not output.exists()
            print(f"OPENING_CARRY {days}: original 30, zero fills, all {days} rows at 31 refused, no chart")
            return
        raise AssertionError("published a wrong starting quote with zero recorded fills")


def check_participant_capacity(days, mode):
    from types import SimpleNamespace
    from common.p18_economy_lab import view

    with TemporaryDirectory() as tmp:
        path, chart = Path(tmp) / "owned.sqlite", Path(tmp) / "chart.html"
        product_carry_fixture(path, days)
        args = SimpleNamespace(database=path, level=70, grade="LEGENDARY", step=7,
                               scenario="reference", rule_group=None, html=chart)
        assert view(args)["opening_cash"]["actors"] == 24
        chart.unlink()
        with closing(sqlite3.connect(path)) as db, db:
            # Legitimate boundary: at most 12 buyers/sellers can fill one product.
            if mode == "aggregate":
                db.execute("DROP TABLE daily_good")
                db.execute("UPDATE daily SET trades=24,turnover=360 WHERE day=1 AND scenario='reference'")
            else:
                db.execute("UPDATE daily_good SET trades=12,turnover=120 WHERE day=1 AND good=0 AND scenario='reference'")
                db.execute("UPDATE daily SET trades=13,turnover=140 WHERE day=1 AND scenario='reference'")
        assert view(args)["opening_cash"]["actors"] == 24 and chart.is_file()
        chart.unlink()
        damage_participant_capacity(path, mode)
        try:
            view(args)
        except ValueError as refused:
            assert "参与人数" in str(refused) and not chart.exists(), str(refused)
        else:
            raise AssertionError("accepted impossible registered participant fill count: " + mode)
        # Old books without registered participants remain explicitly unknown, not assigned a guessed cap.
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DROP TABLE initial_wallet")
        assert view(args)["opening_cash"]["actors"] is None and chart.is_file()
        print(f"PARTICIPANT_CAP {days} {mode}: valid boundary, impossible known count refused, legacy unknown")


def damage_participant_capacity(path, mode):
    with closing(sqlite3.connect(path)) as db, db:
        if mode == "aggregate":
            db.execute("UPDATE daily SET trades=25,turnover=370 WHERE day=1 AND scenario='reference'")
        else:
            db.execute("UPDATE daily_good SET trades=13,turnover=130 WHERE day=1 AND good=0 AND scenario='reference'")
            db.execute("UPDATE daily SET trades=14,turnover=150 WHERE day=1 AND scenario='reference'")


def verify_single_study_revision():
    from types import SimpleNamespace
    from unittest.mock import patch
    from common import p18_economy_lab as lab

    with TemporaryDirectory() as directory, closing(sqlite3.connect(Path(directory) / "study.db")) as writer:
        path = Path(directory) / "study.db"
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        values = {(level, grade, step): {name: level + step + 1 for name in lab.FIELDS}
                  for level, grade in BASKET for step in (0, 7, 15)}
        lab.fill(writer, values, [(f"owned-{i}", 50 + i) for i in range(6)], {"owned": "fixture"}, 365)
        writer.execute("CREATE TABLE rule(group_id TEXT, ordinal INTEGER, generation INTEGER)")
        writer.execute("INSERT INTO rule VALUES('owned',7,1)")
        quote = "UPDATE native SET common=? WHERE level=70 AND grade='LEGENDARY' AND step=7"
        writer.execute(quote, (111,))
        writer.commit()
        original_coverage = lab.confirmed_product_coverage

        def finish_coverage(*arguments):
            coverage = original_coverage(*arguments)
            writer.execute(quote, (222,))
            writer.execute("UPDATE rule SET generation=2")
            writer.commit()
            return coverage

        args = SimpleNamespace(database=path, level=70, grade="LEGENDARY", step=7, scenario="reference",
                               rule_group="owned", rule_ordinal=7, html=None)
        with patch.object(lab, "confirmed_product_coverage", finish_coverage):
            earlier = lab.view(args)
        later = lab.view(args)
        observed = [(report["native"]["common"], report["base_rule"]["generation"])
                    for report in (earlier, later)]
        assert observed == [(111, 1), (222, 2)], f"mixed two committed study revisions: {observed}"


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--participant-cap":
        check_participant_capacity(int(sys.argv[2]), sys.argv[3])
        return
    if sys.argv[1:] == ["--grid"]:
        check_economy_grid()
        print("STOCK_GRID legal 4500, four malformed rows rejected and duplicate refused")
        return
    if len(sys.argv) == 3 and sys.argv[1] in ("--opening-carry", "--opening-fill"):
        check_opening_product_price(int(sys.argv[2]), sys.argv[1] == "--opening-carry")
        return
    if sys.argv[1:] == ["--product-carry"]:
        for days in (365, 730):
            check_carried_price_by_product(days)
        return
    from common.p18_economy_ledger import basket_cost
    prices = (113.112, 21_791.412, 2_000_000)
    assert basket_cost(prices) == basket_cost(tuple(map(float, prices)))
    verify_single_study_revision()
    for days in (365, 730):
        check_opening_cash(days)
        check_opening_product_price(days)
        check_opening_product_price(days, False)
        check_carried_price_by_product(days)
        for mode in ("per-good", "aggregate"):
            check_participant_capacity(days, mode)
    check_price_carry()
    check_actual_product_receipts()
    saved_market_cases()
    check_economy_grid()
    check_economy_horizon()
    check_actor_count()
    check_full_chart()
    row = {"enhance": 90.3, "dismantle": 17.2}
    assert [service_cost(x, row, 0, 35) for x in (0, 17, 18, 90, 91, 108, 109)] == [
        0, 0, 18, 18, 91, 91, 109
    ]
    values = {
        (level, grade, step): {**row, "common": 100 + level, "equip": 2 * level, "monster": level}
        for level, grade in BASKET for step in (0, 7, 15)
    }
    rewards = [220 + 10 * i for i in range(6)]
    for payout in (1, 4):
        rows = simulate(values, rewards, payout)
        assert len(rows) == 365
        for day, start, award, drop, vendor, fees, trades, turnover, end, cpi, *_ in rows:
            assert start + award + drop + vendor - fees == end and min(trades, turnover, end) >= 0
            assert cpi > 0
    print("Independent service settlement + 730 synthetic daily ledgers: PASS")


if __name__ == "__main__":
    main()
