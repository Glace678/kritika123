# 【职责】复核独立合成市场的费用支付顺序与年度账本守恒。
# 【输入】完全自建的观测格点和奖金额；不用原作明表或玩家账户。
# 【输出】一年逐日验守恒和非负余额。CPI 可升可降，不用钳位伪造合格。
# 【边界】不能把这个输入的物价或结果称为原版 365 日门禁实测。
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.p18_economy_ledger import BASKET, reconcile, simulate, service_cost


def check_actor_count():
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


def main():
    check_actor_count()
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
