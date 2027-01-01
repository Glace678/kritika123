"""【模块职责】核对普通 1.5.93 原版公式报价并建立离线经济实验库。
【上游入口与下游输出】economy-bake 读登记公式和任务；economy-lab 查新建的独立 SQLite。
【线程模型与不变量】单写事务，绝不覆写目标或写入游戏存档；只读查询不改市场。
【安全修改指南】改变现金流水先对比逐人账本和基线；禁止改动原 Lua 或把合成 CPI 当实服物价。"""

import csv
import hashlib
import io
import json
import math
import os
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

from .p18_economy_ledger import BASKET, WEIGHTS, basket_cost, initial_wallets, simulate

BASE = Path(__file__).resolve().parent
FILES = (
    "PriceTable",
    "GetPrice",
    "GetDisassembleFee",
    "Enhance",
    "GetPartyExp",
    "HowMuchGold",
    "GetBackAttackDamageRate",
    "GetCriticalDamageRate",
)
QUEST_SHA = "d517e5aeceb218a14835cc1dc20c60c5a83c480e14e23421bb09ee5de358ad0a"
APP = 0x50314543
FIELDS = (
    "common",
    "equip",
    "dismantle",
    "enhance",
    "light",
    "catalyst",
    "party_xp",
    "monster",
    "back_rate",
    "critical_rate",
)
GRADES = "LOW MIDDLE HIGH RARE RARE1 RARE2 RARE3 LEGENDARY MYTH HEAVEN".split()
NATIVE_SCHEMA = (
    "level INTEGER, grade TEXT, step INTEGER,"
    + ",".join(k + " REAL" for k in FIELDS)
    + ", PRIMARY KEY(level,grade,step)"
)
DAILY_SCHEMA = (
    "scenario TEXT, day INTEGER, opening INTEGER, quest INTEGER, drops INTEGER, "
    "vendor INTEGER, fees INTEGER, trades INTEGER, turnover INTEGER, closing INTEGER, "
    "cpi REAL, price1 REAL, price2 REAL, price3 REAL, carry INTEGER, PRIMARY KEY(scenario,day)"
)


def digest(path):
    with Path(path).open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def checked_sources(root, quests):
    pins = json.loads((BASE.parent / "formula-source-sha256.json").read_text())
    paths = {k + ".lua": root / (k + ".lua") for k in FILES}
    actual = {name: digest(path) for name, path in paths.items()}
    changed = [name for name, fingerprint in actual.items() if fingerprint != pins[name]]
    quest_bytes = Path(quests).read_bytes()
    if hashlib.sha256(quest_bytes).hexdigest() != QUEST_SHA:
        changed.append("Quest.xml")
    if changed:
        raise ValueError("下列输入不是本版本登记原件，未执行：" + "、".join(changed))
    return {**actual, "Quest.xml": QUEST_SHA}, quest_bytes


def stock_values(root, lua):
    result = subprocess.run(
        [str(lua), str(BASE / "p18_stock_economy.lua"), str(root)],
        capture_output=True,
        text=True,
        timeout=8,
        check=False,
    )
    if result.returncode:
        raise ValueError("独立 Lua 采样失败：" + result.stderr[-360:])
    return read_stock_grid(result.stdout)


def read_stock_grid(text):
    values = {}
    for ordinal, row in enumerate(csv.reader(io.StringIO(text), delimiter="\t"), 1):
        if len(row) != 3 + len(FIELDS):
            raise ValueError(f"原版采样第 {ordinal} 行列数不符")
        level, grade, step = int(row[0]), row[1], int(row[2])
        numeric = tuple(map(float, row[3:]))
        if not all(map(math.isfinite, numeric)) or len(numeric) != len(FIELDS):
            raise ValueError("原版采样返回非法列")
        key = level, grade, step
        if key in values:
            raise ValueError("原版采样格点重复")
        values[key] = dict(zip(FIELDS, numeric, strict=True))
    expected = {(n, g, e) for n in range(1, 151) for g in GRADES for e in (0, 7, 15)}
    if values.keys() != expected:
        raise ValueError("原版采样格点不完整")
    return values


def quest_rewards(verified_bytes):
    from lxml import etree

    doc = etree.fromstring(
        verified_bytes,
        etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True),
    )
    nodes = doc.xpath("/allm/Quests/item/CompleteReward/Gold")
    return [
        (g.getparent().getparent().find("Id").get("value"), int(g.get("value")))
        for g in nodes
    ]


