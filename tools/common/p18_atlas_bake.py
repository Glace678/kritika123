# 【模块职责】将本机明文 Stage 缓存变为扇区图册。
# 【上游入口与下游输出】原文只读，另写新 SQLite，不改缓存。
# 【线程模型与不变量】单线程按来源/原序写入，发布前校验。
# 【安全修改指南】只加有原始来源的字段，不猜通行条件。
"""把合法明文 Stage 元数据烘为本机只读图册。连续点只连相邻，不闭合，不推断地图实体或通行。"""

from collections import Counter
from contextlib import closing
import json
from math import isfinite
from pathlib import Path
import sqlite3
import tempfile
from lxml import etree as E
from .p18_stage_index import value, point
from .p18_stage_store import Store

FMT = "P18-STAGE-ATLAS-1"
SQL = """
create table info(key text primary key, value text not null);
create table registry(seq integer primary key, resource text not null);
create table stage(id integer primary key, resource text not null, ordinal integer not null, label text not null, registered integer not null, unique(resource,ordinal));
create table sector(id integer primary key, stage integer not null references stage, ordinal integer not null, label text not null, mapref text not null, pts text not null, doors text not null, unique(stage,ordinal));
create table endpoint(stage integer not null references stage, groupno integer not null, stagelabel text not null, sectorlabel text not null, doorlabel text not null);
create index sector_by_stage on sector(stage,label);
create index endpoint_by_stage on endpoint(stage,sectorlabel,doorlabel);
"""


def root(raw):
    return E.fromstring(
        raw, E.XMLParser(no_network=True, load_dtd=False, resolve_entities=False)
    )


def registry(store):
    db = root(store.read("database/dblist.xml"))
    if db.xpath("DatabaseList/StageListFilePath/@value") != ["/Database/StageList.xml"]:
        raise ValueError("DBList 没有指向登记表")
    return root(store.read("database/stagelist.xml")).xpath("StageList/item/@value")


def pair(text):
    p = tuple(map(float, text.strip("()").split(",")))
    if len(p) != 2 or not all(map(isfinite, p)):
        raise ValueError("普通点必须恰有两个有限坐标")
    return p


def dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def write_sectors(db, sid, stage):
    for order, sec in enumerate(stage.findall("Sectors/item")):
        pts = [pair(i.attrib["value"]) for i in sec.findall("SectorLimitPoints/item")]
        doors = [
            [value(d, "Id"), *p]
            for d in sec.findall("WarpGates/item")
            if (p := point(d)) is not None
        ]
        db.execute(
            "insert into sector(stage,ordinal,label,mapref,pts,doors) values(?,?,?,?,?,?)",
            (
                sid,
                order,
                value(sec, "Id"),
                value(sec, "SectorPath"),
                dump(pts),
                dump(doors),
            ),
        )


def write_links(db, sid, stage):
    for group, edge in enumerate(stage.findall("WarpGateLinkInfos/item")):
        targets = [
            (value(e, "StageId"), value(e, "SectorId"), value(e, "WarpGateId"))
            for e in edge.findall("Warpgates/item")
        ]
        db.executemany(
            "insert into endpoint values (?,?,?,?,?)",
            [(sid, group, *t) for t in targets],
        )


def write_stage(db, store, paths):
    names = {p.strip("/").casefold() for p in paths}
    for key, entry in sorted(store.meta["files"].items()):
        if entry["schema"].get("type") != "Stage":
            continue
        for ord_, stage in enumerate(root(store.read(key)).findall("Stage/item")):
            sid = db.execute(
                "insert into stage(resource,ordinal,label,registered) values(?,?,?,?)",
                (key, ord_, value(stage, "Id"), int(key in names)),
            ).lastrowid
            write_sectors(db, sid, stage)
            write_links(db, sid, stage)


def populate(db, store):
    db.executescript(SQL)
    paths = registry(store)
    db.executemany("insert into registry values(?,?)", enumerate(paths))
    write_stage(db, store, paths)
    vals = {"format": FMT, "cache_generation": store.folder.name, "map_bodies": 0}
    db.executemany(
        "insert into info values(?,?)", [(k, dump(v)) for k, v in vals.items()]
    )
    db.commit()
    if db.execute("pragma integrity_check").fetchone()[0] != "ok":
        raise ValueError("图册写入校验失败")


def bake(cache, output):
    from .p18_atlas_query import inventory, open_atlas

    output = Path(output)
    if output.exists():
        raise ValueError("另选新的图册输出；不覆盖已有文件")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as staging:
        path = Path(staging) / "atlas.db"
        with Store(cache) as store, closing(sqlite3.connect(path)) as db:
            populate(db, store)
        with open_atlas(path) as db:
            result = inventory(db)
        path.rename(output)
    return result
