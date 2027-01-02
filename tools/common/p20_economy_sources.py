"""【模块职责】核对原版静态经济表的价格、金币和拆解材料来源，绝不读取角色存档。
【上游入口与下游输出】economy-sources 接收静止 SQLite 快照，只输出聚合覆盖数字。
【线程模型与不变量】单个只读连接；不把金币字段当成交价，不用纹章费用代替装备强化费。
【安全修改指南】覆盖率必须同时保留分母、空值和未证实的边界，不能把静态关系称为通关收入。"""

import json
import re
import subprocess
import sys
import sqlite3
from contextlib import closing
from decimal import Decimal, InvalidOperation
from pathlib import Path


PAIR = re.compile(r"\(\s*([0-9]+)\s*,\s*([0-9]+)\s*\)")
NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?")
INTEGER_LITERAL = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")


def interval(value):
    match = PAIR.fullmatch(str(value))
    if not match:
        return None
    low, high = map(int, match.groups())
    if low > high:
        return None
    return low, high


def positive_whole(value):
    """Count explicit positive integer money or quantities, not SQLite's partial text CAST."""
    if type(value) is int:
        return value > 0
    if type(value) is float:
        return value > 0 and value.is_integer()
    if not isinstance(value, str) or not INTEGER_LITERAL.fullmatch(value.strip()):
        return False
    try:
        number = Decimal(value.strip())
        return number > 0 and number == number.to_integral_value()
    except InvalidOperation:
        return False


def count_gold(db):
    statement = """
        SELECT RandomDropInfo_Gold_DropCount, RandomDropInfo_Gold_AmountRange,
               RandomDropInfo_Gold_Probability FROM ItemDropRule WHERE _parent_table IS NULL
    """
    total = ready = missing = 0
    for count, amount, probability in db.execute(statement):
        total += 1
        if amount is None:
            missing += 1
            continue
        times, gold = interval(count), interval(amount)
        if not times or not gold or not NUMBER.fullmatch(str(probability)):
            continue
        if times[1] > 0 and gold[1] > 0 and 0 < Decimal(probability) <= 100:
            ready += 1
    return {"rules": total, "missing_amount": missing, "positive_explicit_components": ready}


def shop_sources(db):
    result = dict(offers=0, exact_output_item=0, positive_gold_component=0,
                  positive_gold_with_explicit_stack=0)
    sql = """
        SELECT i.Id=s.OutputItemId, s.Price_Gold, s.OutputItemStackCount
        FROM SellItem s LEFT JOIN ItemInfo i ON i.row_id=s.OutputItem_row_id
                                             AND i._parent_table IS NULL
        WHERE s.RowKind='GOODS' AND s._parent_table='ShopInfo'
    """
    for exact, gold, stack in db.execute(sql):
        has_gold = positive_whole(gold)
        result["offers"] += 1
        result["exact_output_item"] += bool(exact)
        result["positive_gold_component"] += has_gold
        result["positive_gold_with_explicit_stack"] += has_gold and positive_whole(stack)
    return result

def output_sources(db):
    # Use the integer key for lookup, but accept only the original exact textual parent reference.
    sql = """
        SELECT d.QuantityRange, p.row_id IS NOT NULL,
               EXISTS (SELECT 1 FROM ItemInfo i WHERE i._parent_table IS NULL AND i.Id=d.ItemId)
        FROM DisassemblyOutput d LEFT JOIN ItemDisassemblyInfo p
          ON p.row_id=d._parent_row_id AND d.src_file=p.src_file
         AND d._parent_row_id=CAST(p.row_id AS TEXT)
         AND p._parent_table IS NULL
        WHERE d._parent_table='ItemDisassemblyInfo'
    """
    total = parent = known = positive = 0
    for quantity, linked, item in db.execute(sql):
        total += 1
        parent += linked
        known += item
        pair = interval(quantity)
        if linked and item and pair and pair[1] > 0:
            positive += 1
    return {
        "outputs": total,
        "exact_parent": parent,
        "exact_item": known,
        "positive_range": positive,
    }


def item_prices(db):
    result = dict(definitions=0, explicit_sell=0, positive_sell=0)
    for (price,) in db.execute("SELECT SellPrice FROM ItemInfo WHERE _parent_table IS NULL"):
        result["definitions"] += 1
        result["explicit_sell"] += price is not None
        result["positive_sell"] += positive_whole(price)
    return result


def static_sources(db):
    crest = sum(positive_whole(gold) for (gold,) in db.execute(
        "SELECT RequiredGold FROM EnhanceInfo WHERE src_file='CrestCollectionInfo_CN.xml'"
    ))
    levels = db.execute(
        "SELECT count(*),min(level),max(level),min(gold),max(gold) FROM quest_reward_by_level"
    ).fetchone()
    ranks = [
        interval(r[0])
        for r in db.execute("SELECT GoldRange FROM StageRewardGoldElement WHERE _parent_table IS NULL")
    ]
    return {
        "items": item_prices(db),
        "shop": shop_sources(db),
        "disassembly": output_sources(db),
        "npc_gold_components": count_gold(db),
        "positive_crest_cost_rows_not_equipment": crest,
        "quest_by_level": dict(
            zip(("rows", "min_level", "max_level", "min_gold", "max_gold"), levels, strict=True)
        ),
        "stage_clear": {
            "rank_rows": len(ranks),
            "readable_ranges": sum(pair is not None for pair in ranks),
        },
        "limits": [
            "标价不是成交价；金币价格可另有货币或材料。",
            "材料范围不等于实际抽中或获得。",
            "未在本核对中验证装备强化、修理公式、真实 NPC 总掉金或玩家 CPI。",
        ],
    }


def inspect_sources(args):
    path = args.database.resolve(strict=True)
    wal = path.with_name(path.name + "-wal")
    if wal.is_file() and wal.stat().st_size:
        raise ValueError("请使用已稳定关闭或导出的静态快照，不读取活跃 WAL")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        result = static_sources(db)
    output = getattr(args, "write_market_inputs", None)
    if output is not None:
        if args.resource is None or args.compare_resource is None:
            raise ValueError("写出市场报价需要显式 --resource 与 --compare-resource")
        tool = Path(__file__).resolve().parents[3] / "kritika_zero/tools/win22_market_inputs.py"
        completed = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-B",
                str(tool),
                "--database",
                str(path),
                "--resource",
                str(args.resource),
                "--compare-resource",
                str(args.compare_resource),
                "--output",
                str(output),
            ],
            capture_output=True,
            timeout=180,
        )
        if completed.returncode:
            detail = completed.stderr.decode("utf8", errors="replace").strip().splitlines()
            reason = detail[-1] if detail else f"退出码 {completed.returncode}"
            raise ValueError(f"市场输入未生成：{reason}")
        result["market_inputs"] = json.loads(completed.stdout)
    return result


def command(parsers):
    view = parsers.add_parser("economy-sources", help="只读核对真实静态经济表，只输出聚合证据及缺口")
    view.add_argument("--database", type=Path, required=True)
    view.add_argument(
        "--write-market-inputs", type=Path, help="写出新的原价输入，供 economy-stock-ledger 使用"
    )
    view.add_argument("--resource", type=Path, help="同版只读原始资源目录")
    view.add_argument("--compare-resource", type=Path, help="运行时对照资源目录")
    view.set_defaults(run=inspect_sources)
