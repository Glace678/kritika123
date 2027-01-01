# 【模块职责】实现副本流式预取的三级冷/热抢占队列、代际惰性作废、温区防饥饿老化与冷区 LRU 淘汰。
# 【上游入口与下游输出】只读组合既有 ResourceCache/Index 或只读回调；按门切换与预算硬上限交付已校验字节及回执。
# 【线程模型与不变量】账本锁保护队列与驻留表，磁盘读取与校验在锁外执行；恒满足 resident_bytes + inflight_bytes <= hard_memory_cap_bytes。
# 【安全修改指南（供人类与轻量 AI 阅读）】先跑 tests/test_l158_prefetch_scheduler.py 与既有 zenith 回归；严禁修改 CHD 原始字节与校验语义。

import heapq
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from enum import IntEnum
from hashlib import sha256
from threading import Condition, Lock
from time import perf_counter_ns
from typing import Self


class AssetTier(IntEnum):
    HOT = 0
    WARM = 1
    COLD = 2


@dataclass(frozen=True)
class PrefetchRequest:
    key: str
    tier: AssetTier
    priority_score: float
    size_bytes: int
    physical_offset: int = 0
    generation: int = 0
    sector: str = ""
    pinned: bool = False
    enqueued_round: int = 0


@dataclass(frozen=True)
class ResidentEntry:
    data: bytes
    digest: bytes
    size_bytes: int
    tier: AssetTier
    pinned: bool
    published_ns: int


@dataclass(frozen=True)
class _InflightMeta:
    generation: int
    demoted: bool
    size_bytes: int


@dataclass(frozen=True)
class ScheduleReceipt:
    sector: str
    generation: int
    required: int
    ready: int
    hit_rate: float
    terrain_ready: bool
    entry_ready: bool
    ready_bytes: int
    resident_bytes: int
    inflight_bytes: int
    hard_memory_cap_bytes: int
    evicted_count: int
    evicted_bytes: int
    cancelled_stale_count: int
    cancelled_budget_count: int
    hot_budget_exhausted: int
    preemptions: int
    admission_failures: Mapping[str, int]
    digests: Mapping[str, bytes]


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def _locate_from_cache(cache, key: str) -> tuple[int, int]:
    _, record = cache.index.locate(key)
    return record.offset, record.decoded


class PreemptiveTierQueue:
    """三层代际抢占优先队列：O(1) 惰性作废旧代际冷/温任务，并对 WARM 提供防饥饿老化。"""

    def __init__(self, aging_step: float = 0.05) -> None:
        _require(aging_step >= 0.0, "aging_step must be non-negative")
        self._aging_step = float(aging_step)
        self._heap: list[tuple[int, float, int, int, str]] = []
        self._pending: dict[str, tuple[int, PrefetchRequest]] = {}
        self._seq = self.current_round = self.generation = 0
        self.cancelled_stale_count = self.cancelled_budget_count = self.preemptions = 0

    def __len__(self) -> int:
        return len(self._pending)

    def advance_generation(self) -> int:
        self.generation += 1
        return self.generation

    def push(self, request: PrefetchRequest) -> tuple[bool, PrefetchRequest | None]:
        existing = self._pending.get(request.key)
        if existing is not None and request.tier > existing[1].tier and request.generation <= existing[1].generation:
            return False, None
        self._seq += 1
        stored = replace(request, enqueued_round=self.current_round)
        aged = stored.priority_score - (self._aging_step * self.current_round if stored.tier == AssetTier.WARM else 0.0)
        if stored.tier == AssetTier.HOT and any(r.tier > AssetTier.HOT for _, r in self._pending.values()):
            self.preemptions += 1
        self._pending[stored.key] = (self._seq, stored)
        heapq.heappush(self._heap, (int(stored.tier), -aged, stored.physical_offset, self._seq, stored.key))
        return True, (existing[1] if existing is not None else None)

    def pop(self) -> tuple[PrefetchRequest | None, list[PrefetchRequest]]:
        discarded: list[PrefetchRequest] = []
        while self._heap:
            _, _, _, seq, key = heapq.heappop(self._heap)
            entry = self._pending.get(key)
            if entry is None or entry[0] != seq:
                continue
            req = self._pending.pop(key)[1]
            if req.tier > AssetTier.HOT and req.generation < self.generation:
                self.cancelled_stale_count += 1
                discarded.append(req)
                continue
            self.current_round += 1
            return req, discarded
        return None, discarded

    def cancel_stale(self, keep_hot_keys: set[str] | None = None) -> list[PrefetchRequest]:
        stale = [k for k, (_, r) in self._pending.items() if r.generation < self.generation and (r.tier > AssetTier.HOT or (keep_hot_keys is not None and k not in keep_hot_keys))]
        self.cancelled_stale_count += len(stale)
        return [self._pending.pop(k)[1] for k in stale]

    def cancel_evictable(self, needed_bytes: int, max_tier_exclusive: AssetTier) -> list[PrefetchRequest]:
        if needed_bytes <= 0:
            return []
        cancelled = self.cancel_stale()
        reclaimed = sum(req.size_bytes for req in cancelled)
        candidates = sorted(((r.tier, r.priority_score, -r.enqueued_round, k) for k, (_, r) in self._pending.items() if r.tier > max_tier_exclusive), key=lambda x: (-int(x[0]), x[1], x[2], x[3]))
        for _, _, _, key in candidates:
            if reclaimed >= needed_bytes:
                break
            req = self._pending.pop(key)[1]
            self.cancelled_budget_count, reclaimed = self.cancelled_budget_count + 1, reclaimed + req.size_bytes
            cancelled.append(req)
        return cancelled

    def clear_all(self) -> list[PrefetchRequest]:
        cancelled = [req for _, req in self._pending.values()]
        self._pending.clear()
        self._heap.clear()
        return cancelled


