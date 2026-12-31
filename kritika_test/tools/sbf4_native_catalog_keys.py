# 【模块职责】恢复原生结构逐项证实的源目录类型及唯一明确的空值默认。
# 【上游入口与下游输出】固定原文件解析树 → 经完整原生结构证实的明确字段。
# 【线程模型与不变量】只补证实的 type 或既有原生明确默认，不替换任何奖励、数量、区域值或原件。
# 【安全修改指南】改键之前检验完整源 SHA、同源引用与全部原生计数记录；保留不适用文件的拒绝。
from hashlib import sha256
import re


# 全部60个源键都有一对一同源 IdType 引用，亦存在原生完整107条计数宽键记录。
# 原生区域道具和数量不同，不可将其用于替换源数值。
BATTLEPASS_SOURCE = "d250561856b459002d17a462a5eb6209fb265ec0f8bac29c86b157ff12c71606"


def restore_native_battlepass_keys(root, raw, counts=None):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    owner = root.find("BattlePassInfo")
    if owner is None or sha256(raw).hexdigest() != BATTLEPASS_SOURCE:
        return
    rewards = owner.find("Rewards")
    table = owner.find("RewardTable")
    if owner.attrib != {"type": "Apple::Sdb::BattlePassInfo"} or rewards is None or table is None:
        raise ValueError("Proven BattlePass owner shape changed")
    refs = [field.get("value") for field in rewards.iter() if field.get("type") == "IdType"]
    if table.attrib != {"type": "associative_array"} or len(table) != 60 or len(set(refs)) != 60:
        raise ValueError("Proven BattlePass reward table shape changed")
    keys = [reward_key(pair) for pair in table]
    if len(refs) != 60 or {key.get("value") for key in keys} != set(refs):
        raise ValueError("Proven BattlePass key references changed")
    for key in keys:
        key.set("type", "IdType")
    if counts is not None:
        counts["native_battlepass_reward_key_idtype"] += len(keys)


def reward_key(pair):
    if pair.tag != "item" or pair.attrib != {"type": "pair"} or len(pair) != 2:
        raise ValueError("Proven BattlePass pair shape changed")
    key, value = pair
    if key.tag != "key" or len(key) or set(key.attrib) != {"type", "value"} or key.get("type") != "":
        raise ValueError("Proven BattlePass key shape changed")
    if value.tag != "value" or value.attrib != {"type": "pair"} or len(value) != 2:
        raise ValueError("Proven BattlePass reward value shape changed")
    return key


# Native compiled fixed-NPC map: 46 owners, 163 complete records, one byte boolean
# and one count of wide-string pairs in every record. The exact XML has 196
# explicit true/false literals and authored array tokens. Regions differ: 153
# source records match directly, never substitute the remaining original values.
FIXED_NPC_SHOW_SOURCE = "1e5fae55d892e1f305cebec423df1f5ffdd5c9850b29a4e2033fc246053ac62d"


def restore_native_fixed_npc_show(root, raw, counts=None):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    owner = root.find("FixedNpcShowConditionInfo")
    if owner is None or sha256(raw).hexdigest() != FIXED_NPC_SHOW_SOURCE:
        return
    table = owner.find("ShowConditions")
    if owner.attrib != {"type": "Apple::Sdb::FixedNpcShowConditionInfo"} or table is None:
        raise ValueError("Proven fixed NPC visibility owner shape changed")
    if table.attrib != {"type": "associative_array"} or len(table) != 59:
        raise ValueError("Proven fixed NPC visibility table shape changed")
    rows = []
    for pair in table:
        rows.extend(visibility_fields(row) for row in visibility_rows(pair))
    if len(rows) != 196:
        raise ValueError("Proven fixed NPC visibility record count changed")
    for show, conditions in rows:
        show.set("type", "bool")
        conditions.set("type", conditions.attrib.pop("value"))
    if counts is not None:
        counts["native_fixed_npc_show_boolean"] += len(rows)
        counts["authored_fixed_npc_condition_array"] += len(rows)


def visibility_rows(pair):
    if pair.tag != "item" or pair.attrib != {"type": "pair"} or len(pair) != 2:
        raise ValueError("Proven fixed NPC visibility pair shape changed")
    key, rows = pair
    if key.tag != "key" or key.get("type") != "IdType" or len(key):
        raise ValueError("Proven fixed NPC visibility key shape changed")
    if rows.tag != "value" or rows.attrib != {"type": "array"}:
        raise ValueError("Proven fixed NPC visibility array shape changed")
    return rows


