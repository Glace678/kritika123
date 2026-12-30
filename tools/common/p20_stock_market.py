"""【模块职责】按真实静态报价运行离线多角色市场，对照 365/730 天资产、费用与成交 CPI。
【上游入口与下游输出】读取配套服务端经济报价 JSON，可写每人逐日 CSV；不接触玩家数据库。
【线程模型与不变量】先按余额逐笔结算，再以玩家间双边成交定价；拆解材料永不直接折现。
【安全修改指南】公布人为的出勤、耐久损耗、避险和供货规则；不得调参数或钳住 CPI 假装通过。"""

import csv
import hashlib
import json
import os
from collections import Counter
from dataclasses import dataclass
from math import ceil, fsum, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from .p18_economy_ledger import AGENTS, INITIAL, QUEST_DAYS, WEIGHTS, reconcile, trade
from .p20_market_supply import INITIAL_STOCK_UNITS, SHOP_BUY_INTERVAL, SHOP_RESALE_INTERVAL
from .p20_trade_coverage import (
    book_coverage, coverage, observe_book, verify_ledger_evidence,
    verify_persisted_ledger, write_books, write_prices)

FLOWS = ("quest", "clear", "resale", "purchase", "repair", "enhance", "salvage")
ACTOR_HEADER = ("day", "actor", "opening", *FLOWS, "net_market", "closing", "material_units")
DAILY_HEADER = (
    "day", "opening", *FLOWS, "closing", "cpi", "trades", "carry",
    "volume_1", "volume_2", "volume_3", "material_units",
)


@dataclass
class Gear:
    durability: float
    spares: int = 3


def salvage_materials(weapon, day, actor, materials):
    # 可复现的分层采样，不使用或模拟游戏内部随机数；不伪造保底掉落。
    sample = ((day * 313 + actor * 479) % 10000) / 10000
    boundary = 0
    for recipe in weapon["recipes"]:
        boundary += recipe["probability"]
        if sample < boundary:
            for item, low, high in recipe["outputs"]:
                materials[item] += (low + high) // 2
            return
    raise ValueError("已登记分解配方概率不足一")


def service(balance, gear, weapon, day, actor, wear, materials):
    maximum = weapon["max_durability"]
    gear.durability = max(0, gear.durability - wear * (20 + 3 * ((day + actor) % 14)))
    repair = enhance = salvage = 0
    if (day + actor) % 7 == 0:
        fee = ceil(
            weapon["equip_price"] * weapon["repair_rate"] * ((maximum - gear.durability) / maximum)
        )
        if fee <= balance:
            repair = fee
            gear.durability = maximum
    if (day + actor) % 5 == 0:
        fee = ceil(weapon["upgrade_fee"])
        if fee <= balance - repair:
            enhance = fee
    if gear.spares and (day + actor) % 11 == 0:
        fee = weapon["salvage_fee"]
        if fee <= balance - repair - enhance:
            salvage = fee
            gear.spares -= 1
            salvage_materials(weapon, day, actor, materials)
    return repair, enhance, salvage


def npc_shop(balance, bag, lots, day, actor):
    kind = (day + actor) % len(lots)
    lot = lots[kind]
    spent = sold = bought_units = sold_units = 0
    if (day + actor) % SHOP_BUY_INTERVAL == 0 and lot["gold"] <= balance:
        spent = lot["gold"]
        bought_units = lot["stack"]
        bag[kind] += bought_units
    if (day + actor) % SHOP_RESALE_INTERVAL == 0 and bag[kind]:
        sold = lot["vendor"]
        sold_units = 1
        bag[kind] -= 1
    return spent, sold, kind, bought_units - sold_units


def daily_postings(state, day):
    cfg, opening, wallets, bags, gear, materials, quests = state
    lots = cfg["shop_lots"]
    units = [0] * len(lots)
    details = []
    for actor, start in enumerate(opening):
        w = cfg["weapons"][actor % len(cfg["weapons"])]
        low, high = w["clear_gold"]
        # 一次合成 A 评定通关，区间端点来自同级原表；不从怪物再虚构金币。
        clear = low + (high - low) * ((day + actor) % 7) // 6
        quest = quests.get(day, 0)
        available = start + quest + clear
        buy, sale, kind, count = npc_shop(available, bags[actor], lots, day, actor)
        units[kind] += count
        repair, enhance, salvage = service(
            available + sale - buy,
            gear[actor],
            w,
            day,
            actor,
            cfg["wear_per_hit"],
            materials[actor],
        )
        expenses = buy + repair + enhance + salvage
        wallets[actor] = available + sale - expenses
        details.append((quest, clear, sale, buy, repair, enhance, salvage))
    return details, units


def cash_entry(detail):
    """从真正即将写出的角色明细取收支，不再维护可能与 CSV 脱节的第二份现金分录。"""
    quest, clear, sale, buy, repair, enhance, salvage = detail
    return quest, clear, sale, buy + repair + enhance + salvage


