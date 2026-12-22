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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.p20_stock_market import command_run
from common.p20_trade_coverage import coverage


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
    lots = [dict(gold=p, stack=1, vendor=1) for p in (100, 150, 1_000_000_000)]
    return dict(
        format="p20-static-market-v1",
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


def main():
    verify_coverage()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        inputs = root / "data.json"
        inputs.write_text(json.dumps(fixture()))
        for days in (365, 730):
            result = command_run(SimpleNamespace(inputs=inputs, output=root / str(days), days=days))
            assert result["full"]["days_with_trade_per_commodity"][-1] == 0
        for name in ("actors.csv", "daily.csv"):
            assert (root / "730" / name).read_bytes().startswith((root / "365" / name).read_bytes())
        verify(root / "730" / "actors.csv")
    print("Stock-ledger 17,520 synthetic actor-days, replay prefix and untraded good: PASS")


if __name__ == "__main__":
    main()
