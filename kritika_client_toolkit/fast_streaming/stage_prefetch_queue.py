# 【模块职责】保存请求优先级、代际和各资源键的驻留账本。
# 【上游入口与下游输出】调度器提交或抢占请求；队列返回下一项，缓存记录读取字节。
# 【线程模型与不变量】调用方持有调度锁；同一资源的过期队列节点不能复活已取消的请求。
# 【安全修改指南（供人类与轻量 AI 阅读）】更改顺序时分别核对热区抢占、温区老化和冷区回收，不把软优先级当容量。
"""In-memory stage prefetch queue and per-key residency ledger; caller holds the scheduler lock."""
import heapq
from collections import OrderedDict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from enum import IntEnum

class PrefetchPriority(IntEnum):
    HOT = 0
    WARM = 1
    COLD = 2


@dataclass(frozen=True)
class PrefetchRequest:
    key: str
    tier: PrefetchPriority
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
    tier: PrefetchPriority
    pinned: bool
    published_ns: int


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


class PreemptiveTierQueue:
    """三层代际抢占优先队列：O(1) 惰性作废旧代际冷/温任务，并对 WARM 提供防饥饿老化。"""

    def __init__(self, aging_step: float = 0.05) -> None:
        _require(aging_step >= 0.0, "aging_step must be non-negative")
        self._aging_step = float(aging_step)
        self._heap: list[tuple[int, float, int, int, str]] = []
        self._pending: dict[str, tuple[int, PrefetchRequest]] = {}
        self._background = 0
        self._seq = self.current_round = self.generation = 0
        self.cancelled_stale_count = self.cancelled_budget_count = self.preemptions = 0

    def __len__(self) -> int:
        return len(self._pending)

    def advance_generation(self) -> int:
        self.generation += 1
        return self.generation

    def _heap_entry(self, seq, request):
        score = request.priority_score
        if request.tier == PrefetchPriority.WARM:
            score -= self._aging_step * request.enqueued_round
        return int(request.tier), -score, request.physical_offset, seq, request.key

    def _trim_obsolete(self) -> None:
        # Reprioritizing one key repeatedly must not retain every old request until the worker drains.
        if len(self._heap) > 2 * len(self._pending) + 64:
            self._heap = [self._heap_entry(seq, req) for seq, req in self._pending.values()]
            heapq.heapify(self._heap)

    def _remove_pending(self, key: str) -> PrefetchRequest:
        _, request = self._pending.pop(key)
        if request.tier > PrefetchPriority.HOT:
            self._background -= 1
        return request

    def push(self, request: PrefetchRequest) -> tuple[bool, PrefetchRequest | None]:
        existing = self._pending.get(request.key)
        if existing is not None and request.tier > existing[1].tier and request.generation <= existing[1].generation:
            return False, None
        self._seq += 1
        stored = replace(request, enqueued_round=self.current_round)
        if stored.tier == PrefetchPriority.HOT and self._background:
            self.preemptions += 1
        if existing is not None and existing[1].tier > PrefetchPriority.HOT:
            self._background -= 1
        if stored.tier > PrefetchPriority.HOT:
            self._background += 1
        self._pending[stored.key] = (self._seq, stored)
        heapq.heappush(self._heap, self._heap_entry(self._seq, stored))
        self._trim_obsolete()
        return True, (existing[1] if existing is not None else None)

    def pop(self) -> tuple[PrefetchRequest | None, list[PrefetchRequest]]:
        discarded: list[PrefetchRequest] = []
        while self._heap:
            _, _, _, seq, key = heapq.heappop(self._heap)
            entry = self._pending.get(key)
            if entry is None or entry[0] != seq:
                continue
            req = self._remove_pending(key)
            if req.tier > PrefetchPriority.HOT and req.generation < self.generation:
                self.cancelled_stale_count += 1
                discarded.append(req)
                continue
            self.current_round += 1
            self._trim_obsolete()
            return req, discarded
        return None, discarded

    def cancel_stale(self) -> list[PrefetchRequest]:
        stale = [k for k, (_, r) in self._pending.items() if r.tier > PrefetchPriority.HOT and r.generation < self.generation]
        self.cancelled_stale_count += len(stale)
        cancelled = [self._remove_pending(k) for k in stale]
        self._trim_obsolete()
        return cancelled

    def cancel_evictable(self, needed_bytes: int, max_tier_exclusive: PrefetchPriority) -> list[PrefetchRequest]:
        if needed_bytes <= 0:
            return []
        cancelled = self.cancel_stale()
        reclaimed = sum(req.size_bytes for req in cancelled)
        candidates = sorted(
            ((r.tier, r.priority_score, -r.enqueued_round, k) for k, (_, r) in self._pending.items() if r.tier > max_tier_exclusive),
            key=lambda item: (-int(item[0]), item[1], item[2], item[3]),
        )
        for _, _, _, key in candidates:
            if reclaimed >= needed_bytes:
                break
            req = self._remove_pending(key)
            self.cancelled_budget_count += 1
            reclaimed += req.size_bytes
            cancelled.append(req)
        self._trim_obsolete()
        return cancelled

    def clear_all(self) -> list[PrefetchRequest]:
        cancelled = [req for _, req in self._pending.values()]
        self._pending.clear()
        self._background = 0
        self._heap.clear()
        return cancelled


