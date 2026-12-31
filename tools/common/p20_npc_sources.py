"""【模块职责】逐层核实实际 NPC、别名、距离决策与动作定义的来源，不猜客户端动作帧。
【上游入口与下游输出】读取 DBList 注册的明文索引和只读 SQLite，只输出计数和证据边界。
【线程模型与不变量】关联必须是同源文件、正确父表及准确行号；同名动作不跨文件拼接。
【安全修改指南】概率、可见预警和真实受击是不同证据。PlayTime 不能充当命中时刻。"""

import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from math import isfinite
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

from .p18_npc_sources import native_values

GROUPS = ("NpcList", "NamedNpcList", "ActionList")


def registers(xml):
    root = ET.parse(xml / "DBList.xml").getroot()
    registry = {}
    for group in GROUPS:
        pointer = root.find("./DatabaseList/" + group + "FilePath")
        path = "/Database/" + group + ".xml"
        if pointer is None or pointer.get("value") != path:
            raise ValueError("DBList 未明确登记 " + group)
        entries = native_values(ET.parse(xml / (group + ".xml")).getroot(), group)
        registry[group] = [value.partition("|")[::2] for value in entries]
    return registry


def local_path(path):
    if not path.startswith("/Database/") or ".." in PurePosixPath(path).parts:
        raise ValueError("非注册数据库路径")
    return path.removeprefix("/Database/")


def action_sources(entries):
    candidates = defaultdict(set)
    for full_path, alias in entries:
        source = local_path(full_path)
        stem = PurePosixPath(source).stem
        candidates[stem].add(source)
        if alias:
            candidates[alias].add(source)
    return candidates


def positive(value):
    if value is None:
        return False
    try:
        numeric = float(value)
    except ValueError:
        return False
    return isfinite(numeric) and numeric > 0


def actor_map(db, registered, aliases):
    actors, ranks = {}, Counter()
    ids = set()
    source_files = set()
    origins = Counter()
    sql = "SELECT src_file,row_id,Id,Rank,ActionListId FROM Npc WHERE _parent_table IS NULL"
    for source, index, identity, rank, action_list in db.execute(sql):
        if source not in registered:
            origins["named_list_only" if source in aliases else "unregistered"] += 1
            continue
        origins["regular_list"] += 1
        actors[source, str(index)] = action_list
        ids.add(identity)
        ranks[rank] += 1
        source_files.add(source)
    return actors, ranks, ids, source_files, origins


def native_actions(db, registry):
    registered = {local_path(source) for source, _ in registry}
    hits = Counter()
    durations = Counter()
    for src, action, time in db.execute(
        "SELECT src_file,Id,PlayTime FROM ActionInfo WHERE _parent_table IS NULL"
    ):
        if src in registered:
            hits[src, action] += 1
            if positive(time):
                durations[src, action] += 1
    return hits, durations


def band_choices(db, actors, paths, actions, durations):
    bands = {}
    distances = Counter()
    for src, row, parent, distance in db.execute(
        "SELECT src_file,row_id,_parent_row_id,Distance FROM ActionCondition WHERE _parent_table='Npc'"
    ):
        parent_key = src, str(parent)
        if parent_key in actors:
            bands[src, str(row)] = actors[parent_key]
            distances["readable_positive" if positive(distance) else "missing_or_nonpositive"] += 1
    stats = Counter()
    sql = "SELECT src_file,_parent_row_id,ActionId,Probability FROM ProbabilityTable WHERE _parent_table='ActionCondition'"
    for src, parent, action, weight in db.execute(sql):
        band = src, str(parent)
        if band not in bands:
            continue
        stats["registered_weight_rows"] += 1
        if positive(weight):
            stats["positive_weight_rows"] += 1
        candidates = paths.get(bands[band], set())
        if len(candidates) != 1:
            stats["no_unique_registry_path"] += 1
            continue
        key = next(iter(candidates)), action
        if actions[key] != 1:
            stats["no_unique_action_in_selected_file"] += 1
            continue
        stats["unique_action_in_registered_candidate"] += 1
        if durations[key] == 1:
            stats["candidate_with_explicit_positive_playtime"] += 1
    return distances, stats


def inspect(args):
    registry = registers(args.xml)
    regular = {local_path(n) for n, _ in registry["NpcList"]}
    aliases = {local_path(n) for n, _ in registry["NamedNpcList"]}
    path = args.database.resolve(strict=True)
    wal = path.with_name(path.name + "-wal")
    if wal.is_file() and wal.stat().st_size:
        raise ValueError("请使用已稳定关闭或导出的静态快照，不读取活跃 WAL")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        actors, ranks, ids, files, origins = actor_map(db, regular, aliases)
        named = [
            r
            for r in db.execute(
                "SELECT src_file,Id,BaseNpcId FROM NamedNpc WHERE _parent_table IS NULL"
            )
            if r[0] in aliases
        ]
        actions, duration = native_actions(db, registry["ActionList"])
        distances, choices = band_choices(
            db, actors, action_sources(registry["ActionList"]), actions, duration
        )
    return {
        "registry": {key: len(rows) for key, rows in registry.items()},
        "regular_row_origins": {key: origins[key] for key in ("regular_list", "named_list_only", "unregistered")},
        "regular": dict(
            rows=len(actors), distinct_ids=len(ids), represented_files=len(files), ranks=dict(ranks)
        ),
        "named": dict(
            rows=len(named),
            distinct_ids=len({r[1] for r in named}),
            represented_files=len({r[0] for r in named}),
            exact_base_id=sum(r[2] in ids for r in named),
        ),
        "distance_bands": dict(distances),
        "choices": dict(choices),
        "scope": "真实静态关系；候选按登记别名/文件名匹配。动画播放时长不是命中时机，未证明进房 AI、原生预警或双向扣血。",
    }


def command(parsers):
    item = parsers.add_parser(
        "npc-static-intents", help="核对 Npc→距离→权重→动作单一来源，不跨文件猜"
    )
    item.add_argument("--xml", type=Path, required=True)
    item.add_argument("--database", type=Path, required=True)
    item.set_defaults(run=inspect)