def exchange(wallets, bags, day, anchors, previous, before_match=None):
    transfers = [0] * len(wallets)
    deals = [trade(wallets, bags, day, kind, anchor, transfers, before_match)
             for kind, anchor in enumerate(anchors)]
    prices = [sum(d) / len(d) if d else prev for d, prev in zip(deals, previous, strict=True)]
    return transfers, prices, tuple(map(len, deals))


def totals(bags):
    return tuple(map(sum, zip(*bags, strict=True)))


def check_units(value, name, minimum):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} 必须是大于等于 {minimum} 的整数")


def check_lot(lot):
    sources = lot.get("item_definition_xml")
    if not lot.get("item") or lot.get("bind_type") != "NONE" or not isinstance(sources, list) or not sources:
        raise ValueError("绑定、未知绑定或缺少物品定义的商品不能进入玩家交易篮子")
    for field, minimum in (("gold", 1), ("stack", 1), ("vendor", 0)):
        check_units(lot.get(field), f"商品 {lot['item']} 的 {field}", minimum)


def check_trade_basket(cfg):
    if cfg.get("format") != "p20-static-market-v2":
        raise ValueError("此报价未证明玩家可交易；请重新运行 economy-sources 生成 v2 原件报价")
    lots = cfg["shop_lots"]
    if len(lots) != len(WEIGHTS) or len({lot.get("item") for lot in lots}) != len(lots):
        raise ValueError("需要三件不同且有来源的商品")
    for lot in lots:
        check_lot(lot)


def check_amount(value, name):
    if type(value) is int and value >= 0:
        return
    if type(value) is not float or not isfinite(value) or value < 0:
        raise ValueError(f"{name} 必须是非负有限数值")


def check_range(low, high, name):
    check_units(low, name, 0)
    check_units(high, name, low)


def check_weapon(weapon):
    check_units(weapon["max_durability"], "max_durability", 1)
    low, high = weapon["clear_gold"]
    check_range(low, high, "clear_gold")
    for name in ("equip_price", "repair_rate", "upgrade_fee"):
        check_amount(weapon[name], name)
    check_units(weapon["salvage_fee"], "salvage_fee", 0)
    chances = []
    for recipe in weapon["recipes"]:
        chance = recipe["probability"]
        check_amount(chance, "probability")
        if chance > 1:
            raise ValueError("probability 不能大于 1")
        chances.append(chance)
        for _, low, high in recipe["outputs"]:
            check_range(low, high, "material_units")
    if fsum(chances) != 1.0:
        raise ValueError("probability 必须构成完整的原配方概率质量")


def check_market_inputs(cfg):
    check_trade_basket(cfg)
    check_amount(cfg["wear_per_hit"], "wear_per_hit")
    for reward in cfg["quest_rewards"]:
        check_units(reward, "quest_rewards", 0)
    if not cfg["weapons"]:
        raise ValueError("weapons 不能为空")
    for weapon in cfg["weapons"]:
        check_weapon(weapon)


def run_market(cfg, days, actor_out, observed, actors=AGENTS, before_match=None):
    check_market_inputs(cfg)
    if days not in (365, 730):
        raise ValueError("市场账本期限须为 365 或 730 天")
    if actors not in (AGENTS, 500):
        raise ValueError("人数应为登记的 24 人基线或 500 人压力情景")
    wallets = [INITIAL + 1000 * (i % 4) for i in range(actors)]
    bags = [[INITIAL_STOCK_UNITS] * len(WEIGHTS) for _ in wallets]
    gear = [Gear(cfg["weapons"][i % len(cfg["weapons"])]["max_durability"]) for i in range(actors)]
    mats = [Counter() for _ in wallets]
    quests = dict(zip(QUEST_DAYS, cfg["quest_rewards"], strict=True))
    anchors = [lot["gold"] / lot["stack"] for lot in cfg["shop_lots"]]
    previous, base, daily = anchors, None, []
    for day in range(1, days + 1):
        opening, inventory = list(wallets), totals(bags)
        detail, stock_delta = daily_postings(
            (cfg, opening, wallets, bags, gear, mats, quests), day
        )
        net, prices, volumes = exchange(wallets, bags, day, anchors, previous, before_match)
        observed.append((day, *prices, *volumes))
        reconcile(opening, wallets, [cash_entry(row) for row in detail], net)
        if totals(bags) != tuple(a + b for a, b in zip(inventory, stock_delta, strict=True)):
            raise ValueError("商品在玩家间换手后不守恒")
        material_units = [sum(material.values()) for material in mats]
        for i, amounts in enumerate(detail):
            actor_out.writerow(
                (day, i, opening[i], *amounts, net[i], wallets[i], material_units[i])
            )
        cost = sum(w * p for w, p in zip(WEIGHTS, prices, strict=True))
        if base is None:
            base = cost
        daily.append(
            (
                day,
                sum(opening),
                *map(sum, zip(*detail, strict=True)),
                sum(wallets),
                100 * cost / base,
                sum(volumes),
                sum(not n for n in volumes),
                *volumes,
                sum(material_units),
            )
        )
        previous = prices
    return daily