def fill(db, values, rewards, sources, days=365):
    db.executescript(
        f"PRAGMA application_id={APP};CREATE TABLE native({NATIVE_SCHEMA});"
        f"CREATE TABLE daily({DAILY_SCHEMA});CREATE TABLE source(name TEXT PRIMARY KEY, sha256 TEXT);"
        "CREATE TABLE daily_good(scenario TEXT, day INTEGER, good INTEGER, trades INTEGER, turnover INTEGER,"
        "PRIMARY KEY(scenario,day,good));"
        "CREATE TABLE initial_wallet(actor INTEGER PRIMARY KEY CHECK(actor>=0), gold INTEGER NOT NULL"
        " CHECK(typeof(gold)='integer' AND gold>=0));"
        "CREATE TABLE quest_gold(ordinal INTEGER PRIMARY KEY,id TEXT UNIQUE,gold INTEGER);"
        "CREATE TABLE study(id INTEGER PRIMARY KEY CHECK(id=1), horizon_days INTEGER NOT NULL);"
    )
    db.execute("INSERT INTO study VALUES(1,?)", (days,))
    db.executemany("INSERT INTO initial_wallet(actor,gold) VALUES(?,?)", enumerate(initial_wallets()))
    db.executemany("INSERT INTO source VALUES(?,?)", sources.items())
    db.executemany(
        "INSERT INTO quest_gold VALUES(?,?,?)",
        [(i, *x) for i, x in enumerate(rewards, 1)],
    )
    db.executemany(
        "INSERT INTO native VALUES(" + ",".join("?" * 13) + ")",
        ((*key, *(row[field] for field in FIELDS)) for key, row in values.items()),
    )
    for scenario, multiplier in (("reference", 1), ("drop_stress", 4)):
        save_scenario(db, scenario, values, [gold for _, gold in rewards], multiplier, days)


def save_scenario(db, scenario, values, rewards, multiplier, days):
    goods = []

    def record(day, good, trades, turnover):
        goods.append((scenario, day, good, trades, turnover))

    ledger = simulate(values, rewards, multiplier, days=days, on_fills=record)
    db.executemany(
        "INSERT INTO daily VALUES(" + ",".join("?" * 15) + ")",
        ((scenario, *row) for row in ledger),
    )
    db.executemany("INSERT INTO daily_good VALUES(?,?,?,?,?)", goods)


def bake(a):
    if a.output.exists():
        raise ValueError("输出已存在，不覆盖")
    sources, quest_bytes = checked_sources(a.formulas, a.quests)
    values = stock_values(a.formulas, a.lua)
    rewards = quest_rewards(quest_bytes)
    del quest_bytes
    extra_rules = {}
    with tempfile.TemporaryDirectory(
        dir=a.output.parent, prefix=".p18-economy-"
    ) as tmp:
        fresh = Path(tmp) / "study.sqlite"
        with closing(sqlite3.connect(fresh)) as db, db:
            fill(db, values, rewards, sources, a.days)
            if a.rules:
                from .p18_enhance_rules import populate

                extra_rules = populate(db, a.rules)
        os.link(fresh, a.output)
    return {
        "native_rows": len(values),
        "functions": 9,
        "native_columns": 10,
        "quest_entries": len(rewards),
        "enhancement_registration": extra_rules,
        "scenarios": 2,
        "simulated_days_each": a.days,
        "database_sha256": digest(a.output),
        "scope": "只读原版普通公式；不是真实玩家经济、实际账号、原版 RNG 或 18 项全通过",
    }


