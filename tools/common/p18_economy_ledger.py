"""【职责】模拟独立合成市场，不改玩家金币、原版掉落或玩家交易。
【输入】原版基准给出标价、费用与掉落观测；测试也可显式供应自建样本。
【账本】固定时序独立结算强化与拆解；每笔只能从当前余额扣除一次。
【复核】逐日余额守恒、单笔可支付、超额不能透支，以及压力场景独立统计。"""

from math import ceil, sqrt

BASKET = ((25, "MIDDLE"), (55, "HIGH"), (70, "LEGENDARY"))
QUEST_DAYS = (3, 9, 28, 49, 83, 120)
WEIGHTS = (4, 2, 1)
AGENTS = 24
INITIAL = 160_000


def trade(wallets, stock, day, good, catalog):
    """单件限价单、独立买卖方；价格来自可执行双方报价而非把标价抄作 CPI。"""
    sell, buy = [], []
    for i, money in enumerate(wallets):
        pulse = ((31 * i + 17 * day + 11 * good) % 29) / 100
        wealth = sqrt(money / INITIAL)
        if (i + day + good) % 2:
            if stock[i][good]:
                sell.append(
                    (max(1, round(catalog * (0.52 + pulse + 0.24 * wealth))), i)
                )
        else:
            bid = min(money, round(catalog * (0.50 + pulse + 0.69 * wealth)))
            if bid > 0:
                buy.append((bid, i))
    spends = []
    for (ask, owner), (bid, customer) in zip(sorted(sell), sorted(buy, reverse=True)):
        if ask > bid:
            break
        price = (ask + bid) // 2
        wallets[owner] += price
        wallets[customer] -= price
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


def cash_flows(wallets, table, day, rewards, payout):
    awarded = dropped = sold = sunk = 0
    for i in range(len(wallets)):
        lv, grade = BASKET[(i + day) % len(BASKET)]
        row = table[(lv, grade, (0, 7, 15)[(i // 3 + day) % 3])]
        gold = payout * int(row["monster"]) * (1 + i % 3)
        vendor = int(row["equip"]) if (i + day) % 11 == 0 else 0
        # 一个合成人物在六个作者指定日各领一次；不是每日重复发放。
        quest = rewards.get(day, 0)
        wallets[i] += gold + vendor + quest
        fee = service_cost(wallets[i], row, i, day)
        wallets[i] -= fee
        awarded += quest
        dropped += gold
        sold += vendor
        sunk += fee
    return awarded, dropped, sold, sunk


def simulate(table, quest_gold, payout=1):
    """每档提交完整 365 本逐日账簿；所有价格从成交记录计算，交易不增发金币。"""
    if len(quest_gold) != len(QUEST_DAYS):
        raise ValueError("本情景需要六条已核验的任务金币记录")
    rewards = dict(zip(QUEST_DAYS, quest_gold, strict=True))
    anchor = [max(1, table[(lv, g, 0)]["common"]) for lv, g in BASKET]
    wallets = [INITIAL + 1000 * (i % 4) for i in range(AGENTS)]
    stock = [[3, 3, 3] for _ in wallets]
    rows, previous, base = [], list(anchor), None
    for day in range(1, 366):
        opened = sum(wallets)
        award, drop, sale, fees = cash_flows(wallets, table, day, rewards, payout)
        for i, bag in enumerate(stock):
            bag[(i + day) % 3] += 1
        issued = sum(wallets)
        matches = [trade(wallets, stock, day, k, p) for k, p in enumerate(anchor)]
        prices = [sum(t) / len(t) if t else old for t, old in zip(matches, previous)]
        cost = sum(w * p for w, p in zip(WEIGHTS, prices, strict=True))
        if base is None:
            base = cost
        closed = sum(wallets)
        if (
            closed != opened + award + drop + sale - fees
            or closed != issued
            or min(wallets) < 0
        ):
            raise ValueError("合成账本不守恒")
        rows.append(
            (
                day,
                opened,
                award,
                drop,
                sale,
                fees,
                sum(map(len, matches)),
                sum(map(sum, matches)),
                closed,
                cost / base * 100,
                *prices,
                sum(not m for m in matches),
            )
        )
        previous = prices
    return rows