def report(rows, observed, actors=AGENTS, books=()):
    cpi = [r[10] for r in rows]
    prices = coverage(observed, WEIGHTS)
    outside = sum(not 88 <= p <= 112 for p in cpi)
    if len(prices["every_day_traded_goods"]) != len(WEIGHTS):
        gate = "incomplete_observations"
    elif outside:
        gate = "outside_band"
    else:
        gate = "passed_offline_scenario"
    return dict(
        days=len(rows),
        price_coverage=prices,
        full_basket_cpi_gate=gate,
        order_book_coverage=book_coverage(books),
        actors=actors,
        actor_days=len(rows) * actors,
        cpi_low=min(cpi),
        cpi_high=max(cpi),
        outside_12pct_days=outside,
        trades=sum(r[11] for r in rows),
        carried_commodity_days=sum(r[12] for r in rows),
        trades_per_commodity=[sum(r[col] for r in rows) for col in (13, 14, 15)],
        days_with_trade_per_commodity=[sum(r[col] > 0 for r in rows) for col in (13, 14, 15)],
        cumulative_material_units=rows[-1][-1],
        sinks=dict(zip(FLOWS[3:], (sum(r[c] for r in rows) for c in range(5, 9)), strict=True)),
    )


def write_rows(directory, cfg, days, actors):
    observed, books = [], []

    def record(*quotes):
        books.append(observe_book(*quotes))

    with (directory / "actors.csv").open("x", newline="", encoding="utf-8") as writer:
        output = csv.writer(writer)
        output.writerow(ACTOR_HEADER)
        rows = run_market(cfg, days, output, observed, actors, record)
    with (directory / "daily.csv").open("x", newline="", encoding="utf-8") as writer:
        daily = csv.writer(writer)
        daily.writerow(DAILY_HEADER)
        daily.writerows(rows)
    write_prices(directory / "prices.csv", observed)
    write_books(directory / "order_books.csv", books)
    return rows, observed, books


def publish_ledger(staged, target):
    """Publish four finished tables as one directory. Never merge with an existing result."""
    if os.name == "nt":
        # Windows rename is atomic on this volume and refuses a pre-existing directory.
        staged.rename(target)
        return
    # Reserve an absent name exclusively; POSIX can then replace our empty reservation.
    target.mkdir()
    try:
        staged.replace(target)
    except OSError:
        if not any(target.iterdir()):
            target.rmdir()
        raise


def ledger_report(raw, rows, observed, actors, books, anchors, expected_days):
    verify_ledger_evidence(rows, observed, books, WEIGHTS, anchors, expected_days, actors)
    first_books = [row for row in books if row.day <= 365]
    return {
        "inputs_sha256": hashlib.sha256(raw).hexdigest(),
        "first_365": report(rows[:365], observed[:365], actors, first_books),
        "full": report(rows, observed, actors, books),
        "scope": (
            "单机合成角色；一天一次 A 评定、明示纯金币商品、每种武器固定档报价。"
            "普通怪掉金未硬接关卡，强化只记尝试费，材料不折现；不代表实服通胀。"
        ),
    }


def command_run(args):
    raw = args.inputs.read_bytes()
    cfg = json.loads(raw)
    actors = getattr(args, "actors", AGENTS)
    if args.output.exists():
        raise ValueError("请选择全新输出目录，不覆盖已有账本")
    with TemporaryDirectory(dir=args.output.parent) as tmp:
        staged = Path(tmp) / "ledger"
        staged.mkdir()
        rows, observed, books = write_rows(staged, cfg, args.days, actors)
        anchors = [lot["gold"] / lot["stack"] for lot in cfg["shop_lots"]]
        result = ledger_report(raw, rows, observed, actors, books, anchors, args.days)
        starting = [INITIAL + 1000 * (actor % 4) for actor in range(actors)]
        result["stock_supply"] = verify_persisted_ledger(
            staged, rows, observed, books, starting, ACTOR_HEADER, DAILY_HEADER, cfg["shop_lots"]
        )
        publish_ledger(staged, args.output)
    return result


def command(parsers):
    parser = parsers.add_parser(
        "economy-stock-ledger", help="以私有真实报价核对多角色收支、材料和合成成交 CPI"
    )
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--days", type=int, choices=(365, 730), default=730)
    parser.add_argument("--actors", type=int, choices=(AGENTS, 500), default=AGENTS,
                        help="24 人对照或历史 500 人市场；保持同一报价、起始钱包及订单规则")
    parser.set_defaults(run=command_run)
