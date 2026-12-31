# 【模块职责】把关卡服务器的扇区和波次摘要与原始预热双层记录合并，生成可查询的两级需求。
# 【上游入口与下游输出】上游为原库校验后的分层、同版图和资源清单；输出按地图、初始模型、候选模型及声明引用分项记录。
# 【线程模型与不变量】只用 SHA 绑定后对应到当前虚拟资源表，拒绝歧义表项。原稿遗漏的初始模型也必须列入，不假定暴露时刻。
# 【安全修改指南（供人类与轻量 AI 阅读）】先跑 test_zenith_preload_schedule.py；所有数量指实际数据记录或去重键，不能解释为可见性或帧率。

from collections import Counter
from dataclasses import dataclass, field
from hashlib import sha256
import json

from zenith_preload import HEAD, TAIL
from zenith_preload_graph import catalog, resource_key
from zenith_preload_idle import bind_idle, connect
from zenith_preload_sdb import decode_stage, joined, require, stage_hash
from zenith_preload_store import INDEX, PRELOAD, STAGES, by_key, reader, sha, signature


def token(text):
    return sha256(text.encode("utf-8")).hexdigest()


def capacities(sizes):
    linked = {}
    for name, length in sizes.items():
        if name.endswith((".modelinfo", ".exportedmap")) and length is not None:
            key = token(name)
            require(key not in linked, "asset digest collision")
            linked[key] = name
    return linked


def validate_graph(root, selected, pair):
    require(root["scope"] == "stage-prefix+npc-model-prefix-v1", "wrong source")
    require(root["inputs"]["StageList.db"] == pair["inputs"]["stages"], "different StageList")
    graph = root["stages"]
    covered = set(selected)
    missing = set(pair["index_without_preload"])
    require(not covered.intersection(missing) and set(graph) == covered | missing, "omitted stage")
    for name, data in graph.items():
        require(data["key"] == stage_hash(name), "invalid SDBM stage key")
        require(data["start"] in data["sectors"], "missing entry")
    return graph


def layers(stores, graph, entry):
    key = graph["key"]
    require(entry["entry"] == graph["start"], "different starting sector")
    a = by_key(stores[0], STAGES, key)
    b = by_key(stores[1], STAGES, key)
    require(signature(key, a) == entry["preview"] and signature(key, b) == entry["later"], "changed pair")
    sectors = joined(decode_stage(a), decode_stage(b), graph["start"])
    require({s.name for s in sectors} == set(graph["sectors"]), "different sector set")
    return sectors


def counted(values):
    require(isinstance(values, dict), "bad dependency set")
    for name, count in values.items():
        require(isinstance(name, str) and len(name) == 64, "wrong digest shape")
        require(type(count) is int and 0 < count <= 1048576, "wrong actor count")
    return sum(values.values())


def declared(sector, counts):
    entries = set()
    for path in sector.resources():
        if not path:
            counts["blank"] += 1
            continue
        try:
            entries.add(resource_key(path))
        except ValueError:
            counts["invalid"] += 1
    return entries


@dataclass
class Provision:
    entry: set = field(default_factory=set)
    later: set = field(default_factory=set)
    counts: Counter = field(default_factory=Counter)
    maps: set = field(default_factory=set)
    start_waves: set = field(default_factory=set)


def model_set(zone, group, linked, declared_keys, counts):
    models = set()
    counts["missing_" + group] += counted(zone["absent_" + group])
    counts["bound_" + group] += counted(zone[group])
    for digest, count in zone[group].items():
        key = linked.get(digest)
        if key is None:
            counts["unmapped_" + group] += count
            continue
        require(key.endswith(".modelinfo"), "non-model actor")
        if key not in declared_keys:
            counts["not_preloaded_" + group] += count
        models.add(key)
    return models