def open_db(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        if db.execute("PRAGMA application_id").fetchone()[0] != APP:
            raise ValueError("只读独立 P18 经济实验库")
        return db
    except (sqlite3.Error, ValueError):
        db.close()
        raise


def ledger_horizon(db, days):
    """Confirm every day before displaying a full-year result or exporting a chart."""
    registered = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='study'").fetchone()
    if registered:
        row = db.execute("SELECT horizon_days FROM study WHERE id=1").fetchone()
        expected = row[0] if row else None
        basis = "登记的模拟天数"
    else:
        expected = db.execute("SELECT max(day) FROM daily").fetchone()[0]
        basis = "旧库未登记天数，按已存最长情景推定"
    if expected not in (365, 730) or len(days) != expected:
        raise ValueError("经济账本缺日或天数不符，不生成整年结果")
    if any(row["day"] != ordinal for ordinal, row in enumerate(days, 1)):
        raise ValueError("经济账本日期不连续，不生成整年结果")
    return basis


def recorded_prices(row):
    prices = (row["price1"], row["price2"], row["price3"])
    if not all(isinstance(price, (int, float)) and math.isfinite(price) and price > 0 for price in prices):
        raise ValueError(f"第 {row['day']} 日的篮子含无效报价")
    return prices


def check_price_carry(row, prices, previous):
    # The book records a count, not product IDs. Unchanged prices may also have traded.
    traded_goods = len(prices) - row["carry"]
    changed = [] if previous is None else [i for i, price in enumerate(prices) if price != previous[i]]
    if len(changed) > traded_goods:
        raise ValueError(f"第 {row['day']} 日的沿用报价与前日不符")
    if traded_goods == 1:
        average = row["turnover"] / row["trades"]
        possible = changed or range(len(prices))
        if all(prices[i] != average for i in possible):
            raise ValueError(f"第 {row['day']} 日唯一成交品类的均价与成交金额不符")


def check_daily_book(row, yesterday, basket, basis):
    day = row["day"]
    fields = ("opening", "quest", "drops", "vendor", "fees", "closing", "trades", "turnover", "carry")
    if any(type(row[key]) is not int or row[key] < 0 for key in fields):
        raise ValueError(f"第 {day} 日含无效现金或成交计数")
    opening, closing = row["opening"], row["closing"]
    if opening != yesterday or opening + row["quest"] + row["drops"] + row["vendor"] - row["fees"] != closing:
        raise ValueError(f"第 {day} 日现金守恒或相邻日衔接失败")
    trades, amount, carried = row["trades"], row["turnover"], row["carry"]
    if carried > len(WEIGHTS) or not (len(WEIGHTS) - carried <= trades <= amount):
        raise ValueError(f"第 {day} 日成交件数与篮子覆盖不符")
    if (trades == 0) != (carried == len(WEIGHTS)) or (trades == 0) != (amount == 0):
        raise ValueError(f"第 {day} 日无成交状态与成交金额不符")
    if row["cpi"] != basket / basis * 100:
        raise ValueError(f"第 {day} 日存储 CPI 与固定权重篮值不一致")


def opening_cash_record(db, first):
    """Verify the synthetic source wallets once; legacy files have neither an amount nor a participant count."""
    exists = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='initial_wallet'").fetchone()
    if not exists:
        return {"actors": None, "registered": None, "first_day": first, "basis": "旧库未登记初始钱包，只验证账内衔接"}
    actors, start, end, valid, total = db.execute(
        "SELECT count(*),min(actor),max(actor),min(typeof(gold)='integer' AND gold>=0),sum(gold) FROM initial_wallet"
    ).fetchone()
    if not actors or start != 0 or end != actors - 1 or valid != 1:
        raise ValueError("登记的合成钱包序号或期初数额无效")
    if first != total:
        raise ValueError("第 1 日现金与登记的合成钱包期初总额不符")
    return {"actors": actors, "registered": total, "first_day": first, "basis": "逐个合成初始钱包，不是真实玩家余额"}


def opening_prices(db):
    """A product with no first-day fill carries the registered step-zero quote, not an arbitrary first price."""
    prices = []
    for level, grade in BASKET:
        row = db.execute("SELECT common FROM native WHERE level=? AND grade=? AND step=0", (level, grade)).fetchone()
        if row is None or not isinstance(row[0], (int, float)) or not math.isfinite(row[0]):
            raise ValueError(f"经济账本缺少有效期初报价：{level}/{grade}")
        prices.append(max(1, row[0]))  # Same minimum as the simulator's initial quote.
    return tuple(prices)


def checked_coverage(days, opening=None, actors=None):
    """Verify the published daily aggregates, not an invented per-actor history or a market-price target."""
    basis = basket_cost(recorded_prices(days[0]))
    previous = opening
    yesterday = days[0]["opening"]
    fully_observed = no_trade = 0
    for row in days:
        prices = recorded_prices(row)
        check_daily_book(row, yesterday, basket_cost(prices), basis)
        active_goods = len(prices) - row["carry"]
        # Each synthetic actor can fill at most one side of one trade per product and day.
        if actors is not None and row["trades"] > active_goods * (actors // 2):
            raise ValueError(f"第 {row['day']} 日成交数量超出已登记参与人数")
        check_price_carry(row, prices, previous)
        previous = prices
        yesterday = row["closing"]
        fully_observed += row["carry"] == 0
        no_trade += row["trades"] == 0
    return {"all_three_traded_days": fully_observed, "carried_price_days": len(days) - fully_observed,
            "no_trade_days": no_trade}


def confirmed_product_coverage(db, scenario, days, opening=None, actors=None):
    """Only actual fills identify a product; an unchanged price is not a missing trade."""
    registered = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='daily_good'").fetchone()
    if not registered:
        return {"basis": "旧库没有逐品成交分录，不推定单品覆盖", "products": None}
    entries = iter(db.execute(
        "SELECT day,good,trades,turnover FROM daily_good WHERE scenario=? ORDER BY day,good", (scenario,)
    ))
    products = [
        {"level": level, "grade": grade, "traded_days": 0, "units": 0, "turnover": 0}
        for level, grade in BASKET
    ]
    previous = opening
    for row in days:
        prices = recorded_prices(row)
        reconcile_products(entries, row, products, prices, previous, actors)
        previous = prices
    if next(entries, None) is not None:
        raise ValueError("逐品成交分录多出日期或商品")
    return {"basis": "逐品实际撮合分录，与每日成交总表及报价交叉核对", "products": products}


def reconcile_products(entries, row, products, prices, previous, actors=None):
    units = amount = carried = 0
    for good, price in enumerate(prices):
        entry = next(entries, None)
        if entry is None or tuple(entry[:2]) != (row["day"], good):
            raise ValueError("逐品成交分录缺日、缺商品或次序不符")
        count, turnover = entry[2:]
        if type(count) is not int or type(turnover) is not int or not 0 <= count <= turnover:
            raise ValueError("逐品成交数量或金额无效")
        if actors is not None and count > actors // 2:
            raise ValueError(f"第 {row['day']} 日商品 {good} 成交数量超出已登记参与人数")
        if (count == 0) != (turnover == 0) or (count and turnover / count != price):
            raise ValueError("逐品成交金额不支持账面均价")
        if not count and previous is not None and price != previous[good]:
            raise ValueError(f"第 {row['day']} 日无成交的商品 {good} 更改了沿用价")
        product = products[good]
        product["traded_days"] += count > 0
        product["units"] += count
        product["turnover"] += turnover
        units += count
        amount += turnover
        carried += count == 0
    if (units, amount, carried) != (row["trades"], row["turnover"], row["carry"]):
        raise ValueError("逐品成交与当日总数、金额或沿用数量不符")


def read_study(db, a):
    row = db.execute(
        "SELECT * FROM native WHERE level=? AND grade=? AND step=?",
        (a.level, a.grade, a.step),
    ).fetchone()
    if row is None:
        raise ValueError("没有对应等级/品级/强化的实测格点")
    days = [
        dict(x)
        for x in db.execute(
            "SELECT * FROM daily WHERE scenario=? ORDER BY day", (a.scenario,)
        )
    ]
    horizon_basis = ledger_horizon(db, days)
    opening = opening_prices(db)
    cash = opening_cash_record(db, days[0]["opening"])
    actors = cash["actors"]
    result = {
        "native": dict(row),
        "day_count_basis": horizon_basis,
        "opening_cash": cash,
        "observed_price_coverage": checked_coverage(days, opening, actors),
        "observed_product_coverage": confirmed_product_coverage(db, a.scenario, days, opening, actors),
        "scenario": a.scenario,
        "days": len(days),
        "cpi_low": min(x["cpi"] for x in days),
        "cpi_high": max(x["cpi"] for x in days),
        "outside_12pct_days": sum(not 88 <= x["cpi"] <= 112 for x in days),
        "last": days[-1],
        "scope": "纯合成市场；无原版经济改动",
    }
    if a.rule_group:
        rate = db.execute(
            "SELECT * FROM rule WHERE group_id=? AND ordinal=?",
            (a.rule_group, a.rule_ordinal),
        ).fetchone()
        result["base_rule"] = None if rate is None else dict(rate)
    return result, days


def view(a):
    with closing(open_db(a.database)) as db:
        # Quotes, both ledgers and the optional rule must describe the same committed study.
        db.execute("BEGIN")
        result, days = read_study(db, a)
    if a.html:
        from .p18_economy_page import write_page

        write_page(a.html, result, days)
    return result


def command(p):
    mk = p.add_parser(
        "economy-bake", help="只读经 SHA 核验的普通 1.5.93 公式；新建私有经济实验库"
    )
    for arg in ("formulas", "quests", "lua", "output"):
        mk.add_argument("--" + arg, type=Path, required=True)
    mk.add_argument(
        "--rules", type=Path, help="原 Database 根目录（含 Item 子目录）或已核验的五文件平铺摘录"
    )
    mk.add_argument("--days", type=int, choices=(365, 730), default=365)
    mk.set_defaults(run=bake)
    rd = p.add_parser(
        "economy-lab", help="查询原版经济格点及 365/730 天合成市场；可导出单页图"
    )
    rd.add_argument("--database", type=Path, required=True)
    rd.add_argument(
        "--level", type=int, choices=range(1, 151), default=70, metavar="1..150"
    )
    rd.add_argument("--grade", choices=GRADES, default="LEGENDARY")
    rd.add_argument("--step", type=int, choices=(0, 7, 15), default=7)
    rd.add_argument(
        "--scenario", choices=("reference", "drop_stress"), default="reference"
    )
    rd.add_argument(
        "--rule-group",
        help="如 EQUIPMENT；只显示原表一行，不推断材料、首饰、保护石或服务端最终概率",
    )
    rd.add_argument(
        "--rule-ordinal",
        type=int,
        default=7,
        help="原数组序号，从0起；绝不拿序号冒充缺失的目标等级",
    )
    rd.add_argument("--html", type=Path, help="创建全新离线 HTML，不覆盖现有文件")
    rd.set_defaults(run=view)
