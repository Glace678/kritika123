# 【模块职责】从明文 Stage 提取门、坐标与已登记的连接，并计算预热方向。
# 【上游入口与下游输出】关卡 XML 和本地位置 → 声明的资源引用；不加载任何地图体或脚本。
# 【线程模型与不变量】纯数据查询不改移动权限；方向长度不得改变同一射线的提示结果。
# 【安全修改指南】修改拓扑或浮点判断时，逐表与 Java 查看入口核对近门、背门及远门。

from collections import Counter
from math import cos, hypot, isfinite, radians
from functools import cache


def plain_stage_reader():
    from xml.etree import ElementTree

    class OrdinaryStageTree(ElementTree.TreeBuilder):
        def doctype(self, name, public_id, system_id):
            raise ValueError("Stage XML with a DTD requires the non-expanding lxml reader")

    def read(raw):
        return ElementTree.fromstring(raw, parser=ElementTree.XMLParser(target=OrdinaryStageTree()))
    return read


@cache
def stage_reader():
    """Lookup-only tools never import an XML library; each document still gets its own parser."""
    try:
        from lxml import etree
    except ModuleNotFoundError as error:
        if error.name != "lxml":
            raise
        return plain_stage_reader()

    def read(raw):
        parser = etree.XMLParser(no_network=True, load_dtd=False, resolve_entities=False)
        return etree.fromstring(raw, parser)
    return read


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
    r = stage_reader()(raw)
    kinds = [n.tag for n in r if isinstance(n.tag, str)]
    if r.tag != "allm" or len(kinds) != 1:
        raise ValueError("仅接受一个已知 allm 普通数据根")
    kind = kinds[0]
    if kind == "DatabaseList":
        links = [x.attrib["value"] for x in r.findall("DatabaseList/StageListFilePath") if "value" in x.attrib]
        if links != ["/Database/StageList.xml"]:
            raise ValueError("DBList 未登记指定普通 StageList")
        return {"type": kind, "stage_registry": links[0]}
    if kind == "StageList":
        return {
            "type": kind,
            "entries": [x.get("value", "") for x in r.findall("StageList/item")],
        }
    if kind != "Stage":
        return {"type": kind, "stages": []}
    return {"type": kind, "stages": [inspect_stage(stage) for stage in r.findall("Stage/item")]}


def inspect_stage(stage):
    sectors = []
    gates = []
    for sector in stage.findall("Sectors/item"):
        sector_id = value(sector, "Id")
        sectors.append([sector_id, value(sector, "SectorPath")])
        for gate in sector.findall("WarpGates/item"):
            position = point(gate)
            if position is not None:
                gates.append([sector_id, value(gate, "Id"), *position])
    links = []
    for edge in stage.findall("WarpGateLinkInfos/item"):
        ends = [gate_identity(gate) for gate in edge.findall("Warpgates/item")]
        if len(ends) >= 2 and all(all(end) for end in ends):
            links.append(ends)
    return {"id": value(stage, "Id"), "sectors": sectors, "gates": gates, "links": links}


def gate_identity(gate):
    return [value(gate, tag) for tag in ("StageId", "SectorId", "WarpGateId")]


def stage_entries(meta):
    for key, entry in meta["files"].items():
        for stage in entry["schema"].get("stages", []):
            yield key, stage


def add_routes(routes, groups):
    for ends in groups:
        gates = list(map(tuple, ends))
        for gate in gates:
            routes.setdefault(gate, set()).update(other for other in gates if other != gate)


def graph(meta):
    routes = {}
    points = {}
    refs = {}
    files = {}
    for key, stage in stage_entries(meta):
        stage_id = stage["id"]
        files.setdefault(stage_id, set()).add(key)
        for sector, path in stage["sectors"]:
            refs.setdefault((stage_id, sector), set()).add(path)
        for sector, gate, x, z in stage["gates"]:
            points.setdefault((stage_id, sector, gate), set()).add((x, z))
        add_routes(routes, stage["links"])
    return routes, points, refs, files


