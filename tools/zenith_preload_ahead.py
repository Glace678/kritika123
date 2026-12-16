# 【模块职责】从关卡与预加载双层记录生成只读请求；按出生优先、后台延后顺序从本地 CHD 包解压并验真。
# 【上游入口与下游输出】上游是原版双库、独立扇区图、双层预览与本地素材目录。输出每关计数、散列、缺失项和实际读取序列。
# 【线程模型与不变量】同一阶段两条有界队列，出生请求完成后才派发延后任务。目录不全必须注明；不进入 D3D9，不安装。
# 【安全修改指南（供人类与轻量 AI 阅读）】运行 test_zenith_preload_schedule.py。补充 HUD、角色与子资源前不得把任何直连比例写作首帧减载。

import argparse
from copy import copy
import json
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from p9_turbo_v5_mapload_compiler import PRIVATE_TYPES, asset_index
from zenith_preload_actors import ActorGraph
from zenith_preload_cache_plan import build_cache
from zenith_actor_tables import actor_table
from zenith_map_depot import merge, original_sha, supplied
from zenith_preload_class import avatar, merge_profile
from zenith_preload_schedule import build_schedules, quantity, require
from zenith_preload_store import sha
from zenith_portal_audit import receipt
from zenith_portal_book import PortalBook
from zenith_preload_graph import catalog as inventory_sizes
from zenith_portal_trace import replay


def entry_stats(plan, sizes):
    return dict(entry=quantity(plan.entry, sizes), later=quantity(plan.later, sizes),
                maps=len(plan.maps), counts=dict(plan.counts))


def prepare(args, global_queue=None, book=None):
    actors = None
    if getattr(args, "actors", None) is not None:
        actors = ActorGraph(args.actors)
    totals = Counter()
    requested = {}
    stats = {}
    distinct = set()
    chosen = None
    details = {"selected": None}
    if args.avatar is not None:
        pair = json.loads((args.preview_out / "preload-check.json").read_bytes())
        chosen, details = avatar(args.class_xml, args.sdb, args.preview_out, args.avatar, pair)
    idle = {}
    for stage, plan, sizes in build_schedules(args, idle, global_queue, book):
        if chosen is not None:
            merge_profile(plan, chosen)
        if actors is not None:
            actors.apply(plan, sizes)
        if book is not None:
            book.expand(stage, actors, sizes)
        totals.update(plan.counts)
        distinct.update(plan.maps)
        stats[stage] = entry_stats(plan, sizes)
        if stage in args.exercise:
            requested[stage] = plan
    require(requested.keys() == set(args.exercise), "unknown stage to exercise")
    result = dict(stages=stats, totals=dict(totals), referenced_maps=len(distinct))
    result["class_profile"] = details
    result["idle"] = idle
    if actors is not None:
        result["actor_graph"] = actors.audit()
    return result, requested


def cached_files(cache_root, resource, maps=None):
    index, _, _ = asset_index(resource, PRIVATE_TYPES | {".xml"})
    merge(index, maps)
    keys = (cache_root / "keys.txt").read_text(encoding="utf-8").splitlines()
    require(0 < len(set(keys)) == len(keys) <= 20000, "ambiguous cache keys")
    require(set(keys) <= index.keys(), "cache contains unknown files")
    for key in keys:
        if key.endswith(".xml"):
            require(actor_table(key), "unknown actor XML in verified pack")
    return {key: index[key] for key in keys}


def verified_request(cache, key, sources):
    data = cache.read(key)
    digest = sha256(data).hexdigest()
    require(original_sha(sources[key]) == digest, "cache source changed")
    return [key, len(data), digest]


def read_group(pool, cache, keys, sources):
    entries = []
    available = sorted(keys & sources.keys())
    start = time.perf_counter_ns()
    for n in range(0, len(available), 2):
        batch = available[n:n + 2]
        jobs = [pool.submit(verified_request, cache, key, sources) for key in batch]
        entries.extend(job.result() for job in jobs)
    elapsed = time.perf_counter_ns() - start
    evidence = json.dumps(entries, ensure_ascii=True, separators=(",", ":")).encode()
    return dict(wall_with_source_check_ns=elapsed, read=len(entries), bytes=sum(v[1] for v in entries),
                unresolved_in_cache=len(keys) - len(entries), ordered_sha256=sha256(evidence).hexdigest())


