"""【模块职责】证明合成市场均价不能越过实际双边报价及整数成交边界。
【上游入口与下游输出】既有市场回归调用本测试；只用自己写的单日价格与订单。
【线程模型与不变量】不打开任何玩家数据，原成交顺序、基期和阈值不变。
【安全修改指南】拒绝不可能成交的证据，不把缺失成交的 CPI 宣布为通过。
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.p20_stock_market import report
from common.p20_trade_coverage import Book, verify_ledger_evidence

WEIGHTS = (4, 2, 1)
ANCHORS = (10., 20., 30.)


def day_row(day, price, volume, cpi=100.0):
    daily = (day, 100, 0, 0, 0, 0, 0, 0, 0, 100, cpi, volume, 2, volume, 0, 0, 0)
    observed = (day, price, 20., 30., volume, 0, 0)
    return daily, observed


def books_for(volume):
    return [Book(1, 1, 10., volume, volume, 12, 30, 100, 12, 10, 20, "crossed"),
            Book(1, 2, 20., 0, 0, 12, 30, 100, 0, None, None, "no_sellers"),
            Book(1, 3, 30., 0, 0, 12, 30, 100, 0, None, None, "no_sellers")]


def same_day(price, volume):
    day, observed = day_row(1, price, volume)
    verify_ledger_evidence([day], [observed], books_for(volume), WEIGHTS, ANCHORS, 1, 24)


BAD = {"wrong-midpoint": (14.0, 1), "below-first": (12.0, 2), "above-first": (18.0, 2),
       "fractional-gold": (16.2, 2)}


def reject_execution(name):
    try:
        same_day(*BAD[name])
    except ValueError as error:
        assert "整数成交" in str(error), str(error)
        print(f"BOOK_MEAN {name} refused")
        return
    raise AssertionError("published impossible ordinary executed mean: " + name)


def verify_gate():
    row, obs = day_row(1, 15.0, 1)
    proof = report([row], [obs], 24, books_for(1))
    assert proof["outside_12pct_days"] == 0
    assert proof["full_basket_cpi_gate"] == "incomplete_observations"
    full = list(row)
    full[11], full[12], full[14], full[15] = 3, 0, 1, 1
    observed = (1, 15., 20., 30., 1, 1, 1)
    assert report([full], [observed])["full_basket_cpi_gate"] == "passed_offline_scenario"
    full[10] = 113.
    assert report([full], [observed])["full_basket_cpi_gate"] == "outside_band"


def run():
    same_day(15.0, 1)
    same_day(13.0, 2)
    same_day(14.5, 2)
    for fault in BAD:
        reject_execution(fault)
    verify_gate()
    print("OWNED executable price bounds and honest full basket gate PASS")


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] in BAD:
        reject_execution(sys.argv[1])
    else:
        run()
