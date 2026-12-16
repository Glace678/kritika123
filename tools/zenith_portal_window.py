# 【模块职责】将门的概率排序转为有界后台 CHD 读取；实际过门时只交出此前已校验完成的字节。
# 【上游入口与下游输出】接收按目标扇区展开的资源需求、位置与血量；返回驻留数据及严格命中统计。
# 【线程模型与不变量】事件线程独占队列账本，两条后台线程做只读解码和源摘要比对。严禁等待后倒算命中。
# 【安全修改指南（供人类与轻量 AI 阅读）】先测过期、错路、超额和迟到。切换扇区后先回收旧队列才可重用同一预算。

from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from queue import Empty, SimpleQueue
import stat
from threading import Lock
from time import perf_counter_ns

from zenith_portal_chain import predict
from zenith_preload_sdb import require
from zenith_map_depot import original_sha, physical


@dataclass(frozen=True)
class Source:
    path: Path
    size: int
    fingerprint: tuple
    digest: str


def generation(path):
    state = path.stat(follow_symlinks=False)
    require(stat.S_ISREG(state.st_mode) and 0 < state.st_size <= 128 << 20, "invalid source file")
    return state.st_size, state.st_mtime_ns, state.st_ctime_ns, state.st_dev, state.st_ino


def catalog(sources):
    # 在预备阶段（单独计时）锚定只读输入。加载线程按标识检查版本并核对解包内容。
    result = {}
    for key, source in sources.items():
        path = physical(source)
        before = generation(path)
        digest = original_sha(source)
        require(before == generation(path), "source changed while fingerprinting")
        size = before[0]
        if not isinstance(source, Path):
            size = source.decoded
        result[key] = Source(path, size, before, digest)
    return result


@dataclass(frozen=True)
class Resident:
    value: bytes
    digest: bytes


def fetch(cache, name, source):
    data = bytes(cache.read(name))
    require(len(data) == source.size, "resource length changed")
    digest = sha256(data).digest()
    require(digest.hex() == source.digest, "cache/source disagreement")
    require(generation(source.path) == source.fingerprint, "rebuild catalog after source change")
    return Resident(data, digest)


def rank(doors, distribution):
    totals = Counter()
    for door in doors:
        totals[door.target] += distribution[door.gate]
    return sorted(totals.items(), key=lambda item: (-item[1], item[0]))


def read_batch(work, cache, publish):
    while True:
        try:
            job, key, source = work.get_nowait()
        except Empty:
            return
        if not job.set_running_or_notify_cancel():
            continue
        try:
            value = fetch(cache, key, source)
        except BaseException as error:
            job.set_exception(error)
        else:
            publish(key, value)
            job.set_result(value)


def io_pool():
    return ThreadPoolExecutor(max_workers=2, thread_name_prefix="portal-io")


class Window:
    MAX_KEYS = 4096

    def __init__(self, cache, sources, needs, doors, cap, pool=None):
        require(type(cap) is int and 0 < cap <= 256 << 20, "unsafe cache budget")
        require(doors and len(doors) <= 64, "empty or oversized portal list")
        self.doors = {e.gate: e for e in doors}
        require(len(self.doors) == len(doors), "duplicate origin")
        self.needs = needs
        self.groups = {}
        for door in doors:
            need = self.needs[door.target]
            require(need.terrain in need.keys, "terrain missing from its own group")
            self.groups[door.target] = tuple(sorted(need.keys - {need.terrain}))
        self.cache = cache
        self.sources = sources
        self.jobs = {}
        self.attempted = set()
        self.skipped = Counter()
        self.trigger_count = 0
        self.reserved = 0
        self.cap = cap
        self.ordered = []
        self.closed = False
        self.delivered = False
        self.work = SimpleQueue()
        self.workers = []
        self.publications = {}
        self.lock = Lock()
        self.digests = {}
        self.owned = pool is None
        self.pool = pool or io_pool()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        for job in self.jobs.values():
            job.cancel()
        if self.owned:
            self.pool.shutdown(wait=True)
        for worker in self.workers:
            worker.result()
        jobs = self.jobs
        self.jobs = {}
        self.attempted.clear()
        self.publications.clear()
        self.digests.clear()
        for job in jobs.values():
            if not job.cancelled():
                job.result()

    def publish(self, key, item):
        # 时间戳置于只含字典写的临界区。读、解码、校验与排队均不持此锁。
        with self.lock:
            self.publications[key] = (item, perf_counter_ns())

    def reserve(self, key):
        if key in self.attempted:
            return
        self.attempted.add(key)
        if key not in self.sources:
            self.skipped["not_in_cache"] += 1
            return
        source = self.sources[key]
        amount = source.size
        if not 0 < amount <= self.cap - self.reserved or len(self.jobs) >= self.MAX_KEYS:
            self.skipped["over_budget"] += 1
            return
        self.jobs[key] = Future()
        self.work.put((self.jobs[key], key, source))
        self.reserved += amount

    def observe(self, position, hp, seen):
        require(not self.closed and not self.delivered, "stale warmup window")
        result = predict(tuple(self.doors.values()), position, hp, seen)
        if not result.triggered:
            return result
        self.trigger_count += 1
        prior = len(self.jobs)
        self.ordered = rank(self.doors.values(), result.distribution)
        for sector, probability in self.ordered:
            if probability > 0:
                self.reserve(self.needs[sector].terrain)
        for sector, probability in self.ordered:
            if probability <= 0:
                continue
            for key in self.groups[sector]:
                self.reserve(key)
        # 先按顺序锁定保留额度，再统一唤醒后台读取器。重复观测不新增空的执行任务。
        for _ in range(min(2, len(self.jobs) - prior)):
            self.workers.append(self.pool.submit(read_batch, self.work, self.cache, self.publish))
        return result

    def consume(self, gate, destination, entrance, cutoff_ns=None):
        now = perf_counter_ns()
        if cutoff_ns is not None:
            now = min(now, cutoff_ns)
        require(not self.closed and not self.delivered, "stale door crossing")
        door = self.doors[gate]
        require((door.target, door.arrival) == (destination, entrance), "unexpected portal")
        need = self.needs[destination]
        ready = {}
        with self.lock:
            completed = self.publications.copy()
        for key in need.keys:
            if key in completed and completed[key][1] <= now:
                item = completed[key][0]
                self.digests[key] = item.digest
                ready[key] = item.value
        self.delivered = True
        return ready, self.receipt(need, ready, destination)

    def receipt(self, need, ready, destination):
        missing = need.keys.difference(self.sources)
        matching = need.terrain in ready
        declared = matching and len(ready) == len(need.keys)
        full = declared and need.unbound == 0
        guessed = bool(self.ordered) and self.ordered[0][0] == destination
        return dict(trigger_count=self.trigger_count, requests=len(self.jobs), held_bytes=self.reserved,
                    admission_failures=dict(self.skipped), terrain_ready=matching, entry_ready=full,
                    declared_keys_ready=declared,
                    prior_first_choice=guessed, required=len(need.keys), ready=len(ready),
                    not_in_cache=len(missing), unresolved=need.unbound,
                    ready_bytes=sum(len(value) for value in ready.values()))
