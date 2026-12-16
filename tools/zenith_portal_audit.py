# 【模块职责】审计整张门表的净荷闭包；枚举所有有向门，不接受挑选部分场景作为分母。
# 【上游入口与下游输出】preload --portal-audit 传入实包校验过的键集合，输出逐关分解、遗漏摘要及复核上界。
# 【线程模型与不变量】只读；按出口逐条核算，按资源键去重算容量；静态齐备不等于按时交付。
# 【安全修改指南（供人类与轻量 AI 阅读）】不能把当前源树存在视为已打包；不可解析引用不能因命中全部已知键而消失。

from collections import Counter, defaultdict
from hashlib import sha256
from itertools import chain
from pathlib import PurePosixPath

from zenith_preload_sdb import require
from zenith_portal_identity import bindings


def key_digest(name):
    return sha256(name.encode("utf-8")).hexdigest()


def profile(keys, sizes):
    total = 0
    unknown = 0
    for key in keys:
        size = sizes.get(key)
        if type(size) is int and size > 0:
            total += size
        else:
            unknown += 1
    return dict(distinct=len(keys), known_bytes=total, unknown_size=unknown)


def breakdown(keys, sizes):
    groups = defaultdict(set)
    for key in keys:
        groups[PurePosixPath(key).suffix].add(key)
    return {kind: profile(group, sizes) for kind, group in groups.items()}


def stage_audit(name, book, present, absent, targets, terrain):
    routes = 0
    unresolved = 0
    available = 0
    declared = 0
    supported = 0
    verified = 0
    for origin, doors in book.routes[name].items():
        for door in doors:
            routes += 1
            if (name, origin) not in book.requirements:
                continue
            need = book.requirements[name, door.target]
            require(need.terrain in need.keys, "unaccounted terrain")
            supported += 1
            targets.update(need.keys)
            terrain.add(need.terrain)
            missing = need.keys - present
            absent.update(missing)
            unresolved += int(need.unbound != 0)
            declared += int(not missing)
            verified += int(not missing and need.unbound == 0)
            available += int(need.terrain in present)
    return dict(directed=routes, planned=supported, unmatched=routes - supported,
                terrain=available, declared_keys=declared, unresolved=unresolved,
                all_known_and_bound=verified)


def binding_failures(book):
    targets = set()
    unresolved = 0
    counts = Counter()
    examples = Counter()
    for stage, doors in book.routes.items():
        for door in chain.from_iterable(doors.values()):
            need = book.requirements.get((stage, door.target))
            if need is None or not need.unbound:
                continue
            unresolved += 1
            targets.add((stage, door.target))
            causes = need.causes or (("unclassified", need.unbound),)
            require(sum(count for _, count in causes) == need.unbound, "unbound reason accounting")
            counts.update({key for key, _ in causes})
            examples.update(dict(causes))
    return dict(unresolved_directions=unresolved, affected_destinations=len(targets),
                directions_by_reason=dict(counts), references_per_direction_summed=dict(examples))


def receipt(book, plans, present, sizes):
    summary = book.summary()
    require(plans.keys() == book.requested and book.requested <= book.routes.keys(), "stage selection")
    targets = set()
    terrain = set()
    spawn_maps = set()
    absent = Counter()
    coverage = {}
    totals = Counter()
    for stage in sorted(book.routes):
        row = stage_audit(stage, book, present, absent, targets, terrain)
        if stage in plans:
            spawn_maps.update(plans[stage].entry & plans[stage].maps)
        row["planned_stage"] = int(stage in plans)
        coverage[stage] = row
        totals.update(row)
    require(totals["directed"] == summary["directed"], "dropped directions")
    require(totals["planned"] == summary["requested_routes"], "missing scheduled direction")
    require(totals["directed"] > 0 and targets, "empty dependency set")
    require(targets - present == absent.keys(), "missing-key inventory drift")
    missing = {key_digest(k): n for k, n in absent.items()}
    require(len(missing) == len(absent), "digest collision")
    reasons = binding_failures(book)
    require(reasons["unresolved_directions"] == totals["unresolved"], "unresolved direction accounting")
    complete = totals["all_known_and_bound"] == totals["directed"]
    return dict(binding_sha256=bindings(book),
                scope="static directed demand, not player timings", topology=summary,
                stages=coverage, totals=dict(totals), known_demand=profile(targets, sizes),
                destination_terrain=profile(terrain, sizes), birth_terrain=profile(spawn_maps, sizes),
                missing_birth_terrain=profile(spawn_maps - present, sizes),
                missing=profile(absent, sizes), missing_types=breakdown(absent, sizes),
                missing_directions_by_key_sha256=missing, binding_failure_reasons=reasons,
                all_directed_demand_present=complete, formal_acceptance=False)