def gate_position(meta, stage, sector, gate):
    positions = {
        (x, z)
        for _, row in stage_entries(meta) if row["id"] == stage
        for sec, label, x, z in row["gates"] if sec == sector and label == gate
    }
    if len(positions) != 1:
        raise ValueError("该门位置不存在或不唯一")
    return positions.pop()


def gate_targets(meta, current):
    targets = set()
    source = list(current)  # Stored JSON uses lists; in-process callers can supply tuples.
    for _, row in stage_entries(meta):
        for ends in row["links"]:
            if source in ends or current in ends:
                targets.update(tuple(end) for end in ends)
    targets.discard(current)
    return targets


def destination_refs(meta, destinations):
    ids = {stage for stage, _, _ in destinations}
    sectors = {(stage, sector) for stage, sector, _ in destinations}
    files, refs = {}, {}
    for key, row in stage_entries(meta):
        stage = row["id"]
        if stage not in ids:
            continue
        files.setdefault(stage, set()).add(key)
        for sector, path in row["sectors"]:
            pair = stage, sector
            if pair in sectors:
                refs.setdefault(pair, set()).add(path)
    return refs, files


def linked_resources(meta, current):
    targets = gate_targets(meta, current)
    refs, files = destination_refs(meta, targets)
    result = []
    for sid, sec, tid in sorted(targets):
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
    return result


def unit_vector(x, z):
    scale = max(abs(x), abs(z))
    x, z = x / scale, z / scale
    length = hypot(x, z)
    return x / length, z / length


def heading_dot(dx, dz, vx, vz, distance):
    if not distance:
        return 1.0
    # Normalize first: a finite product can still round away an entire component near zero.
    ux, uz = unit_vector(dx, dz)
    gx, gz = unit_vector(vx, vz)
    return max(-1.0, min(1.0, ux * gx + uz * gz))


def hint(meta, stage, sector, gate, x, z, dx, dz):
    if not all(map(isfinite, (x, z, dx, dz))) or hypot(dx, dz) == 0:
        raise ValueError("需要有限位置与非零方向")
    gx, gz = gate_position(meta, stage, sector, gate)
    vx, vz = gx - x, gz - z
    distance = hypot(vx, vz)
    if not isfinite(distance):
        raise ValueError("门距离超出可表示范围")
    dot = heading_dot(dx, dz, vx, vz, distance)
    eligible = distance < 25.0 and dot > cos(radians(35))
    return {
        "eligible": eligible,
        "gate_position": [gx, gz],
        "distance_source_units": distance,
        "heading_dot": dot,
        "declared_destinations": linked_resources(meta, (stage, sector, gate)) if eligible else [],
        "map_bodies_loaded": 0,
        "movement_authority": False,
    }


def inventory(meta):
    kinds = Counter()
    listed_paths = 0
    sectors = gates = links = definitions = 0
    maps = set()
    ids = set()
    for entry in meta["files"].values():
        x = entry["schema"]
        kinds[x["type"]] += 1
        if x["type"] == "StageList":
            listed_paths += len(x["entries"])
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
        "stage_list_entries": listed_paths,
        "distinct_sector_map_ref_strings": len(maps),
        "sector_rows": sectors,
        "gate_positions": gates,
        "declared_link_groups": links,
        "map_bodies_loaded": 0,
    }


def destination_files(targets, files, refs):
    for stage, sector, gate in sorted(targets):
        for key in sorted(files.get(stage, ())):
            for path in sorted(refs.get((stage, sector), ())):
                yield stage, sector, gate, key, path


def gate_lines(meta):
    routes, points, refs, files = graph(meta)
    yield "P18_STAGE_GATE_HINTS_V1"
    for source, targets in sorted(routes.items()):
        coords = points.get(source, set())
        if len(coords) != 1:
            continue
        x, z = next(iter(coords))
        for destination in destination_files(targets, files, refs):
            fields = (*source, repr(x), repr(z), *destination)
            if any(any(c in value for c in "\r\n\t") for value in fields):
                raise ValueError("表字段不能包括行列分隔符")
            yield "\t".join(fields)
