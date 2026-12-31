# 【模块职责】关卡流式调度入口，拼装热、温、冷队列，读取资源并输出就绪回执。
# 【上游入口与下游输出】主机提交扇区和请求；读取器提供原始字节，回执报告可用资源与预算。
# 【线程模型与不变量】条件锁保护代际、队列和驻留量；异步读取须在发布前重验代际。
# 【安全修改指南（供人类与轻量 AI 阅读）】取消不能发布旧数据；调整预取顺序时保留扇区切换、校验与硬上限测试。
"""Stage prefetch entry point: storage profiles, bounded reads, and the hot/warm/cold scheduler."""
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from threading import Condition, Lock
from time import perf_counter_ns
from typing import Self

from .chd_pack import DEFAULT_WINDOW_BYTES, SegmentedPackReader
from .stage_prefetch_queue import (
    PrefetchPriority, PrefetchRequest, PreemptiveTierQueue, ResidentEntry,
    ScheduleReceipt, TieredResidentCache, _require,
)
from .stage_storage import (
    AdaptiveConcurrencyController, ExtentCoalescer, ExtentEntry, ExtentRead, ExtentSpan,
    MAX_EXTENT_BYTES_LIMIT, MAX_INFLIGHT_LIMIT, SeekStats,
    StorageMediaAdapter, StorageMediaProfile, StorageTier, measure_seek_stats,
)
from .stream_memory import (
    BakePermit, DEFAULT_HARD_CAP_BYTES, MemoryResidencyHardLock, MIP_BYTES_PER_PIXEL,
    MipBakeBudgetGuard, TIER_COLD, TIER_HOT, TIER_WARM,
)

# Retain the logical-priority spelling for callers; extent and stage schedulers use the same enum.
AssetTier = PrefetchPriority


def _locate_from_cache(cache, key: str) -> tuple[int, int]:
    _, record = cache.index.locate(key)
    return record.offset, record.decoded


