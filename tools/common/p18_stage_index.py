"""只解析普通 Stage 配置中的 ID、扇区、门位置及已有声明连接；不加载地图体、脚本或修改移动权限。"""

from collections import Counter
from math import cos, hypot, isfinite, radians


def value(node, tag):
    c = node.find(tag)
    return c.get("value", "") if c is not None else ""


def point(row):
    nums = value(row, "Position").strip("()").split(",")
    if len(nums) != 2:
        return None
    x, z = map(float, nums)
    return (x, z) if isfinite(x) and isfinite(z) else None


def inspect(raw):
    from lxml import etree as E

    r = E.fromstring(
        raw, E.XMLParser(no_network=True, load_dtd=False, resolve_entities=False)
    )
    kinds = [n.tag for n in r if isinstance(n.tag, str)]
    if r.tag != "allm" or len(kinds) != 1:
        raise ValueError("仅接受一个已知 allm 普通数据根")
    kind = kinds[0]
    rows = []
    if kind == "DatabaseList":
        links = r.xpath("DatabaseList/StageListFilePath/@value")
        if links != ["/Database/StageList.xml"]:
            raise ValueError("DBList 未登记指定普通 StageList")
        return {"type": kind, "stage_registry": links[0]}
    if kind == "StageList":
        return {
            "type": kind,
            "entries": [x.get("value", "") for x in r.findall("StageList/item")],
        }
    if kind != "Stage":
        return {"type": kind, "stages": rows}
    for s in r.findall("Stage/item"):
        gates = []
        links = []
        sectors = []
        for sec in s.findall("Sectors/item"):
            sector = value(sec, "Id")
            sectors.append([sector, value(sec, "SectorPath")])
            for gate in sec.findall("WarpGates/item"):
                loc = point(gate)
                if loc is not None:
                    gates.append([sector, value(gate, "Id"), *loc])
        for edge in s.findall("WarpGateLinkInfos/item"):
            ends = [
                [value(x, "StageId"), value(x, "SectorId"), value(x, "WarpGateId")]
                for x in edge.findall("Warpgates/item")
            ]
            if len(ends) >= 2 and all(all(e) for e in ends):
                links.append(ends)
        rows.append(
            {"id": value(s, "Id"), "sectors": sectors, "gates": gates, "links": links}
        )
    return {"type": kind, "stages": rows}


def graph(meta):
    routes = {}
    points = {}
    refs = {}
    files = {}
    for key, entry in meta["files"].items():
        for s in entry["schema"].get("stages", []):
            sid = s["id"]
            files.setdefault(sid, set()).add(key)
            for sec, path in s["sectors"]:
                refs.setdefault((sid, sec), set()).add(path)
            for sec, tid, x, z in s["gates"]:
                points.setdefault((sid, sec, tid), set()).add((x, z))
            for ends in s["links"]:
                ts = list(map(tuple, ends))
                for p in ts:
                    routes.setdefault(p, set()).update(q for q in ts if q != p)
    return routes, points, refs, files


def reach(meta, stage, sector, gate):
    routes, points, refs, files = graph(meta)
    current = (stage, sector, gate)
    loc = points.get(current, set())
    if len(loc) != 1:
        raise ValueError("该门位置不存在或不唯一")
    result = []
    for sid, sec, tid in sorted(routes.get(current, set())):
        paths = sorted(files.get(sid, set()))
        maps = sorted(refs.get((sid, sec), set()))
        result.append(
            {
                "stage": sid,
                "sector": sec,
                "gate": tid,
                "stage_xml": paths,
                "map_refs": maps,
            }
        )
    return loc.pop(), result


def hint(meta, stage, sector, gate, x, z, dx, dz):
    if not all(map(isfinite, (x, z, dx, dz))) or hypot(dx, dz) == 0:
        raise ValueError("需要有限位置与非零方向")
    (gx, gz), nexts = reach(meta, stage, sector, gate)
    vx, vz = gx - x, gz - z
    distance = hypot(vx, vz)
    dot = (dx * vx + dz * vz) / (hypot(dx, dz) * distance) if distance else 1.0
    eligible = distance < 25.0 and dot > cos(radians(35))
    return {
        "eligible": eligible,
        "gate_position": [gx, gz],
        "distance_source_units": distance,
        "heading_dot": dot,
        "declared_destinations": nexts if eligible else [],
        "map_bodies_loaded": 0,
        "movement_authority": False,
    }


def inventory(meta):
    kinds = Counter()
    paths = []
    sectors = gates = links = definitions = 0
    maps = set()
    ids = set()
    for entry in meta["files"].values():
        x = entry["schema"]
        kinds[x["type"]] += 1
        if x["type"] == "StageList":
            paths = x["entries"]
        for s in x.get("stages", []):
            definitions += 1
            ids.add(s["id"])
            sectors += len(s["sectors"])
            gates += len(s["gates"])
            links += len(s["links"])
            maps.update(y[1] for y in s["sectors"] if y[1])
    return {
        "root_types": dict(kinds),
        "stage_definition_rows": definitions,
        "distinct_stage_ids": len(ids),
        "stage_list_entries": len(paths),
        "distinct_sector_map_ref_strings": len(maps),
        "sector_rows": sectors,
        "gate_positions": gates,
        "declared_link_groups": links,
        "map_bodies_loaded": 0,
    }


def gate_lines(meta):
    routes, points, refs, files = graph(meta)
    yield "P18_STAGE_GATE_HINTS_V1"
    for source, targets in sorted(routes.items()):
        coords = points.get(source, set())
        if len(coords) != 1:
            continue
        x, z = next(iter(coords))
        for sid, sec, tid in sorted(targets):
            for key in sorted(files.get(sid, set())):
                for path in sorted(refs.get((sid, sec), set())):
                    fields = (*source, repr(x), repr(z), sid, sec, tid, key, path)
                    if any(any(c in v for c in "\r\n\t") for v in fields):
                        raise ValueError("表字段不能包括行列分隔符")
                    yield "\t".join(fields)
