"""【职责】模拟独立合成市场，不改玩家金币、原版掉落或玩家交易。
【输入】原版基准给出标价、费用与掉落观测；测试也可显式供应自建样本。
【账本】固定时序独立结算强化与拆解；每笔只能从当前余额扣除一次。
【复核】逐日余额守恒、单笔可支付、超额不能透支，以及压力场景独立统计。"""

from math import ceil, isfinite, sqrt

BASKET = ((25, "MIDDLE"), (55, "HIGH"), (70, "LEGENDARY"))
QUEST_DAYS = (3, 9, 28, 49, 83, 120)
WEIGHTS = (4, 2, 1)
AGENTS = 24
INITIAL = 160_000


def order_book(wallets, stock, day, good, catalog):
    """单件限价单、独立买卖方；价格来自可执行双方报价而非把标价抄作 CPI。"""
    sell, buy = [], []
    for i, money in enumerate(wallets):
        pulse = ((31 * i + 17 * day + 11 * good) % 29) / 100
        wealth = sqrt(money / INITIAL)
        if (i + day + good) % 2:
            if stock[i][good]:
                sell.append((max(1, round(catalog * (0.52 + pulse + 0.24 * wealth))), i))
        else:
            bid = min(money, round(catalog * (0.50 + pulse + 0.69 * wealth)))
            if bid > 0:
                buy.append((bid, i))
    sell.sort()
    buy.sort(reverse=True)
    return sell, buy


def trade(wallets, stock, day, good, catalog, net, before_match=None):
    sells, buys = order_book(wallets, stock, day, good, catalog)
    if before_match is not None:
        before_match(day, good, catalog, sells, buys, wallets)
    spends = []
    for (ask, owner), (bid, customer) in zip(sells, buys):
        if ask > bid:
            break
        price = (ask + bid) // 2
        wallets[owner] += price
        wallets[customer] -= price
        net[owner] += price
        net[customer] -= price
        stock[owner][good] -= 1
        stock[customer][good] += 1
        spends.append(price)
    return spends


def service_cost(balance, row, actor, day):
    """Commands are independent. A declined upgrade must not cancel an affordable dismantle."""
    paid = 0
    if (actor + day) % 5 == 0:
        upgrade = ceil(row["enhance"])
        if upgrade <= balance:
            paid = upgrade
    if (2 * actor + day) % 7 == 0:
        dismantle = ceil(row["dismantle"])
        if dismantle <= balance - paid:
            paid += dismantle
    return paid


def actor_flows(opening, actor, day, table, rewards, payout):
    level, grade = BASKET[(actor + day) % len(BASKET)]
    row = table[(level, grade, (0, 7, 15)[(actor // 3 + day) % 3])]
    gold = payout * int(row["monster"]) * (1 + actor % 3)
    vendor = 0
    if (actor + day) % 11 == 0:
        vendor = int(row["equip"])
    quest = rewards.get(day, 0)
    fee = service_cost(opening + gold + vendor + quest, row, actor, day)
    return quest, gold, vendor, fee


def settle_actors(wallets, stock, day, table, rewards, payout):
    flows = []
    for actor, balance in enumerate(wallets):
        posting = actor_flows(balance, actor, day, table, rewards, payout)
        quest, gold, vendor, fee = posting
        wallets[actor] += quest + gold + vendor - fee
        stock[actor][(actor + day) % 3] += 1
        flows.append(posting)
    return flows


def reconcile(opening, wallets, postings, transfers):
    actors = len(opening)
    if not (actors == len(wallets) == len(postings) == len(transfers)):
        raise ValueError("日账缺少或多出角色的余额、分录或转账")
    if sum(transfers) != 0:
        raise ValueError("买卖双方净转账不守恒")
    for actor, entry in enumerate(postings):
        quest, gold, vendor, fee = entry
        expected = opening[actor] + quest + gold + vendor - fee + transfers[actor]
        if wallets[actor] != expected or expected < 0:
            raise ValueError(f"合成角色 {actor} 的日账不守恒")
    return tuple(map(sum, zip(*postings, strict=True)))


def basket_cost(prices):
    # SQLite persists the three prices as REAL. Use that representation before summing mixed carry/trade quotes.
    return sum(weight * float(price) for weight, price in zip(WEIGHTS, prices, strict=True))


def initial_wallets():
    return [INITIAL + 1000 * (actor % 4) for actor in range(AGENTS)]


def registered_amount(value):
    if type(value) is int:
        return value >= 0
    return type(value) is float and isfinite(value) and value >= 0


def check_simulation_inputs(table, quest_gold, payout, days):
    if len(quest_gold) != len(QUEST_DAYS):
        raise ValueError("本情景需要六条已核验的任务金币记录")
    if any(type(gold) is not int or gold < 0 for gold in quest_gold):
        raise ValueError("任务金币必须是非负整数")
    if type(payout) is not int or payout < 0:
        raise ValueError("掉落倍率必须是非负整数")
    if days not in (365, 730):
        raise ValueError("经济实验天数须为 365 或 730")
    for level, grade in BASKET:
        for step in (0, 7, 15):
            key = level, grade, step
            check_registered_quote(key, table[key])


def check_registered_quote(key, row):
    for field in ("common", "equip", "monster", "enhance", "dismantle"):
        if not registered_amount(row[field]):
            raise ValueError(f"经济报价 {key} 的 {field} 不是非负有限数值")


def simulate(table, quest_gold, payout=1, *, days=365, on_fills=None):
    """原计价和下单次序不变；逐日独立核对每位合成角色再汇总，物价不钳位。"""
    check_simulation_inputs(table, quest_gold, payout, days)
    rewards = dict(zip(QUEST_DAYS, quest_gold, strict=True))
    anchor = [max(1, table[(lv, g, 0)]["common"]) for lv, g in BASKET]
    wallets = initial_wallets()
    stock = [[3, 3, 3] for _ in wallets]
    rows, previous, base = [], list(anchor), None
    for day in range(1, days + 1):
        opening = list(wallets)
        postings = settle_actors(wallets, stock, day, table, rewards, payout)
        transfers = [0] * len(wallets)
        matches = [trade(wallets, stock, day, k, p, transfers) for k, p in enumerate(anchor)]
        prices = [sum(t) / len(t) if t else old for t, old in zip(matches, previous, strict=True)]
        cost = basket_cost(prices)
        if base is None:
            base = cost
        flows = reconcile(opening, wallets, postings, transfers)
        if on_fills is not None:
            for good, fills in enumerate(matches):
                on_fills(day, good, len(fills), sum(fills))
        rows.append(
            (
                day,
                sum(opening),
                *flows,
                sum(map(len, matches)),
                sum(map(sum, matches)),
                sum(wallets),
                cost / base * 100,
                *prices,
                sum(not m for m in matches),
            )
        )
        previous = prices
    return rows
