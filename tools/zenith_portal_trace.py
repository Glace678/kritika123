# 【模块职责】按输入时序回放玩家入区、位置血量和过门事件，记录过去观测驱动的驻留效果。
# 【上游入口与下游输出】preload 的可选事件流和已知门表驱动 Window。输出每次过门时已到达的净荷摘要和覆盖。
# 【线程模型与不变量】逐事件送入，实际出口仅在消费时给出；过门时刻以轨迹的绝对截止时间为上限。
# 【安全修改指南（供人类与轻量 AI 阅读）】零秒跨门、时钟倒退与错路必须测试。不得把回放计时当游戏延迟。

from collections import Counter, defaultdict
from hashlib import sha256
import json
from time import perf_counter_ns, sleep

from zenith_portal_identity import bindings, resources
from zenith_portal_window import Window, catalog, io_pool
from zenith_preload_sdb import require


def stream(path, digest=None):
    require(not path.is_symlink() and path.is_file(), "expected event stream")
    require(0 < path.stat().st_size <= 8 << 20, "unsupported replay size")
    with path.open("rb") as f:
        for i, line in enumerate(f):
            require(i < 50000 and 0 < len(line) <= 4096, "invalid event")
            if digest is not None:
                digest.update(line)
            event = json.loads(line)
            require(isinstance(event, dict), "invalid observation")
            yield event


def proof(digests):
    digest = sha256()
    # 每个不可变字节串在发布前已与源 SHA-256 逐项对照。不要在过门线程重算数十 MB。
    for name, digest_bytes in sorted(digests.items()):
        digest.update(sha256(name.encode("utf-8")).digest())
        digest.update(digest_bytes)
    return digest.hexdigest()


class Player:
    def __init__(self, book, cache, sources, budget):
        self.book = book
        self.budget = budget
        self.cache = cache
        started = perf_counter_ns()
        self.sources = catalog(sources)
        self.pool = io_pool()
        self.catalog_ns = perf_counter_ns() - started
        self.session = 1
        self.finished_in_session = 0
        self.seen = defaultdict(Counter)
        self.window = None
        self.start = 0
        self.sector = None
        self.elapsed_ms = 0
        self.total_span = 0
        self.last_forecast = None
        self.responses = []
        self.observation_costs = []

    def open(self, stage, sector):
        require(self.window is None, "crossing not recorded")
        require((stage, sector) in self.book.requirements, "stage not scheduled")
        self.sector = (stage, sector)
        doors = self.book.routes[stage][sector]
        needs = {d.target: self.book.requirements[stage, d.target] for d in doors}
        self.window = Window(self.cache, self.sources, needs, doors, self.budget, self.pool)
        self.observation_costs = []
        self.start = perf_counter_ns()
        self.elapsed_ms = 0
        self.last_forecast = None

    def schedule(self, ms):
        require(self.window is not None, "missing sector")
        require(type(ms) is int and self.elapsed_ms <= ms <= 60000, "invalid event time")
        self.total_span += ms - self.elapsed_ms
        require(self.total_span <= 120000, "replay duration exceeds bound")
        self.elapsed_ms = ms
        cutoff = self.start + 1_000_000 * ms
        remaining = cutoff - perf_counter_ns()
        if remaining > 0:
            sleep(remaining / 1_000_000_000)
        return cutoff

    def accept(self, event):
        kind = event["kind"]
        if kind == "new_session":
            require(self.window is None and self.finished_in_session > 0, "bad session boundary")
            self.finished_in_session = 0
            self.seen.clear()
            self.session += 1
            return
        if kind == "open":
            self.open(event["stage"], event["sector"])
            return
        require(kind in {"observe", "cross"}, "unknown portal event")
        cutoff = self.schedule(event["ms"])
        if kind == "observe":
            # hp_fraction 表示当前扇区敌方剩余血量比例，不是玩家血量。
            point = event["x"], event["z"]
            started = perf_counter_ns()
            self.last_forecast = self.window.observe(point, event["hp_fraction"], self.seen[self.sector])
            self.observation_costs.append(perf_counter_ns() - started)
        else:
            self.cross(event, cutoff)

    def cross(self, event, cutoff):
        gate = event["gate"]
        started = perf_counter_ns()
        bodies, row = self.window.consume(gate, event["destination"], event["entrance"], cutoff)
        row["consume_ns"] = perf_counter_ns() - started
        row["observation_ns"] = self.observation_costs
        row["session"] = self.session
        row["stage"], row["origin"] = self.sector
        row["gate"] = gate
        row["destination"] = event["destination"]
        row["entrance"] = event["entrance"]
        self.finished_in_session += 1
        row["schedule_drift_ns"] = started - cutoff
        proof_start = perf_counter_ns()
        require(bodies.keys() == self.window.digests.keys(), "delivery receipt drift")
        row["payload_sha256"] = proof(self.window.digests)
        row["proof_ns"] = perf_counter_ns() - proof_start
        if self.last_forecast:
            row["last_observation_absorption"] = self.last_forecast.distribution.get(gate, 0.0)
        self.seen[self.sector][gate] += 1
        retire_start = perf_counter_ns()
        self.close()
        row["retire_ns"] = perf_counter_ns() - retire_start
        row["total_handoff_ns"] = perf_counter_ns() - started
        self.responses.append(row)

    def release(self):
        try:
            self.close()
        finally:
            self.pool.shutdown(wait=True)

    def close(self):
        if self.window is not None:
            self.window.close()
            self.window = None


def totals(rows):
    result = Counter()
    for row in rows:
        for key in ("prior_first_choice", "terrain_ready", "entry_ready", "declared_keys_ready", "ready",
                    "required", "ready_bytes",
                    "not_in_cache", "unresolved"):
            result[key] += row[key]
        result["triggered"] += row["trigger_count"] > 0
    result["crossings"] = len(rows)
    return dict(result)


def replay(args, book, cache, sources):
    events = sha256()
    player = Player(book, cache, sources, args.portal_budget)
    try:
        for event in stream(args.portal_events, events):
            player.accept(event)
        require(player.finished_in_session > 0 and player.window is None, "missing door crossing")
    finally:
        player.release()
    return dict(scope="timed input replay, terrain and declared initial actors only", topology=book.summary(),
                binding_sha256=bindings(book), events_sha256=events.hexdigest(),
                catalog_sha256=resources(player.sources), budget=args.portal_budget,
                table_sha256=args.portal_sha256, counts=totals(player.responses),
                catalog_ns=player.catalog_ns, sessions=player.session, crossings=player.responses)
