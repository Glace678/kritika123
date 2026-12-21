"""【模块职责】从授权小包的 DBList 唯一定位中国区完整家园目录，保留精确拼写与原始层级。
【上下游】指定的小型普通归档、独立 SHA-256、可选植物 ID；输出原数据的只读投影。
【不变量】种植身份、召出外观、收益与所有权不混同；不读玩家存档、不推断付费资格或掉率。
【修改指南】显示距离不标米，复活金币与物料分列；全目录投影不等于整套原版已运行。
"""

from decimal import Decimal
import hashlib
from pathlib import Path
from xml.etree import ElementTree as ET
from .p18_npc_sources import source_bytes, payload
from .p18_quest_item_sources import PREFIX, members

REG = "/Database/DBList.xml"
SHEET = "/Database/PlantInfo_CN.xml"


def one(e, key):
    values = e.findall(key)
    if len(values) != 1:
        raise ValueError("expected a single original field: " + key)
    return values[0]


def val(e, k):
    return one(e, k).attrib["value"]


def number(e, k):
    return Decimal(val(e, k).strip().removesuffix("f"))


def bags(e, key):
    return [{"item": val(r, "ItemId"), "count": int(val(r, "ItemCount"))} for r in one(e, key)]


def strings(e, key):
    return [r.attrib["value"] for r in one(e, key)]


def selected(raw):
    blobs = {}
    total = 0
    with members(raw) as t:
        for m in t:
            total += max(512, m.size + 512)
            if total > 1024**3:
                raise ValueError("not the small loose runtime archive")
            name = m.name.removeprefix(PREFIX)
            if not m.isfile() or not m.name.startswith(PREFIX + "/") or name not in (REG, SHEET):
                continue
            if name in blobs:
                raise ValueError("duplicate original garden source")
            blobs[name] = payload(t, m)
    a = ET.fromstring(blobs[REG])
    anchor = one(one(a, "DatabaseList"), "PlantInfoPath")
    if anchor.attrib.get("type") != "resource" or anchor.attrib.get("value") != SHEET:
        raise ValueError("unexpected registered CN plant source")
    return blobs, one(ET.fromstring(blobs[SHEET]), "PlantInfo")


def plant(r):
    levels = []
    for i, x in enumerate(one(r, "Levels"), 1):
        levels.append(
            {
                "level": i,
                "max_hp": int(val(x, "MaxHp")),
                "max_xp": int(val(x, "MaxXp")),
                "name_key": val(x, "Name"),
                "portrait": val(x, "ImagePath"),
                "icon": val(x, "IconImagePath"),
            }
        )
    return {
        "id": val(r, "Id"),
        "grade": val(r, "Grade"),
        "npc": val(r, "NpcId"),
        "daily_max_gain_xp": int(val(r, "DailyMaxGainXp")),
        "levels": levels,
        "max_jackpot_probability": str(number(r, "MaxJackpotPercentage")),
        "jackpot_item_ids": strings(r, "JackpotItems"),
        "normal_rewards": bags(r, "RewardItems"),
        "revive_item_ids": strings(r, "ReviveItems"),
        "revive_gold": int(val(r, "ReviveGold")),
    }


def collection(row, plants):
    v = one(row, "value")
    refs = strings(v, "Objects")
    if not set(refs) <= plants:
        raise ValueError("unresolved registered plant in original collection")
    result = {
        "key": int(val(row, "key")),
        "name_key": val(v, "Name"),
        "plants": refs,
        "rewards": bags(v, "Rewards"),
    }
    result["status_tiers"] = []
    for t in one(v, "Statuses"):
        stats = [{"stat": val(r, "key"), "value": str(number(r, "value"))} for r in one(t, "value")]
        result["status_tiers"].append({"tier_key": int(val(t, "key")), "stats": stats})
    return result


def rules(p):
    return {
        "free_slots": int(val(p, "FreeSlotMaxCount")),
        "premium_slots": int(val(p, "PremiumSlotMaxCount")),
        "summon_cooldown_ms": int(number(p, "SummonCoolTimeSeconds") * 1000),
        "summon_distance_game_units": str(number(p, "DistanceFromPlayerToSummonedObject")),
        "unsummon_distance_game_units": str(number(p, "DistanceToUnsummonObject")),
        "daily_hp_decrease_when_not_connected": int(val(p, "DailyDecreaseHpByNotConnected")),
        "normal_default_xp": int(val(p, "NormalDefaultExp")),
        "avatar_default_xp": int(val(p, "AvatarDefaultExp")),
        "event_avatar_default_xp": int(val(p, "EventAvatarDefaultXp")),
        "normal_factors": {
            val(r, "key"): str(number(r, "value")) for r in one(p, "NormalExpFactorByGrade")
        },
        "avatar_factors": {
            val(r, "key"): str(number(r, "value")) for r in one(p, "AvatarExpFactorByGrade")
        },
        "jackpot_factor": str(number(p, "JackpotFactor")),
        "jackpot_food": {
            val(r, "key"): str(number(r, "value")) for r in one(p, "JackpotPercentageInfos")
        },
    }


def book(args):
    raw = source_bytes(args.archive, args.expect_archive_sha256)
    blobs, p = selected(raw)
    plants = {}
    ordered = []
    for row in one(p, "Objects"):
        o = plant(row)
        if o["id"] in plants:
            raise ValueError("duplicate original plant ID")
        plants[o["id"]] = o
        ordered.append(o["id"])
    groups = [collection(row, plants.keys()) for row in one(p, "Collections")]
    if args.plant is not None and args.plant not in plants:
        raise ValueError("no exact registered plant with that ID")
    selected_ids = [args.plant] if args.plant is not None else ordered
    return {
        "scope": "authorized ordinary CN table; catalog, not player ownership, entitlements or payouts",
        "source_sha256": {k: hashlib.sha256(v).hexdigest() for k, v in blobs.items()},
        "plant_table_bytes": len(blobs[SHEET]),
        "catalog_count": len(plants),
        "rules": rules(p),
        "plants": [plants[k] for k in selected_ids],
        "collections": groups,
        "exception_item_ids": strings(p, "ExceptionItems"),
        "experience_products": strings(p, "ExpItemOidProducts"),
        "rng_or_full_native_game_verified": False,
    }


def register(commands):
    p = commands.add_parser("garden-codex", help="查原版种植等级、收藏、展示距离和原样物料，不接触存档")
    p.add_argument("--archive", type=Path, required=True)
    p.add_argument("--expect-archive-sha256", required=True)
    p.add_argument("--plant", help="可选，精确原 ID；不做拼写纠错")
    p.set_defaults(run=book)
