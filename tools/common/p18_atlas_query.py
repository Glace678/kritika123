# 【模块职责】读取独立来源的图册和显式链接。
# 【上游入口与下游输出】CLI/工坊输入行号，返回有出处的展示行。
# 【线程模型与不变量】只读连接，标签不代替原始唯一键。
# 【安全修改指南】歧义与缺失去向不翻页，绝不改变权限。
"""查询固定格式普通图册；点击连线只翻页，重复 stage 标识按原来源与行号区分。"""

from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
from .p18_atlas_bake import FMT


@contextmanager
def open_atlas(path):
    with closing(
        sqlite3.connect(Path(path).resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if db.execute("select value from info where key='format'").fetchone()[
            0
        ] != json.dumps(FMT):
            raise ValueError("不是本期图册")
        yield db


def inventory(db):
    sql = """
        select registry.*, definitions.*, areas.sectors, areas.original_points,
               areas.source_positioned_gates, links.declared_link_groups,
               areas.distinct_map_references
        from (
            select count(*) registry_entries,
                   count(case when lower(resource) like '/database/village/%' then 1 end) registry_village_refs,
                   count(case when lower(resource) like '/database/stage/%' then 1 end) registry_stage_refs
            from registry
        ) registry
        cross join (
            select count(*) definitions, count(distinct label) distinct_stage_ids,
                   sum(registered) registered_definitions
            from stage
        ) definitions
        cross join (
            select count(*) sectors, sum(json_array_length(pts)) original_points,
                   sum(json_array_length(doors)) source_positioned_gates,
                   count(distinct case when mapref!='' then mapref end) distinct_map_references
            from sector
        ) areas
        cross join (
            select count(*) declared_link_groups from (select distinct stage,groupno from endpoint)
        ) links
    """
    query = db.execute(sql)
    result = dict(zip((column[0] for column in query.description), query.fetchone(), strict=True))
    return {**result, "map_bodies": 0, "movement_changes": False}


def stages(db):
    q = "select s.id,s.label,s.resource,s.ordinal,s.registered,count(t.id) sectors from stage s left join sector t on t.stage=s.id group by s.id order by s.label,s.resource,s.ordinal"
    return [dict(r) for r in db.execute(q)]


def stage(db, sid):
    r = db.execute("select * from stage where id=?", (sid,)).fetchone()
    if r is None:
        raise KeyError("无此独立来源行")
    items = db.execute(
        "select id,ordinal,label from sector where stage=? order by ordinal", (sid,)
    )
    return {**dict(r), "sectors": [dict(x) for x in items]}


def destinations(db, sec, doors):
    labels = {door[0] for door in doors}
    if not labels:
        return {}
    q = """select distinct a.doorlabel,e2.stagelabel,e2.sectorlabel,e2.doorlabel
    from endpoint a join endpoint e2 on e2.stage=a.stage and e2.groupno=a.groupno
    where a.stage=? and a.stagelabel=? and a.sectorlabel=?
    and (e2.stagelabel != a.stagelabel or e2.sectorlabel != a.sectorlabel or e2.doorlabel != a.doorlabel)
    order by a.doorlabel,e2.stagelabel,e2.sectorlabel,e2.doorlabel"""
    groups = {}
    for door, stage_label, sector_label, gate in db.execute(
        q, (sec["stage"], sec["stage_label"], sec["label"])
    ):
        if door in labels:
            groups.setdefault(door, []).append(target(db, sec, stage_label, sector_label, gate))
    return groups


def target(db, src, sl, tl, dl):
    # 原组内引用优先留在同一来源行；不擅自选择不同包中同名 ID。
    if sl == src["stage_label"]:
        rows = db.execute(
            "select id,doors from sector where stage=? and label=?", (src["stage"], tl)
        )
    else:
        rows = db.execute(
            "select t.id,t.doors from sector t join stage s on s.id=t.stage where s.label=? and t.label=?",
            (sl, tl),
        )
    hits = [r["id"] for r in rows if any(t[0] == dl for t in json.loads(r["doors"]))]
    return {"stage": sl, "sector": tl, "gate": dl, "matching_sector_rows": hits}


def sector(db, sid):
    q = "select t.*,s.label stage_label,s.registered,s.resource from sector t join stage s on s.id=t.stage where t.id=?"
    r = db.execute(q, (sid,)).fetchone()
    if r is None:
        raise KeyError("无此扇区来源行")
    sec = dict(r)
    pts = json.loads(sec.pop("pts"))
    doors = json.loads(sec.pop("doors"))
    links = destinations(db, sec, doors)
    return {
        **sec,
        "points": pts,
        "closed_in_source": bool(pts and pts[0] == pts[-1]),
        "gates": [
            {"label": d, "point": [x, z], "destinations": links.get(d, [])}
            for d, x, z in doors
        ],
        "map_bodies": 0,
        "authorizes_movement": False,
    }