def route(graph, sectors, linked, idle=None, book=None, stage=None):
    result = Provision()
    for sector in sectors:
        zone = graph["sectors"][sector.name]
        prior = result.counts.copy() if book is not None else None
        keys = declared(sector, result.counts)
        initial = model_set(zone, "initial", linked, keys, result.counts)
        waves = model_set(zone, "waves", linked, keys, result.counts)
        resource = linked.get(zone["map"])
        require(resource and resource.endswith(".exportedmap"), "missing terrain")
        if idle is not None and resource in idle[0]:
            models = idle[0][resource]
            initial.update(bind_idle(models, initial, idle[1], keys, result.counts))
        if book is not None:
            book.collect(stage, sector.name, resource, initial, waves, result.counts - prior)
        result.maps.add(resource)
        result.counts["sectors"] += 1
        if sector.name == graph["start"]:
            result.entry.add(resource)
            result.entry.update(initial)
            result.start_waves.update(waves)
        else:
            result.later.add(resource)
            result.later.update(initial)
        result.later.update(waves)
        result.later.update(keys)
    result.later.difference_update(result.entry)
    require(result.entry, "no bound entry assets")
    return result


def quantity(keys, sizes):
    known = [sizes[n] for n in keys if sizes.get(n) is not None]
    digest = token("\0".join(sorted(keys)))
    return dict(count=len(keys), known=len(known), direct_bytes=sum(known), sha256=digest)


def idle_assets(opts, head, pair, document, names, meta, queue):
    # 从预览的逐行签名重新校验；每个映射都必须能在本次关卡图中独立定位。
    source_sha = document["inputs"]["NpcList.db"]
    idle = connect(head, pair["idle_opaque"], opts.sdb / "NpcList.db", source_sha, meta, queue)
    authored = set()
    for graph in document["stages"].values():
        authored.update(zone["map"] for zone in graph["sectors"].values())
    observed = {token(name) for name in idle}
    require(observed <= authored, "idle map not in the verified stage graph")
    meta["stage_maps_without_idle"] = len(authored - observed)
    return idle, frozenset(names.values())


def build_schedules(opts, idle_summary=None, global_queue=None, book=None):
    if idle_summary is None:
        idle_summary = {}
    if global_queue is None:
        global_queue = set()
    require(not global_queue, "expected an empty global request set")
    path = opts.preview_out
    pair = json.loads((path / "preload-check.json").read_bytes())
    require(sha(opts.inventory) == pair["inputs"]["inventory"], "different archive")
    require(sha(opts.sdb / "StageList.db") == pair["inputs"]["stages"], "stage table changed")
    raw = opts.handoff.read_bytes()
    document = json.loads(raw)
    require(sha(opts.sdb / "NpcList.db") == document["inputs"]["NpcList.db"], "NPC records changed")
    entries = {s["id"]: s for s in pair["stages"]}
    require(len(entries) == len(pair["stages"]), "repeated preloaded stage")
    graph = validate_graph(document, entries, pair)
    if book is not None:
        book.bind(opts.portal_table, opts.portal_sha256, sha256(raw).hexdigest(), graph)
    sizes = catalog(opts.inventory)
    names = capacities(sizes)
    with reader(path / HEAD, PRELOAD) as head, reader(path / TAIL, (STAGES,)) as tail:
        idle = idle_assets(opts, head, pair, document, names, idle_summary, global_queue)
        idle_summary["global_catalog"] = quantity(global_queue, sizes)
        with reader(opts.sdb / "StageList.db", (INDEX,)) as source:
            yield from scheduled_rows(graph, entries, (head, tail), source, names, idle, book, sizes)


def scheduled_rows(graph, entries, stores, source, names, idle, book, sizes):
    for name, row in graph.items():
        check_source_row(row, source)
        if name not in entries:
            continue
        sectors = layers(stores, row, entries[name])
        yield name, route(row, sectors, names, idle, book, name), sizes


def check_source_row(row, source):
    blob = by_key(source, INDEX, row["key"])
    require(sha256(blob).hexdigest() == row["sha256"], "graph source row differs")