def visibility_fields(row):
    expected = {"type": "Apple::Sdb::FixedNpcShowConditionInfo::ShowConditionInfo"}
    if row.tag != "item" or row.attrib != expected or len(row) != 2:
        raise ValueError("Proven fixed NPC visibility record shape changed")
    show, conditions = row
    if show.tag != "IsShow" or show.attrib not in ({"value": "true"}, {"value": "false"}) or len(show):
        raise ValueError("Proven fixed NPC visibility boolean literal changed")
    if conditions.tag != "ConditionElements" or conditions.attrib != {"value": "array"}:
        raise ValueError("Proven fixed NPC visibility array token changed")
    return show, conditions


# The native six counted floor records contain exactly the six authored f32
# SuccessRate words. Reward IDs differ by region; do not replace them.
BUILDING_EVENT_SOURCE = "11a02e7483e80aef20d3fb9651ffce614df2d24d40dd29ae23a0214c4b157a63"


def restore_native_building_event_rates(root, raw, counts=None):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    owner = root.find("BuildingEventInfo")
    if owner is None or sha256(raw).hexdigest() != BUILDING_EVENT_SOURCE:
        return
    floors = owner.find("FloorInfos")
    if owner.get("type") != "Apple::Sdb::BuildingEventInfo" or floors is None or len(floors) != 6:
        raise ValueError("Proven building event floor map changed")
    values = ("1.0f", "0.9f", "0.8f", "0.7f", "0.6f", "0.5f")
    for number, (floor, value) in enumerate(zip(floors, values, strict=True), 1):
        if floor.get("type") != "Apple::Sdb::BuildingEventInfo::FloorInfo":
            raise ValueError("Proven building event floor class changed")
        identity = floor.find("Floor")
        rate = floor.find("SuccessRate")
        if identity is None or identity.attrib != {"type": "int", "value": str(number)}:
            raise ValueError("Proven building event floor identity changed")
        if rate is None or len(rate) or rate.attrib != {"type": "int", "value": value}:
            raise ValueError("Proven building event source rate changed")
        rate.set("type", "float")
    if counts is not None:
        counts["native_building_event_floor_success_rate_f32"] += len(floors)

# Five exact native RandomCubeStatus maps contain 40 counted UTF-16 Id fields.
# All adjacent IncreaseType strings and 200 range/key and float32 pairs agree.
POWER_CHAOS_SOURCE = "571ffc4bd52b4a17e9551a9e29e86aac71afd924a461b9ea7f88464b781c9dac"


def restore_native_power_chaos_ids(root, raw, counts=None):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    owner = root.find("PowerOfChaosInfo")
    if owner is None or sha256(raw).hexdigest() != POWER_CHAOS_SOURCE:
        return
    table = owner.find("RandomCubeStatus")
    if owner.attrib != {"type": "Apple::Sdb::PowerOfChaosInfo"} or table is None:
        raise ValueError("Proven PowerOfChaosInfo owner shape changed")
    records = table.findall("item/value/item")
    if table.attrib != {"type": "associative_array"} or len(table) != 5 or len(records) != 40:
        raise ValueError("Proven PowerOfChaosInfo random status shape changed")
    fields = [random_status_id(record) for record in records]
    for field in fields:
        field.set("type", "wstring")
    if counts is not None:
        counts["native_power_chaos_random_status_id_utf16"] += len(fields)


def random_status_id(record):
    expected = {"type": "Apple::Sdb::PowerOfChaosInfo::RandomStatusInfo"}
    fields = record.findall("Id")
    if record.attrib != expected or len(fields) != 1:
        raise ValueError("Proven PowerOfChaosInfo random status owner changed")
    field = fields[0]
    literal = field.get("value", "")
    if len(field) or field.attrib != {"type": "int", "value": literal}:
        raise ValueError("Proven PowerOfChaosInfo Id shape changed")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", literal):
        raise ValueError("Proven PowerOfChaosInfo Id shape changed")
    return field

# The original native binary's complete terminal 34-pair map contains precisely these
# counted wide locale keys. Other regional option counts differ and are not substituted.
BELT_SOURCE = "045ae4367cc388fe7931e7baa942ca5c16104f58ac49b2b33a07f286f3419ee2"


def restore_native_belt_link_descriptions(root, raw, counts=None):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    owner = root.find("BeltInfo")
    if owner is None or sha256(raw).hexdigest() != BELT_SOURCE:
        return
    table = owner.find("LinkDescs")
    if owner.attrib != {"type": "Apple::Sdb::BeltInfo"} or table is None:
        raise ValueError("Proven BeltInfo owner shape changed")
    if table.attrib != {"type": "associative_array"} or len(table) != 34:
        raise ValueError("Proven BeltInfo LinkDescs shape changed")
    fields = [belt_link_description(pair) for pair in table]
    for field in fields:
        field.set("type", "wstring")
    if counts is not None:
        counts["native_belt_link_description_utf16"] += len(fields)


