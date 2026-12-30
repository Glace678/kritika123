"""【模块职责】从实际持久角色CSV独立核对NPC购销与每类商品供给。
【上游入口与下游输出】原报价、原参与人数、真实撮合前订单簿和逐角色分录；输出供给区间。
【线程模型与不变量】原每人3件起始库存和4/13日规则不变；玩家间交易不改变总件数。
【安全修改指南】零售价商品的免费卖出无法从现金CSV推断，只报告库存上下界，不伪造成交。"""

from typing import NamedTuple

from .p18_economy_ledger import QUEST_DAYS

INITIAL_STOCK_UNITS = 3
SHOP_BUY_INTERVAL = 4
SHOP_RESALE_INTERVAL = 13


def stage_clear_gold(weapon, day, actor):
    low, high = weapon["clear_gold"]
    return low + (high - low) * ((day + actor) % 7) // 6


def npc_purchase_gold(lot, cadence, available):
    return lot["gold"] if cadence % SHOP_BUY_INTERVAL == 0 and lot["gold"] <= available else 0


class SupplyDay(NamedTuple):
    purchased: int
    paid_resold: int
    possible_free_resales: int
    lower: int
    upper: int
    no_sellers: bool


class SupplyAudit:
    def __init__(self, cfg, actors, books):
        self.lots = cfg["shop_lots"]
        self.weapons = cfg["weapons"]
        self.quests = dict(zip(QUEST_DAYS, cfg["quest_rewards"], strict=True))
        self.books = books
        self.initial = INITIAL_STOCK_UNITS * actors
        self.lower = [self.initial] * len(self.lots)
        self.upper = list(self.lower)
        self.days = [[] for _ in self.lots]
        self.reset_day()

    def reset_day(self):
        self.purchased = [0] * len(self.lots)
        self.paid_resold = [0] * len(self.lots)
        self.possible_free_resales = [0] * len(self.lots)

    def actor(self, value):
        day, actor, opening, quest, clear, resale, buy = value[:7]
        cadence = day + actor
        good = cadence % len(self.lots)
        lot = self.lots[good]
        weapon = self.weapons[actor % len(self.weapons)]
        if quest != self.quests.get(day, 0) or clear != stage_clear_gold(weapon, day, actor):
            raise ValueError(f"第 {day} 日角色 {actor} 的原始任务或通关金币不符")
        if buy != npc_purchase_gold(lot, cadence, opening + quest + clear):
            raise ValueError(f"第 {day} 日角色 {actor} 的NPC购入与价目、时序或购买前余额不符")
        if resale and (resale != lot["vendor"] or cadence % SHOP_RESALE_INTERVAL):
            raise ValueError(f"第 {day} 日角色 {actor} 的NPC售出与价目或时序不符")
        if buy:
            self.purchased[good] += lot["stack"]
        if resale:
            self.paid_resold[good] += 1
        elif lot["vendor"] == 0 and cadence % SHOP_RESALE_INTERVAL == 0:
            self.possible_free_resales[good] += 1

    def finish_day(self, day):
        width = len(self.lots)
        for good, book in enumerate(self.books[(day - 1) * width:day * width]):
            purchased = self.purchased[good]
            resold = self.paid_resold[good]
            unknown = self.possible_free_resales[good]
            upper = self.upper[good] + purchased - resold
            lower = max(0, self.lower[good] + purchased - resold - unknown)
            if upper < 0 or book.sellers > upper:
                raise ValueError(f"第 {day} 日商品 {good + 1} 的卖家超过已知库存供给")
            self.lower[good], self.upper[good] = lower, upper
            self.days[good].append(SupplyDay(purchased, resold, unknown, lower, upper,
                                            book.outcome == "no_sellers"))
        self.reset_day()

    def report(self, days):
        goods = []
        for good, history in enumerate(self.days):
            sample = history[:days]
            latest = sample[-1]
            goods.append(dict(
                commodity=good + 1,
                initial_units=self.initial,
                purchased_units=sum(row.purchased for row in sample),
                paid_vendor_resold_units=sum(row.paid_resold for row in sample),
                unresolved_zero_value_resale_opportunities=sum(row.possible_free_resales for row in sample),
                closing_units_lower=latest.lower,
                closing_units_upper=latest.upper,
                days_definitely_zero=sum(row.upper == 0 for row in sample),
                days_definitely_positive=sum(row.lower > 0 for row in sample),
                no_sellers_days_with_zero_stock=sum(row.no_sellers and row.upper == 0 for row in sample),
                no_sellers_days_with_positive_stock=sum(row.no_sellers and row.lower > 0 for row in sample),
                no_sellers_days_with_unknown_stock=sum(
                    row.no_sellers and row.lower == 0 < row.upper for row in sample),
            ))
        return {
            "scope": "从已独立核对的逐角色现金分录重建原NPC净供给；玩家交易不增减件数。"
                     "原零价售出不产生现金分录，因此只报告保守库存区间。",
            "days": days,
            "goods": goods,
        }