class StagePrefetchScheduler:
    """确定性三级流式预取调度器：只读组合 ResourceCache/Index，支持抢占、老化与冷区 LRU 淘汰。"""

    def __init__(
        self, hard_memory_cap_bytes: int, *, cache=None, reader: Callable[[str], bytes] | None = None,
        locator: Callable[[str], tuple[int, int]] | None = None, expected_digests: Mapping[str, str] | None = None,
        max_workers: int = 2, aging_step: float = 0.05, pool: ThreadPoolExecutor | None = None, auto_dispatch: bool = True,
    ) -> None:
        _require(cache is not None or reader is not None, "cache or reader callback required")
        _require(type(max_workers) is int and 1 <= max_workers <= 16, "invalid max_workers")
        self._reader, self._locator = (reader if reader is not None else cache.read), locator
        if self._locator is None and cache is not None:
            self._locator = lambda key: _locate_from_cache(cache, key)
        self._expected_digests = dict(expected_digests or ())
        self.resident, self.queue = TieredResidentCache(hard_memory_cap_bytes), PreemptiveTierQueue(aging_step)
        self._lock = Lock()
        self._idle_cond = Condition(self._lock)
        self._executing, self._admission_failures, self._errors = {}, Counter(), []
        self._max_workers, self._auto_dispatch, self._owned_pool = max_workers, auto_dispatch, pool is None
        self._pool = pool or ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="l158")
        self._workers, self._closed = [], False

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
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

    def _reclaim_and_reserve_locked(self, key: str, tier: AssetTier, needed: int) -> bool:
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
        if self.resident.available_bytes < needed:
            self._admission_failures["hot_budget_exhausted" if tier == AssetTier.HOT else "over_budget"] += 1
            return False
        return self.resident.reserve_inflight(key, needed)

    def submit(
        self, key: str, tier: AssetTier, *, priority_score: float = 1.0, size_bytes: int | None = None,
        physical_offset: int | None = None, sector: str = "", pinned: bool | None = None, dispatch: bool | None = None,
    ) -> bool:
        use_pin = (tier == AssetTier.HOT) if pinned is None else pinned
        should_dispatch = self._auto_dispatch if dispatch is None else dispatch
        with self._lock:
            _require(not self._closed, "scheduler is closed")
            if self.resident.promote_or_touch(key, tier, use_pin):
                return True
            if (prev := self._executing.get(key)) is not None:
                self._executing[key] = replace(
                    prev, tier=min(prev.tier, tier), priority_score=max(prev.priority_score, priority_score),
                    generation=self.queue.generation, sector=sector or prev.sector, pinned=prev.pinned or use_pin,
                )
                return True
            meta = self._resolve_metadata(key, size_bytes, physical_offset)
            if meta is None or not self._reclaim_and_reserve_locked(key, tier, meta[1]):
                return False
            self.queue.push(PrefetchRequest(key, tier, priority_score, meta[1], meta[0], self.queue.generation, sector, use_pin))
            if should_dispatch:
                self._spawn_worker_locked()
            return True

    def observe_tier(
        self, sector_tiers: Mapping[AssetTier, Iterable[tuple[str, float, str]]], *,
        advance_generation: bool = True, demote_other_hot: bool = True, pin_hot: bool = True,
    ) -> dict[str, bool]:
        # HOT can be a one-shot iterator; protect it from demotion and submit the same entries.
        hot_items = tuple(sector_tiers.get(AssetTier.HOT, ()))
        hot_keys = {key for key, _, _ in hot_items}
        with self._lock:
            _require(not self._closed, "scheduler is closed")
            if advance_generation:
                self.queue.advance_generation()
            if demote_other_hot:
                self.resident.demote_except(hot_keys, target_tier=AssetTier.COLD)
        admitted = {}
        for tier in AssetTier:
            items = hot_items if tier == AssetTier.HOT else sector_tiers.get(tier, ())
            for key, score, sector in items:
                admitted[key] = self.submit(
                    key, tier, priority_score=score, sector=sector,
                    pinned=pin_hot and tier == AssetTier.HOT, dispatch=False,
                )
        if self._auto_dispatch:
            with self._lock:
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
        return req

    def _execute_request(self, req: PrefetchRequest, *, raise_on_error: bool) -> None:
        try:
            data = bytes(self._reader(req.key))
            _require(len(data) == req.size_bytes, f"resource length changed: {req.key}")
            digest, expected = sha256(data).digest(), self._expected_digests.get(req.key)
            _require(expected is None or digest.hex() == expected, f"digest mismatch: {req.key}")
        except BaseException as error:
            with self._lock:
                self._executing.pop(req.key, None)
                self.resident.release_inflight(req.key)
                if not raise_on_error:
                    self._errors.append(error)
                self._idle_cond.notify_all()
            if raise_on_error:
                raise
            return
        with self._lock:
            final_req = self._executing.pop(req.key, req)
            if self._closed:
                self.resident.release_inflight(req.key)
            else:
                self.resident.commit_inflight(req.key, ResidentEntry(data, digest, len(data), final_req.tier, final_req.pinned, perf_counter_ns()))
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
            ok = self._idle_cond.wait_for(lambda: not self.queue and not self._executing, timeout=timeout)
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
                sector, self.queue.generation, req_n, rdy_n, (rdy_n / req_n) if req_n else 1.0, t_ok, t_ok and rdy_n == req_n,
                sum(len(v) for v in ready_map.values()), self.resident.resident_bytes, self.resident.inflight_bytes,
                self.resident.hard_memory_cap_bytes, self.resident.evicted_count, self.resident.evicted_bytes,
                self.queue.cancelled_stale_count, self.queue.cancelled_budget_count, self._admission_failures["hot_budget_exhausted"],
                self.queue.preemptions, dict(self._admission_failures), {k: e.digest for k, e in entries.items()},
            )
        return ready_map, receipt

__all__ = [
    "AdaptiveConcurrencyController", "AssetTier", "BakePermit", "DEFAULT_HARD_CAP_BYTES", "DEFAULT_WINDOW_BYTES",
    "ExtentCoalescer", "ExtentEntry", "ExtentRead", "ExtentSpan", "MAX_EXTENT_BYTES_LIMIT", "MAX_INFLIGHT_LIMIT",
    "MIP_BYTES_PER_PIXEL", "MemoryResidencyHardLock", "MipBakeBudgetGuard", "PrefetchPriority", "PrefetchRequest",
    "PreemptiveTierQueue", "ResidentEntry", "ScheduleReceipt", "SeekStats", "SegmentedPackReader",
    "StagePrefetchScheduler", "StorageMediaAdapter", "StorageMediaProfile", "StorageTier", "TIER_COLD", "TIER_HOT",
    "TIER_WARM", "TieredResidentCache", "measure_seek_stats",
]
