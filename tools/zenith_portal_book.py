# 【模块职责】绑定服务端离线门图与真实预载扇区，为预取器提供有限的出口和候选工作集。
# 【上游入口与下游输出】输入门表、手工核对的门表摘要及既有资产图；交给预测器的仅是只读建议。
# 【线程模型与不变量】逐关匹配原始记录，所有引用经同一张资产清单解析；不把跨关端点借入本关。
# 【安全修改指南（供人类与轻量 AI 阅读）】禁止因未对接门减少分母；测试覆盖摘要损坏、重复端点及不可解析演员。

from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json

from zenith_portal_chain import Door, number
from zenith_preload_schedule import Provision
from zenith_preload_sdb import require


@dataclass(frozen=True)
class Need:
    terrain: str
    keys: frozenset
    unbound: int
    causes: tuple = ()


def endpoints(row, known):
    doors = defaultdict(list)
    seen = set()
    excluded = row["excluded"]
    allowed = {"other_stage", "missing_gate", "same_gate", "multiple_targets"}
    require(set(excluded) <= allowed, "unknown portal exclusion")
    require(all(type(n) is int and n >= 0 for n in excluded.values()), "bad exclusions")
    require(type(row["endpoints"]) is int and 0 <= row["endpoints"] <= 131072, "bad link count")
    require(len(row["routes"]) + sum(excluded.values()) == row["endpoints"], "missing portal")
    require(row["endpoints"] % 2 == 0, "unpaired portal")
    for left, gate, right, arrival, x, z in row["routes"]:
        require(left in known and right in known and left != right, "invalid neighbor")
        require(all(type(s) is str and 0 < len(s) <= 512 for s in (gate, arrival)), "invalid gate")
        require((left, gate) not in seen, "duplicate portal identity")
        seen.add((left, gate))
        require(number(x, -1e7, 1e7) and number(z, -1e7, 1e7), "invalid door geometry")
        require(len(doors[left]) < 64, "too many choices")
        doors[left].append(Door(gate, right, arrival, x, z))
    return {name: tuple(doors[name]) for name in known}


def read_table(path, expected, source_sha, stages):
    require(path.is_file() and not path.is_symlink(), "invalid portal source")
    require(0 < path.stat().st_size < 8 << 20, "unexpected portal file size")
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == expected, "portal manifest changed")
    data = json.loads(raw)
    require(data["scope"] == "native-door-pair-suggestion-v1", "wrong portal schema")
    require(data["handoff_sha256"] == source_sha, "different asset graph")
    require(data["stages"].keys() == stages.keys(), "missing stage graph")
    routes = {}
    ignored = Counter()
    for name, row in data["stages"].items():
        require(row["sha256"] == stages[name]["sha256"], "wrong stage digest")
        routes[name] = endpoints(row, stages[name]["sectors"])
        ignored.update(row["excluded"])
    return routes, dict(ignored)


def need_for(target, actors, sizes):
    terrain, spawn, waves, source = target
    issues = Counter(source)
    plan = Provision(entry={terrain, *spawn}, start_waves=set(waves))
    if actors is not None:
        actors.apply(plan, sizes)
        for key in ("entry_missing_documents", "entry_unsupported", "entry_no_default_mesh"):
            issues[key] += plan.counts[key]
    else:
        issues["missing_actor_input"] += len(set(spawn) | set(waves))
    causes = tuple(sorted((kind, count) for kind, count in issues.items() if count))
    require(all(type(n) is int and n > 0 for _, n in causes), "invalid binding count")
    return Need(terrain, frozenset(plan.entry), sum(issues.values()), causes)


class PortalBook:
    def __init__(self, requested):
        self.requested = set(requested)
        self.routes = {}
        self.excluded = {}
        self.requirements = {}
        self.selected = {}

    def bind(self, path, digest, source_sha, stages):
        self.routes, self.excluded = read_table(path, digest, source_sha, stages)

    def collect(self, stage, sector, terrain, spawn, waves, affected):
        if stage not in self.requested:
            return
        group = self.selected.setdefault(stage, {})
        require(sector not in group, "repeated sector")
        fields = ("missing_initial", "missing_waves", "unmapped_initial", "unmapped_waves", "idle_unresolved")
        unresolved = {key: affected[key] for key in fields if affected[key]}
        group[sector] = terrain, spawn, waves, unresolved

    def expand(self, stage, actors, sizes):
        if stage not in self.requested:
            return
        by_name = self.selected.pop(stage)
        require(by_name.keys() == self.routes[stage].keys(), "incomplete stage requirements")
        for sector, parts in by_name.items():
            self.requirements[stage, sector] = need_for(parts, actors, sizes)

    def summary(self):
        require(not self.selected, "unexpanded portal records")
        mentioned = 0
        directed = 0
        for stage in self.routes.values():
            for choices in stage.values():
                directed += len(choices)
                mentioned += bool(choices)
        requested = sum(len(self.routes[s][k]) for s, k in self.requirements)
        return dict(stages=len(self.routes), sectors_with_doors=mentioned, directed=directed,
                    excluded=self.excluded, requested_routes=requested, requested_sectors=len(self.requirements))