class TieredResidentCache:
    """可驱逐冷区 LRU 预算账本：严格强制 resident_bytes + inflight_bytes <= hard_memory_cap_bytes。"""

    def __init__(self, hard_memory_cap_bytes: int) -> None:
        _require(type(hard_memory_cap_bytes) is int and hard_memory_cap_bytes > 0, "cap must be positive int")
        self.hard_memory_cap_bytes = hard_memory_cap_bytes
        self._tiers: dict[AssetTier, OrderedDict[str, ResidentEntry]] = {tier: OrderedDict() for tier in AssetTier}
        self._key_tier: dict[str, AssetTier] = {}
        self._inflight: dict[str, int] = {}
        self.resident_bytes = self.inflight_bytes = self.evicted_count = self.evicted_bytes = 0

    @property
    def available_bytes(self) -> int:
        return self.hard_memory_cap_bytes - self.resident_bytes - self.inflight_bytes

    def _check_invariant(self) -> None:
        _require(0 <= self.resident_bytes and 0 <= self.inflight_bytes and self.available_bytes >= 0, "memory cap exceeded")

    def contains(self, key: str) -> bool:
        return key in self._key_tier

    def get(self, key: str, *, touch: bool = True) -> ResidentEntry | None:
        if (tier := self._key_tier.get(key)) is None:
            return None
        if touch:
            self._tiers[tier].move_to_end(key)
        return self._tiers[tier][key]

    def _move_tier(self, key: str, target_tier: AssetTier, pinned: bool) -> bool:
        if (old_tier := self._key_tier.get(key)) is None:
            return False
        self._tiers[target_tier][key] = replace(self._tiers[old_tier].pop(key), tier=target_tier, pinned=pinned)
        self._key_tier[key] = target_tier
        return True

    def promote_or_touch(self, key: str, tier: AssetTier, pinned: bool) -> bool:
        old = self._key_tier.get(key)
        return False if old is None else self._move_tier(key, min(old, tier), self._tiers[old][key].pinned or pinned)

    def demote_keys(self, keys: Iterable[str], target_tier: AssetTier = AssetTier.COLD, *, unpin: bool = True) -> int:
        return sum(self._move_tier(k, target_tier, False if unpin else self._tiers[old][k].pinned) for k in keys if (old := self._key_tier.get(k)) is not None)

    def demote_except(self, keep_keys: set[str], target_tier: AssetTier = AssetTier.COLD) -> int:
        return self.demote_keys([k for k in list(self._key_tier) if k not in keep_keys], target_tier, unpin=True)

    def evict_for_budget(self, needed_bytes: int, *, allow_tiers: tuple[AssetTier, ...]) -> int:
        freed = 0
        for tier in allow_tiers:
            bucket = self._tiers[tier]
            for key in [k for k, entry in bucket.items() if not entry.pinned]:
                if freed >= needed_bytes:
                    break
                size = bucket.pop(key).size_bytes
                self._key_tier.pop(key)
                self.resident_bytes, self.evicted_count, self.evicted_bytes, freed = self.resident_bytes - size, self.evicted_count + 1, self.evicted_bytes + size, freed + size
        self._check_invariant()
        return freed

    def reserve_inflight(self, key: str, size_bytes: int) -> bool:
        _require(size_bytes > 0, "size_bytes must be positive")
        if key in self._inflight or key in self._key_tier:
            return True
        if size_bytes > self.available_bytes:
            return False
        self._inflight[key], self.inflight_bytes = size_bytes, self.inflight_bytes + size_bytes
        self._check_invariant()
        return True

    def release_inflight(self, key: str) -> int:
        size = self._inflight.pop(key, 0)
        self.inflight_bytes -= size
        self._check_invariant()
        return size

    def commit_inflight(self, key: str, entry: ResidentEntry) -> None:
        reserved = self._inflight.pop(key, 0)
        self.inflight_bytes -= reserved
        _require(entry.size_bytes == reserved, "committed size differs from reserved budget")
        self._tiers[entry.tier][key], self._key_tier[key], self.resident_bytes = entry, entry.tier, self.resident_bytes + entry.size_bytes
        self._check_invariant()

    def snapshot_keys(self, keys: Iterable[str], cutoff_ns: int | None) -> dict[str, ResidentEntry]:
        return {k: e for k in keys if (e := self.get(k, touch=True)) is not None and (cutoff_ns is None or e.published_ns <= cutoff_ns)}