def verify_global(pool, cache, sources, requested, queue):
    seen = set()
    for plan in requested.values():
        seen.update(plan.entry)
        seen.update(plan.later)
    available = sources.keys()
    covered = queue & seen & available
    # 这是本批次已经校验的键，并非显存驻留承诺；不得跳过之前未实际取出的项。
    result = read_group(pool, cache, queue - covered, sources)
    result["distinct_in_stages"] = len(covered)
    result["distinct_after_batch"] = len(covered) + result["read"]
    actual = result["distinct_after_batch"] + result["unresolved_in_cache"]
    require(actual == len(queue), "global request accounting drift")
    return result


def run_order(cache, sources, requested, global_work=None):
    results = {}
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="warmup") as pool:
        for name, plan in requested.items():
            missing = plan.entry.difference(sources)
            require(not (missing & plan.maps), "entry map not in verified pack")
            head = read_group(pool, cache, plan.entry, sources)
            tail = read_group(pool, cache, plan.later, sources)
            results[name] = dict(entry=head, later=tail, scope="verified, directly available requests")
        if global_work is not None:
            queue, report_data = global_work
            report_data.update(verify_global(pool, cache, sources, requested, queue))
    return results


def open_verified_cache(path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from kritika_client_toolkit.fast_streaming.chd_pack import ResourceCache
    finally:
        sys.path.pop(0)
    return ResourceCache(path)


def exercise(args, requested, global_work=None, portals=None):
    sources = cached_files(args.cache, args.resource, getattr(args, "map_inputs", None))
    with open_verified_cache(args.cache) as cache:
        ordered = run_order(cache, sources, requested, global_work)
        if portals is not None:
            book, output = portals
            output["portal_replay"] = replay(args, book, cache, sources)
        return ordered


def full_portal_inventory(args):
    # --exercise 是选定时序的测试入口，静态盘点必须从完整的预载表取关卡集。
    args = copy(args)
    pair = json.loads((args.preview_out / "preload-check.json").read_bytes())
    args.exercise = sorted(item["id"] for item in pair["stages"])
    book = PortalBook(args.exercise)
    _, requested = prepare(args, set(), book)
    sources = cached_files(args.cache, args.resource, getattr(args, "map_inputs", None))
    with open_verified_cache(args.cache) as cache, ThreadPoolExecutor(max_workers=2) as pool:
        require(cache.index.total == len(sources), "cache key inventory differs")
        tested = read_group(pool, cache, set(sources), sources)
    require(tested["read"] == len(sources) and tested["unresolved_in_cache"] == 0, "incomplete source check")
    result = receipt(book, requested, set(sources), inventory_sizes(args.inventory))
    result["verified_cache"] = tested
    result["table_sha256"] = args.portal_sha256
    result["handoff_sha256"] = sha(args.handoff)
    return result


def report_body(args):
    if getattr(args, "portal_audit", False):
        return full_portal_inventory(args)
    global_queue = set()
    book = None
    if getattr(args, "portal_events", None):
        book = PortalBook(args.exercise)
    result, chosen = prepare(args, global_queue, book)
    result["handoff_sha256"] = sha(args.handoff)
    result["scope"] = "offline map and direct actor references, not a complete visibility graph"
    result["not_measured"] = [
        "equipped avatar and current pose", "HUD", "all descendants", "GPU uploads", "first rendered frame"
    ]
    if "actor_graph" in result:
        result["scope"] = "entry terrain and static actor closure; dynamic appearance is unresolved"
    if getattr(args, "build_cache", None):
        result["cache_build"] = build_cache(args, chosen, global_queue)
    if chosen:
        background = {}
        events = None
        if book is not None:
            events = book, result
        result["exercise"] = exercise(args, chosen, (global_queue, background), events)
        result["global_background"] = background
    result["stage_count"] = len(result["stages"])
    return result


def report(args):
    args = copy(args)
    args.map_inputs = supplied(args)
    result = report_body(args)
    if args.map_inputs:
        result["map_source"] = dict(offered=len(args.map_inputs), selection_sha256=args.map_proof)
    return result


def options(parser):
    parser.add_argument("--sdb", type=Path, required=True)
    parser.add_argument("--handoff", type=Path, required=True)
    parser.add_argument("--preview-out", type=Path, required=True)
    parser.add_argument("--map-depot", type=Path, help="optional private compressed terrain sources")
    parser.add_argument("--map-proof", help="expected SHA-256 of the separate terrain source receipt")
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--exercise", action="append", default=[])
    parser.add_argument("--actors", type=Path, help="AppleMain folder for model and mesh declarations")
    parser.add_argument("--avatar", type=int)
    parser.add_argument("--class-xml", type=Path)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--build-cache", choices=("stored", "lz4"), help="build a new verified external pack")
    parser.add_argument("--cache-block-limit", type=int,
                        help="warmup.blk bytes including alignment, not the index")
    parser.add_argument("--resource", type=Path)
    parser.add_argument("--portal-table", type=Path, help="offline portal suggestions for the same handoff")
    parser.add_argument("--portal-sha256", help="independently checked portal table SHA-256")
    parser.add_argument("--portal-events", type=Path, help="paced JSONL crossing input")
    parser.add_argument("--portal-audit", action="store_true", help="verify a cache against every door; no timing")
    parser.add_argument("--portal-budget", type=int, default=64 << 20, help="decoded resource byte ceiling")
    parser.add_argument("--report", type=Path, required=True)
    parser.set_defaults(handler=run, parser=parser)


def validate(args):
    parser = args.parser
    folder = getattr(args, "map_depot", None)
    if (folder is None) != (getattr(args, "map_proof", None) is None):
        parser.error("supply terrain sources and the expected receipt digest together")
    if folder is not None and not (args.exercise or getattr(args, "portal_audit", False)):
        parser.error("terrain sources require a cache exercise or portal audit")
    portal = args.portal_events, args.portal_sha256, args.portal_table
    if getattr(args, "portal_audit", False):
        if args.portal_events or args.exercise or args.build_cache:
            parser.error("the portal audit always covers the full existing pack, without replay")
        if not (args.portal_table and args.portal_sha256 and args.actors and args.cache and args.resource):
            parser.error("supply a verified portal table, SHA-256, actors, cache and resource folder")
    elif any(portal) and not (all(portal) and args.exercise and args.actors):
        parser.error("supply all three portal inputs together with --exercise and --actors")
    if not 1 <= args.portal_budget <= 256 << 20:
        parser.error("portal payload budget must be 1 byte to 256 MiB")
    if (args.avatar is None) != (args.class_xml is None):
        parser.error("provide --avatar and --class-xml together")
    ceiling = getattr(args, "cache_block_limit", None)
    if ceiling is not None and (not args.build_cache or not 1 <= ceiling <= 2_000_000_000):
        parser.error("--cache-block-limit requires --build-cache and a byte ceiling from 1 to 2000000000")
    if args.build_cache and not args.exercise:
        parser.error("--build-cache requires at least one --exercise stage")
    if args.exercise and (args.resource is None or args.cache is None):
        parser.error("--exercise requires --resource and --cache")


def run(args):
    validate(args)
    result = report(args)
    with args.report.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, sort_keys=True, indent=2)
    print(json.dumps(result["totals"]))
    if getattr(args, "portal_audit", False) and not result["all_directed_demand_present"]:
        return 1
    return 0


def register(subparsers):
    options(subparsers.add_parser("preload", help="check local stage and actor cache inputs"))


def cli():
    parser = argparse.ArgumentParser()
    options(parser)
    return parser.parse_args()


def main():
    return run(cli())


if __name__ == "__main__":
    main()