def belt_link_description(pair):
    if pair.tag != "item" or pair.attrib != {"type": "pair"} or len(pair) != 2:
        raise ValueError("Proven BeltInfo LinkDescs pair changed")
    key, value = pair
    literal = key.get("value", "")
    if key.tag != "key" or len(key) or key.attrib != {"type": "wstring", "value": literal}:
        raise ValueError("Proven BeltInfo LinkDescs key changed")
    if value.tag != "value" or len(value):
        raise ValueError("Proven BeltInfo LinkDescs value changed")
    if value.attrib != {"type": "float", "value": "Belt.Link." + literal + ".Desc"}:
        raise ValueError("Proven BeltInfo LinkDescs literal changed")
    return value


# Both complete native PeriodInfos maps have the same weekday and four exact entries
# as the source. Only the two JOIN Repeat.Duration empty literals have native i32 zero.
PVP_SOURCE = "26a83002cbd4b44262709acf7e8375381c495ac0bb25a8715f68e373f1889a0f"


def restore_native_pvp_join_durations(root, raw, counts=None):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    owner = root.find("PvpInfo")
    if owner is None or sha256(raw).hexdigest() != PVP_SOURCE:
        return
    tournaments = owner.find("TournamentInfos")
    if owner.attrib != {"type": "Apple::Sdb::PvpInfo"} or tournaments is None:
        raise ValueError("Proven PvpInfo owner changed")
    if tournaments.attrib != {"type": "array"} or len(tournaments) != 2:
        raise ValueError("Proven PvpInfo tournament count changed")
    fields = [
        pvp_join_duration(tournament, weekday)
        for tournament, weekday in zip(tournaments, ("Monday", "Sunday"), strict=True)
    ]
    for field in fields:
        field.set("value", "0")
    if counts is not None:
        counts["native_pvp_join_repeat_duration_zero"] += len(fields)


def pvp_join_duration(tournament, weekday):
    tournament_type = "Apple::Sdb::PvpInfo::TournamentInfo"
    day = tournament.find("StartDayOfWeek")
    table = tournament.find("PeriodInfos")
    if tournament.attrib != {"type": tournament_type} or day is None or table is None:
        raise ValueError("Proven PvpInfo tournament owner changed")
    if day.attrib != {"type": "WeekDays", "value": weekday}:
        raise ValueError("Proven PvpInfo tournament weekday changed")
    if table.attrib != {"type": "associative_array"} or len(table) != 4:
        raise ValueError("Proven PvpInfo period map changed")
    joins = []
    for pair in table:
        key = pair.find("key")
        if key is not None and key.get("value") == "JOIN":
            joins.append(pair)
    if len(joins) != 1:
        raise ValueError("Proven PvpInfo JOIN period changed")
    return pvp_join_repeat(joins[0], tournament_type)


def pvp_join_repeat(pair, tournament_type):
    if pair.tag != "item" or pair.attrib != {"type": "pair"} or len(pair) != 2:
        raise ValueError("Proven PvpInfo JOIN pair changed")
    key, owner = pair
    if key.attrib != {"type": "wstring", "value": "JOIN"} or len(key):
        raise ValueError("Proven PvpInfo JOIN key changed")
    period_type = tournament_type + "::PeriodInfo"
    if owner.attrib != {"type": period_type} or len(owner) != 2:
        raise ValueError("Proven PvpInfo JOIN owner changed")
    day, repeat = owner
    if day.tag != "DateInProgress" or day.attrib != {"type": "int", "value": "7"}:
        raise ValueError("Proven PvpInfo JOIN date changed")
    if repeat.tag != "Repeat" or repeat.attrib != {"type": period_type + "::RepeatInfo"} or len(repeat) != 2:
        raise ValueError("Proven PvpInfo JOIN Repeat changed")
    start, duration = repeat
    if start.tag != "StartAt" or start.attrib != {"type": "wstring", "value": ""}:
        raise ValueError("Proven PvpInfo JOIN StartAt changed")
    if duration.tag != "Duration" or duration.attrib != {"type": "int", "value": ""} or len(duration):
        raise ValueError("Proven PvpInfo JOIN duration changed")
    return duration


def restore_native_catalog_keys(root, raw, counts=None):
    restore_native_battlepass_keys(root, raw, counts)
    restore_native_fixed_npc_show(root, raw, counts)
    restore_native_building_event_rates(root, raw, counts)
    restore_native_power_chaos_ids(root, raw, counts)
    restore_native_belt_link_descriptions(root, raw, counts)
    restore_native_pvp_join_durations(root, raw, counts)