class StagePrefetchScheduler:
    """确定性三级流式预取调度器：只读组合 ResourceCache/Index，支持抢占、老化与冷区 LRU 淘汰。"""

    def __init__(self, hard_memory_cap_bytes: int, *, cache=None, reader: Callable[[str], bytes] | None = None, locator: Callable[[str], tuple[int, int]] | None = None, expected_digests: Mapping[str, str] | None = None, max_workers: int = 2, aging_step: float = 0.05, pool: ThreadPoolExecutor | None = None, auto_dispatch: bool = True) -> None:
        _require(cache is not None or reader is not None, "cache or reader callback required")
        _require(type(max_workers) is int and 1 <= max_workers <= 16, "invalid max_workers")
        self._reader = reader if reader is not None else cache.read
        self._locator = (lambda key: _locate_from_cache(cache, key)) if (locator is None and cache is not None) else locator
        self._expected_digests, self.resident, self.queue = dict(expected_digests or ()), TieredResidentCache(hard_memory_cap_bytes), PreemptiveTierQueue(aging_step)
        self._lock = Lock()
        self._idle_cond = Condition(self._lock)
        self._executing, self._inflight_meta, self._deferred_hot, self._hot_keys, self.gate_generation = {}, {}, {}, set(), 0
        self._admission_failures, self._errors, self._workers, self._closed = Counter(), [], [], False
        self._max_workers, self._auto_dispatch, self._owned_pool = max_workers, auto_dispatch, pool is None
        self._pool = pool or ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="l158")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._deferred_hot.clear()
            for req in self.queue.clear_all():
                self.resident.release_inflight(req.key)
            workers, self._workers = list(self._workers), []
        if self._owned_pool:
            self._pool.shutdown(wait=True)
        for worker in workers:
            worker.result()
        if self._errors:
            raise self._errors.pop(0)

    def advance_generation(self) -> int:
        with self._lock:
            return self.queue.advance_generation()

    def _resolve_metadata(self, key: str, size_bytes: int | None, physical_offset: int | None) -> tuple[int, int] | None:
        if size_bytes is not None:
            return (0 if physical_offset is None else physical_offset), size_bytes
        _require(self._locator is not None, f"size_bytes required when locator is absent: {key}")
        try:
            return self._locator(key)
        except KeyError:
            self._admission_failures["not_in_cache"] += 1
            return None

    def _is_stale_inflight_locked(self, key: str, meta: _InflightMeta | None, req: PrefetchRequest) -> bool:
        old_gen = (meta is not None and meta.generation < self.gate_generation) or req.generation < self.queue.generation
        return (meta is not None and meta.demoted) or (old_gen and key not in self._hot_keys)

    def _stale_inflight_bytes_locked(self) -> int:
        return sum(m.size_bytes for k, m in self._inflight_meta.items() if m.demoted or (m.generation < self.gate_generation and k not in self._hot_keys))

    def _demote_inflight_locked(self, hot_keys: set[str]) -> None:
        for key, req in list(self._executing.items()):
            if key in hot_keys:
                continue
            if (meta := self._inflight_meta.get(key)) is not None:
                self._inflight_meta[key] = replace(meta, demoted=True)
            if req.tier == AssetTier.HOT or req.pinned:
                self._executing[key] = replace(req, tier=AssetTier.COLD, pinned=False)

    def _reclaim_and_reserve_locked(self, key: str, tier: AssetTier, needed: int, *, record_failure: bool = True) -> bool:
        if key in self.resident._inflight:
            return True
        if self.resident.available_bytes < needed:
            for req in self.queue.cancel_stale():
                self.resident.release_inflight(req.key)
        if self.resident.available_bytes < needed and tier < AssetTier.COLD:
            allow = (AssetTier.COLD, AssetTier.WARM) if tier == AssetTier.HOT else (AssetTier.COLD,)
            self.resident.evict_for_budget(needed - self.resident.available_bytes, allow_tiers=allow)
            for req in self.queue.cancel_evictable(needed - self.resident.available_bytes, tier):
                self.resident.release_inflight(req.key)
        if self.resident.available_bytes < needed and tier == AssetTier.HOT:
            self.resident.evict_for_budget(needed - self.resident.available_bytes, allow_tiers=(AssetTier.HOT,))
        if self.resident.available_bytes >= needed:
            return self.resident.reserve_inflight(key, needed)
        if record_failure:
            self._admission_failures["hot_budget_exhausted" if tier == AssetTier.HOT else "over_budget"] += 1
        return False

    def _try_defer_hot_locked(self, request: PrefetchRequest) -> bool:
        deferred = sum(req.size_bytes for k, (_, req) in self._deferred_hot.items() if k != request.key)
        if self.resident.available_bytes + self._stale_inflight_bytes_locked() - deferred < request.size_bytes:
            self._admission_failures["hot_budget_exhausted"] += 1
            return False
        self._deferred_hot[request.key] = (self.gate_generation, request)
        return True

    def _update_executing_locked(self, key: str, prev: PrefetchRequest, tier: AssetTier, score: float, sector: str, use_pin: bool) -> None:
        meta = self._inflight_meta.get(key)
        if tier != AssetTier.HOT and meta is not None and meta.demoted:
            return
        new_tier = AssetTier.HOT if tier == AssetTier.HOT else min(prev.tier, tier)
        self._executing[key] = replace(prev, tier=new_tier, priority_score=max(prev.priority_score, score), generation=self.queue.generation, sector=sector or prev.sector, pinned=prev.pinned or use_pin)
        if tier == AssetTier.HOT:
            self._inflight_meta[key] = _InflightMeta(self.gate_generation, False, prev.size_bytes)
            self._deferred_hot.pop(key, None)

    def _submit_locked(self, key: str, tier: AssetTier, score: float, size_bytes: int | None, offset: int | None, sector: str, use_pin: bool, dispatch: bool) -> bool:
        _require(not self._closed, "scheduler is closed")
        if self.resident.promote_or_touch(key, tier, use_pin):
            self._deferred_hot.pop(key, None)
            return True
        if (prev := self._executing.get(key)) is not None:
            self._update_executing_locked(key, prev, tier, score, sector, use_pin)
            return True
        if key in self._deferred_hot and tier > AssetTier.HOT:
            return False
        if (meta := self._resolve_metadata(key, size_bytes, offset)) is None:
            return False
        request = PrefetchRequest(key, tier, score, meta[1], meta[0], self.queue.generation, sector, use_pin)
        if not self._reclaim_and_reserve_locked(key, tier, meta[1], record_failure=(tier != AssetTier.HOT)):
            return self._try_defer_hot_locked(request) if tier == AssetTier.HOT else False
        self._deferred_hot.pop(key, None)
        self.queue.push(request)
        if dispatch:
            self._spawn_worker_locked()
        return True

    def submit(self, key: str, tier: AssetTier, *, priority_score: float = 1.0, size_bytes: int | None = None, physical_offset: int | None = None, sector: str = "", pinned: bool | None = None, dispatch: bool | None = None) -> bool:
        use_pin = (tier == AssetTier.HOT) if pinned is None else pinned
        should_dispatch = self._auto_dispatch if dispatch is None else dispatch
        with self._lock:
            return self._submit_locked(key, tier, priority_score, size_bytes, physical_offset, sector, use_pin, should_dispatch)

    def _switch_gate_locked(self, hot_keys: set[str], advance_generation: bool, demote_other_hot: bool) -> None:
        if advance_generation:
            self.queue.advance_generation()
        if advance_generation or (demote_other_hot and hot_keys != self._hot_keys):
            self.gate_generation += 1
        if not demote_other_hot:
            self._hot_keys.update(hot_keys)
            return
        self._hot_keys = set(hot_keys)
        self.resident.demote_except(hot_keys, target_tier=AssetTier.COLD)
        self._demote_inflight_locked(hot_keys)
        self._deferred_hot = {k: v for k, v in self._deferred_hot.items() if k in hot_keys and v[0] >= self.gate_generation}
        if advance_generation:
            for stale in self.queue.cancel_stale(keep_hot_keys=hot_keys):
                self.resident.release_inflight(stale.key)

    def observe_tier(self, sector_tiers: Mapping[AssetTier, Iterable[tuple[str, float, str]]], *, advance_generation: bool = True, demote_other_hot: bool = True, pin_hot: bool = True) -> dict[str, bool]:
        hot_keys = {item[0] for item in sector_tiers.get(AssetTier.HOT, ())}
        with self._lock:
            _require(not self._closed, "scheduler is closed")
            self._switch_gate_locked(hot_keys, advance_generation, demote_other_hot)
            admitted = {k: self._submit_locked(k, t, sc, None, None, sec, pin_hot and t == AssetTier.HOT, False) for t in (AssetTier.HOT, AssetTier.WARM, AssetTier.COLD) for k, sc, sec in sector_tiers.get(t, ())}
            if self._auto_dispatch:
                self._spawn_worker_locked()
        return admitted

    def _spawn_worker_locked(self) -> None:
        self._workers = [w for w in self._workers if not w.done()]
        if not self._closed:
            for _ in range(max(0, min(self._max_workers - len(self._workers), len(self.queue)))):
                self._workers.append(self._pool.submit(self._worker_loop))

    def _pop_next_locked(self) -> PrefetchRequest | None:
        req, discarded = self.queue.pop()
        for stale in discarded:
            self.resident.release_inflight(stale.key)
        if req is not None:
            self._executing[req.key] = req
            meta_gen = self.gate_generation if req.generation == self.queue.generation else max(0, self.gate_generation - 1)
            self._inflight_meta[req.key] = _InflightMeta(meta_gen, False, req.size_bytes)
        return req

    def _promote_deferred_hot_locked(self) -> None:
        if not self._deferred_hot or self._closed:
            return
        ordered = sorted(self._deferred_hot.items(), key=lambda x: (-x[1][0], -x[1][1].priority_score, x[1][1].physical_offset, x[0]))
        promoted, kept = False, 0
        for key, (gen, req) in ordered:
            if gen < self.gate_generation or (self._hot_keys and key not in self._hot_keys) or self.resident.promote_or_touch(key, req.tier, req.pinned):
                self._deferred_hot.pop(key, None)
                continue
            if key in self._executing:
                self._update_executing_locked(key, self._executing[key], AssetTier.HOT, req.priority_score, req.sector, req.pinned)
                continue
            if self._reclaim_and_reserve_locked(key, AssetTier.HOT, req.size_bytes, record_failure=False):
                self._deferred_hot.pop(key, None)
                self.queue.push(replace(req, generation=self.queue.generation))
                promoted = True
                continue
            if self.resident.available_bytes + self._stale_inflight_bytes_locked() - kept < req.size_bytes:
                self._deferred_hot.pop(key, None)
                self._admission_failures["hot_budget_exhausted"] += 1
                continue
            kept += req.size_bytes
        if promoted and self._auto_dispatch:
            self._spawn_worker_locked()

    def _finish_inflight_locked(self, req: PrefetchRequest, data: bytes, digest: bytes) -> None:
        final_req, meta = self._executing.pop(req.key, req), self._inflight_meta.pop(req.key, None)
        if self._closed:
            self.resident.release_inflight(req.key)
            return
        stale = self._is_stale_inflight_locked(req.key, meta, final_req)
        if stale and (self._deferred_hot or self.resident.available_bytes < req.size_bytes):
            self.resident.release_inflight(req.key)
            return
        tier = AssetTier.COLD if stale else final_req.tier
        pinned = False if stale else final_req.pinned
        self.resident.commit_inflight(req.key, ResidentEntry(data, digest, len(data), tier, pinned, perf_counter_ns()))

    def _execute_request(self, req: PrefetchRequest, *, raise_on_error: bool) -> None:
        try:
            data = bytes(self._reader(req.key))
            _require(len(data) == req.size_bytes, f"resource length changed: {req.key}")
            digest, expected = sha256(data).digest(), self._expected_digests.get(req.key)
            _require(expected is None or digest.hex() == expected, f"digest mismatch: {req.key}")
        except BaseException as error:
            with self._lock:
                self._executing.pop(req.key, None), self._inflight_meta.pop(req.key, None), self.resident.release_inflight(req.key)
                if not raise_on_error:
                    self._errors.append(error)
                self._promote_deferred_hot_locked()
                self._idle_cond.notify_all()
            if raise_on_error:
                raise
            return
        with self._lock:
            self._finish_inflight_locked(req, data, digest)
            self._promote_deferred_hot_locked()
            self._idle_cond.notify_all()

    def _worker_loop(self) -> None:
        while True:
            with self._lock:
                req = None if self._closed else self._pop_next_locked()
                if req is None:
                    self._idle_cond.notify_all()
                    return
            self._execute_request(req, raise_on_error=False)

    def step_once(self) -> str | None:
        with self._lock:
            req = self._pop_next_locked()
        if req is not None:
            self._execute_request(req, raise_on_error=True)
        return None if req is None else req.key

    def drain(self) -> list[str]:
        return list(iter(self.step_once, None))

    def wait_idle(self, timeout: float | None = None) -> bool:
        with self._lock:
            ok = self._idle_cond.wait_for(lambda: not self.queue and not self._executing and not self._deferred_hot, timeout=timeout)
            if self._errors:
                raise self._errors.pop(0)
            return ok

    def consume_sector(self, sector: str, required_keys: Iterable[str], *, terrain_key: str | None = None, cutoff_ns: int | None = None) -> tuple[dict[str, bytes], ScheduleReceipt]:
        keys, now = tuple(required_keys), perf_counter_ns()
        cutoff = now if cutoff_ns is None else min(now, cutoff_ns)
        with self._lock:
            entries = self.resident.snapshot_keys(keys, cutoff)
            ready_map = {k: e.data for k, e in entries.items()}
            req_n, rdy_n, t_ok = len(keys), len(ready_map), (terrain_key is None or terrain_key in ready_map)
            receipt = ScheduleReceipt(
                sector, self.queue.generation, req_n, rdy_n, (rdy_n / req_n) if req_n else 1.0, t_ok, t_ok and rdy_n == req_n, sum(len(v) for v in ready_map.values()),
                self.resident.resident_bytes, self.resident.inflight_bytes, self.resident.hard_memory_cap_bytes, self.resident.evicted_count, self.resident.evicted_bytes,
                self.queue.cancelled_stale_count, self.queue.cancelled_budget_count, self._admission_failures["hot_budget_exhausted"], self.queue.preemptions, dict(self._admission_failures), {k: e.digest for k, e in entries.items()},
            )
        return ready_map, receipt