class TieredResidentCache:
    """可驱逐冷区 LRU 预算账本：严格强制 resident_bytes + inflight_bytes <= hard_memory_cap_bytes。"""

    def __init__(self, hard_memory_cap_bytes: int) -> None:
        _require(type(hard_memory_cap_bytes) is int and hard_memory_cap_bytes > 0, "cap must be positive int")
        self.hard_memory_cap_bytes = hard_memory_cap_bytes
        self._tiers: dict[PrefetchPriority, OrderedDict[str, ResidentEntry]] = {tier: OrderedDict() for tier in PrefetchPriority}
        self._key_tier: dict[str, PrefetchPriority] = {}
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
        tier = self._key_tier.get(key)
        if tier is None:
            return None
        if touch:
            self._tiers[tier].move_to_end(key)
        return self._tiers[tier][key]

    def _move_tier(self, key: str, target_tier: PrefetchPriority, pinned: bool) -> bool:
        old_tier = self._key_tier.get(key)
        if old_tier is None:
            return False
        self._tiers[target_tier][key] = replace(self._tiers[old_tier].pop(key), tier=target_tier, pinned=pinned)
        self._key_tier[key] = target_tier
        return True

    def promote_or_touch(self, key: str, tier: PrefetchPriority, pinned: bool) -> bool:
        old = self._key_tier.get(key)
        if old is None:
            return False
        return self._move_tier(key, min(old, tier), self._tiers[old][key].pinned or pinned)

    def demote_keys(self, keys: Iterable[str], target_tier: PrefetchPriority = PrefetchPriority.COLD, *, unpin: bool = True) -> int:
        return sum(
            self._move_tier(k, target_tier, False if unpin else self._tiers[old][k].pinned)
            for k in keys if (old := self._key_tier.get(k)) is not None
        )

    def demote_except(self, keep_keys: set[str], target_tier: PrefetchPriority = PrefetchPriority.COLD) -> int:
        return self.demote_keys([k for k in list(self._key_tier) if k not in keep_keys], target_tier, unpin=True)

    def evict_for_budget(self, needed_bytes: int, *, allow_tiers: tuple[PrefetchPriority, ...]) -> int:
        freed = 0
        for tier in allow_tiers:
            bucket = self._tiers[tier]
            for key in [k for k, entry in bucket.items() if not entry.pinned]:
                if freed >= needed_bytes:
                    break
                size = bucket.pop(key).size_bytes
                self._key_tier.pop(key)
                self.resident_bytes -= size
                self.evicted_count, self.evicted_bytes, freed = self.evicted_count + 1, self.evicted_bytes + size, freed + size
        self._check_invariant()
        return freed

    def reserve_inflight(self, key: str, size_bytes: int) -> bool:
        _require(size_bytes > 0, "size_bytes must be positive")
        if key in self._inflight or key in self._key_tier:
            return True
        if size_bytes > self.available_bytes:
            return False
        self._inflight[key] = size_bytes
        self.inflight_bytes += size_bytes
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
        self._tiers[entry.tier][key] = entry
        self._key_tier[key] = entry.tier
        self.resident_bytes += entry.size_bytes
        self._check_invariant()

    def snapshot_keys(self, keys: Iterable[str], cutoff_ns: int | None) -> dict[str, ResidentEntry]:
        return {k: e for k in keys if (e := self.get(k, touch=True)) is not None and (cutoff_ns is None or e.published_ns <= cutoff_ns)}
