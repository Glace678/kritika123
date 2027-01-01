# 【模块职责】统一副本流式预取调度主模块：合流冷/热抢占队列、物理偏移合并、介质自适应并发、分段滑动读盘、32 位驻留硬锁与 Mip 烘焙闸门。
# 【上游入口与下游输出】只读组合 CHD Index/warmup.blk 或 ResourceCache；输出已校验资源字节、调度回执、寻道统计与受控烘焙许可。
# 【线程模型与不变量】MemoryResidencyHardLock 为唯一内存账本，恒满足 resident_bytes + inflight_bytes + active_window_bytes <= hard_cap_bytes；HDD 稳态单线程顺序读，NVMe 上限 4。
# 【安全修改指南（供人类与轻量 AI 阅读）】严禁修改 chd_blocks/chd_pack 或跳过 CRC32C/SHA-256 校验；改动后运行 python3 -m unittest discover -s tests -p 'test_l158_*.py'。

from collections import Counter, OrderedDict, deque
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import Enum, IntEnum
from hashlib import sha256
import heapq
import math
import mmap
import os
from pathlib import Path
import subprocess
import threading
import time
from typing import Self

from .chd_blocks import LIMIT, decompress
from .chd_hash import canonical, crc32c
from .chd_pack import MAX_PACK
from .chd_perfect_hash import Index, LZ4, STORED, WITH_CRC


MAX_EXTENT_BYTES_LIMIT = 2 << 20
MAX_INFLIGHT_LIMIT = 4
HDD_GAP_BYTES = 64 << 10
SATA_GAP_BYTES = 16 << 10
NVME_GAP_BYTES = 4 << 10
HDD_P90_LATENCY_MS = 6.0
HDD_MIN_RANDOM_IOPS = 300.0
HDD_CONFIRM_STREAK = 3
SATA_RECOVER_LATENCY_MS = 4.5
SATA_CONFIRM_STREAK = 3
NVME_MAX_LATENCY_MS = 0.5
NVME_MIN_THROUGHPUT_MIB_S = 400.0
NVME_CONFIRM_STREAK = 5
NVME_DEGRADE_LATENCY_MS = 0.8

DEFAULT_WINDOW_BYTES = 16 << 20
DEFAULT_HARD_CAP_BYTES = 192 << 20
MIP_BYTES_PER_PIXEL = 28
MAX_MIP_EDGE = 16384
MAX_MIP_PIXELS = 16 * 1024 * 1024


class AssetTier(IntEnum):
    """Unified L158 asset residency & prefetch priority tier (HOT > WARM > COLD)."""

    HOT = 0
    WARM = 1
    COLD = 2


# Zero-overhead compatibility aliases for PR #79 (PrefetchPriority) and PR #82 (TIER_*).
PrefetchPriority = AssetTier
TIER_HOT = AssetTier.HOT
TIER_WARM = AssetTier.WARM
TIER_COLD = AssetTier.COLD
VALID_TIERS = (TIER_COLD, TIER_WARM, TIER_HOT)


class StorageTier(Enum):
    AUTO = "auto"
    HDD = "hdd"
    SATA_SSD = "sata_ssd"
    NVME = "nvme"


@dataclass(frozen=True)
class StorageMediaProfile:
    tier: StorageTier
    max_inflight: int
    max_gap_bytes: int
    max_extent_bytes: int
    allow_cold_prefetch: bool


TIER_PROFILES = {
    StorageTier.HDD: StorageMediaProfile(StorageTier.HDD, 1, HDD_GAP_BYTES, MAX_EXTENT_BYTES_LIMIT, False),
    StorageTier.SATA_SSD: StorageMediaProfile(StorageTier.SATA_SSD, 2, SATA_GAP_BYTES, MAX_EXTENT_BYTES_LIMIT, True),
    StorageTier.NVME: StorageMediaProfile(StorageTier.NVME, MAX_INFLIGHT_LIMIT, NVME_GAP_BYTES, MAX_EXTENT_BYTES_LIMIT, True),
}


@dataclass(frozen=True)
class ExtentEntry:
    key: str
    offset: int
    stored: int
    decoded: int
    codec: int
    checksum: int
    priority: AssetTier = AssetTier.WARM

    @property
    def end(self) -> int:
        return self.offset + self.stored


@dataclass(frozen=True)
class ExtentSpan:
    start_offset: int
    end_offset: int
    entries: tuple
    priority: AssetTier = AssetTier.WARM

    @property
    def total_bytes(self) -> int:
        return self.end_offset - self.start_offset

    @property
    def payload_bytes(self) -> int:
        return sum(entry.stored for entry in self.entries)

    @property
    def gap_bytes(self) -> int:
        return self.total_bytes - self.payload_bytes


ExtentRead = ExtentSpan


@dataclass(frozen=True)
class SeekStats:
    total_jump_bytes: int
    optimal_jump_bytes: int
    backward_seeks: int
    amplification_ratio: float


@dataclass(frozen=True)
class BakePermit:
    width: int
    height: int
    estimated_bytes: int
    cold_freed_bytes: int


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


def _validate_positive_int(value, name: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _validate_non_negative_int(value, name: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


def _normalize_tier(tier) -> AssetTier:
    if isinstance(tier, AssetTier):
        return tier
    if isinstance(tier, str):
        upper = tier.strip().upper()
        if upper in AssetTier.__members__:
            return AssetTier[upper]
    raise ValueError(f"unsupported asset tier: {tier!r}")


_normalize_priority = _normalize_tier


def _validate_extent_limits(max_gap_bytes: int, max_extent_bytes: int) -> None:
    if max_gap_bytes < 0:
        raise ValueError("max_gap_bytes must be non-negative")
    if not 0 < max_extent_bytes <= MAX_EXTENT_BYTES_LIMIT:
        raise ValueError("max_extent_bytes must be within 1 byte to 2 MiB")


def _percentile(values, ratio: float) -> float:
    ordered = sorted(values)
    rank = max(1, math.ceil(len(ordered) * ratio))
    return ordered[rank - 1]


def _locate_from_index(index, key: str) -> tuple[int, int]:
    _, record = index.locate(key)
    return record.offset, record.decoded


def _locate_from_cache(cache, key: str) -> tuple[int, int]:
    return _locate_from_index(cache.index, key)


def measure_seek_stats(offsets) -> SeekStats:
    sequence = list(offsets)
    if len(sequence) < 2:
        return SeekStats(0, 0, 0, 1.0)
    total_jump = 0
    backward = 0
    for prev, curr in zip(sequence, sequence[1:]):
        total_jump += abs(curr - prev)
        if curr < prev:
            backward += 1
    optimal_jump = max(sequence) - min(sequence)
    ratio = 1.0 if optimal_jump == 0 else total_jump / optimal_jump
    return SeekStats(total_jump, optimal_jump, backward, ratio)


class ExtentCoalescer:
    def __init__(self, index, max_gap_bytes=HDD_GAP_BYTES, max_extent_bytes=MAX_EXTENT_BYTES_LIMIT):
        _validate_extent_limits(max_gap_bytes, max_extent_bytes)
        self.index = index
        self.max_gap_bytes = max_gap_bytes
        self.max_extent_bytes = max_extent_bytes

    def locate_entries(self, keys, priority=AssetTier.WARM):
        bucket = _normalize_tier(priority)
        seen = set()
        entries = []
        for key in keys:
            norm = canonical(key)
            if norm in seen:
                continue
            seen.add(norm)
            _, record = self.index.locate(key)
            if record.codec not in {STORED, LZ4} or record.flags != WITH_CRC:
                raise ValueError(f"resource does not have a trusted payload: {key}")
            if record.decoded > LIMIT:
                raise ValueError(f"excessive decoded size for {key}")
            entries.append(ExtentEntry(
                key, record.offset, record.stored, record.decoded, record.codec, record.checksum, bucket,
            ))
        entries.sort(key=lambda item: (item.offset, item.stored, item.key))
        return entries

    def coalesce(self, keys, *, priority=AssetTier.WARM, max_gap_bytes=None, max_extent_bytes=None):
        gap_limit = self.max_gap_bytes if max_gap_bytes is None else max_gap_bytes
        span_limit = self.max_extent_bytes if max_extent_bytes is None else max_extent_bytes
        _validate_extent_limits(gap_limit, span_limit)
        entries = self.locate_entries(keys, priority=priority)
        if not entries:
            return []
        return self._merge_sorted_entries(entries, gap_limit, span_limit)

    def _merge_sorted_entries(self, entries, gap_limit: int, span_limit: int):
        spans = []
        group = [entries[0]]
        span_start = entries[0].offset
        span_end = entries[0].end
        for entry in entries[1:]:
            gap = entry.offset - span_end
            candidate_end = max(span_end, entry.end)
            if gap <= gap_limit and candidate_end - span_start <= span_limit:
                group.append(entry)
                span_end = candidate_end
                continue
            spans.append(ExtentSpan(span_start, span_end, tuple(group), group[0].priority))
            group = [entry]
            span_start = entry.offset
            span_end = entry.end
        spans.append(ExtentSpan(span_start, span_end, tuple(group), group[0].priority))
        return spans

    def coalesce_buckets(self, buckets, *, max_gap_bytes=None, max_extent_bytes=None, allow_cold=True):
        normalized = {_normalize_tier(raw_prio): list(raw_keys) for raw_prio, raw_keys in buckets.items()}
        claimed = set()
        spans = []
        for prio in (AssetTier.HOT, AssetTier.WARM, AssetTier.COLD):
            if prio == AssetTier.COLD and not allow_cold:
                continue
            filtered = self._filter_unclaimed(normalized.get(prio, ()), claimed)
            if not filtered:
                continue
            spans.extend(self.coalesce(
                filtered, priority=prio, max_gap_bytes=max_gap_bytes, max_extent_bytes=max_extent_bytes,
            ))
        return spans

    @staticmethod
    def _filter_unclaimed(keys, claimed):
        selected = []
        for key in keys:
            norm = canonical(key)
            if norm not in claimed:
                claimed.add(norm)
                selected.append(key)
        return selected

    @staticmethod
    def decode_span(span, raw_span):
        if len(raw_span) < span.total_bytes:
            raise ValueError("short extent read buffer")
        view = memoryview(raw_span)
        decoded = {}
        for entry in span.entries:
            rel_start = entry.offset - span.start_offset
            rel_end = rel_start + entry.stored
            payload = bytes(view[rel_start:rel_end])
            if entry.codec == LZ4:
                payload = decompress(payload, entry.decoded)
            if len(payload) != entry.decoded or crc32c(payload) != entry.checksum:
                raise ValueError(f"resource integrity mismatch for {entry.key}")
            decoded[entry.key] = payload
        return decoded

    def read_span(self, span, backing):
        if callable(backing):
            raw_span = backing(span.start_offset, span.total_bytes)
        else:
            if span.end_offset > len(backing):
                raise ValueError("extent range exceeds backing length")
            raw_span = backing[span.start_offset:span.end_offset]
        return self.decode_span(span, raw_span)


class AdaptiveConcurrencyController:
    def __init__(self, tier=StorageTier.AUTO, window_size=16):
        if not isinstance(tier, StorageTier):
            raise ValueError("tier must be a StorageTier")
        if window_size < 3:
            raise ValueError("window_size must be at least 3")
        self._lock = threading.Lock()
        self.configured_tier = tier
        self._current_tier = StorageTier.SATA_SSD if tier == StorageTier.AUTO else tier
        self._random_latencies = deque(maxlen=window_size)
        self._throughputs = deque(maxlen=window_size)
        self._hdd_streak = 0
        self._nvme_streak = 0
        self._sata_streak = 0
        self._transition_count = 0

    @property
    def tier(self) -> StorageTier:
        with self._lock:
            return self._current_tier

    @property
    def profile(self) -> StorageMediaProfile:
        with self._lock:
            return TIER_PROFILES[self._current_tier]

    @property
    def max_inflight(self) -> int:
        return self.profile.max_inflight

    @property
    def max_gap_bytes(self) -> int:
        return self.profile.max_gap_bytes

    @property
    def max_extent_bytes(self) -> int:
        return self.profile.max_extent_bytes

    @property
    def allow_cold_prefetch(self) -> bool:
        return self.profile.allow_cold_prefetch

    @property
    def transition_count(self) -> int:
        with self._lock:
            return self._transition_count

    def record_sample(self, latency_ms, bytes_read, *, is_random=True, throughput_mib_s=None, random_iops=None):
        if latency_ms < 0 or bytes_read < 0:
            raise ValueError("latency_ms and bytes_read must be non-negative")
        computed_tp = self._resolve_throughput(latency_ms, bytes_read, throughput_mib_s)
        with self._lock:
            if is_random:
                self._random_latencies.append(float(latency_ms))
            if computed_tp > 0.0:
                self._throughputs.append(computed_tp)
            if self.configured_tier == StorageTier.AUTO:
                self._evaluate_transition(latency_ms, computed_tp, random_iops)
            return TIER_PROFILES[self._current_tier]

    @staticmethod
    def _resolve_throughput(latency_ms, bytes_read, throughput_mib_s):
        if throughput_mib_s is not None:
            if throughput_mib_s < 0:
                raise ValueError("throughput_mib_s must be non-negative")
            return float(throughput_mib_s)
        if latency_ms > 0.0 and bytes_read > 0:
            return (bytes_read / (1024.0 * 1024.0)) / (latency_ms / 1000.0)
        return 0.0

    def _evaluate_transition(self, latency_ms, sample_tp, random_iops):
        p90_ms = _percentile(self._random_latencies, 0.90) if self._random_latencies else float(latency_ms)
        avg_tp = sum(self._throughputs) / len(self._throughputs) if self._throughputs else sample_tp
        inflight = TIER_PROFILES[self._current_tier].max_inflight
        est_iops = self._estimate_iops(p90_ms, inflight, random_iops)
        if p90_ms >= HDD_P90_LATENCY_MS or est_iops < HDD_MIN_RANDOM_IOPS:
            self._hdd_streak += 1
            self._nvme_streak = 0
            self._sata_streak = 0
            if self._hdd_streak >= HDD_CONFIRM_STREAK:
                self._set_tier(StorageTier.HDD)
            return
        if latency_ms <= NVME_MAX_LATENCY_MS and sample_tp >= NVME_MIN_THROUGHPUT_MIB_S and avg_tp >= NVME_MIN_THROUGHPUT_MIB_S:
            self._nvme_streak += 1
            self._hdd_streak = 0
            self._sata_streak = 0
            if self._nvme_streak >= NVME_CONFIRM_STREAK:
                self._set_tier(StorageTier.NVME)
            return
        self._evaluate_sata_recovery(p90_ms)

    def _evaluate_sata_recovery(self, p90_ms):
        self._hdd_streak = 0
        self._nvme_streak = 0
        if self._current_tier == StorageTier.HDD and p90_ms < SATA_RECOVER_LATENCY_MS:
            self._sata_streak += 1
        elif self._current_tier == StorageTier.NVME and p90_ms > NVME_DEGRADE_LATENCY_MS:
            self._sata_streak += 1
        elif self._current_tier == StorageTier.SATA_SSD:
            self._sata_streak = 0
        if self._sata_streak >= SATA_CONFIRM_STREAK:
            self._set_tier(StorageTier.SATA_SSD)

    @staticmethod
    def _estimate_iops(p90_ms, inflight, random_iops):
        if random_iops is not None:
            return float(random_iops)
        if p90_ms <= 0.0:
            return float("inf")
        return (inflight * 1000.0) / p90_ms

    def _set_tier(self, target):
        if self._current_tier != target:
            self._current_tier = target
            self._transition_count += 1
        self._hdd_streak = 0
        self._nvme_streak = 0
        self._sata_streak = 0


class StorageMediaAdapter:
    def __init__(self, index, backing, controller=None):
        self.controller = controller or AdaptiveConcurrencyController(StorageTier.AUTO)
        self.backing = backing
        self.coalescer = ExtentCoalescer(
            index, max_gap_bytes=self.controller.max_gap_bytes, max_extent_bytes=self.controller.max_extent_bytes,
        )

    def plan_buckets(self, buckets):
        profile = self.controller.profile
        return self.coalescer.coalesce_buckets(
            buckets, max_gap_bytes=profile.max_gap_bytes,
            max_extent_bytes=profile.max_extent_bytes, allow_cold=profile.allow_cold_prefetch,
        )

    def execute_buckets(self, buckets, *, measure_io=True):
        spans = self.plan_buckets(buckets)
        if not spans:
            return {}, spans
        inflight = min(self.controller.max_inflight, MAX_INFLIGHT_LIMIT)
        if inflight <= 1 or len(spans) == 1:
            return self._run_sequential(spans, measure_io), spans
        return self._run_concurrent(spans, inflight, measure_io), spans

    def _run_sequential(self, spans, measure_io):
        results = {}
        for span in spans:
            results.update(self._read_one(span, measure_io))
        return results

    def _run_concurrent(self, spans, inflight, measure_io):
        results = {}
        with ThreadPoolExecutor(max_workers=inflight, thread_name_prefix="l158-prefetch") as pool:
            futures = [pool.submit(self._read_one, span, measure_io) for span in spans]
            for future in futures:
                results.update(future.result())
        return results

    def _read_one(self, span, measure_io):
        start_ns = time.perf_counter_ns()
        decoded = self.coalescer.read_span(span, self.backing)
        elapsed_ms = (time.perf_counter_ns() - start_ns) / 1_000_000.0
        if measure_io:
            self.controller.record_sample(elapsed_ms, span.total_bytes, is_random=True)
        return decoded


class MemoryResidencyHardLock:
    """Single global 32-bit memory residency ledger with deterministic LRU eviction."""

    def __init__(self, hard_cap_bytes=DEFAULT_HARD_CAP_BYTES):
        self.hard_cap_bytes = _validate_positive_int(hard_cap_bytes, "hard_cap_bytes")
        self._lock = threading.RLock()
        self._tiers: dict[AssetTier, OrderedDict[str, int]] = {tier: OrderedDict() for tier in VALID_TIERS}
        self._entry_tier: dict[str, AssetTier] = {}
        self._pinned: set[str] = set()
        self._eviction_callbacks: list[Callable[[str], None]] = []
        self._anon_seq = 0
        self.resident_bytes = 0
        self.inflight_bytes = 0
        self.active_window_bytes = 0
        self.peak_bytes = 0
        self.eviction_count = 0
        self.evicted_bytes = 0
        self.rejected_count = 0

    def register_eviction_callback(self, callback: Callable[[str], None]) -> None:
        with self._lock:
            self._eviction_callbacks.append(callback)

    def _notify_evicted(self, key: str) -> None:
        for callback in self._eviction_callbacks:
            callback(key)

    @property
    def total_bytes(self) -> int:
        with self._lock:
            return self._current_total()

    @property
    def available_bytes(self) -> int:
        with self._lock:
            return self.hard_cap_bytes - self._current_total()

    def _current_total(self) -> int:
        return self.resident_bytes + self.inflight_bytes + self.active_window_bytes

    def _record_peak(self) -> None:
        current = self._current_total()
        if current > self.peak_bytes:
            self.peak_bytes = current

    def _pop_resident_locked(self, tier: AssetTier, key: str, *, count_eviction: bool) -> int:
        size = self._tiers[tier].pop(key)
        del self._entry_tier[key]
        self._pinned.discard(key)
        self.resident_bytes -= size
        if count_eviction:
            self.eviction_count += 1
            self.evicted_bytes += size
        self._notify_evicted(key)
        return size

    def _evict_from_tier(self, tier: AssetTier, needed_free: int, exclude_key=None) -> int:
        bucket = self._tiers[tier]
        freed = 0
        for candidate in list(bucket.keys()):
            if self.hard_cap_bytes - self._current_total() >= needed_free:
                break
            if candidate == exclude_key or candidate in self._pinned:
                continue
            freed += self._pop_resident_locked(tier, candidate, count_eviction=True)
        return freed

    def _ensure_headroom(self, needed_bytes: int, tiers, exclude_key=None) -> bool:
        if needed_bytes <= 0:
            return True
        if self._current_total() + needed_bytes <= self.hard_cap_bytes:
            return True
        for raw_tier in tiers:
            self._evict_from_tier(_normalize_tier(raw_tier), needed_bytes, exclude_key=exclude_key)
            if self._current_total() + needed_bytes <= self.hard_cap_bytes:
                return True
        return self._current_total() + needed_bytes <= self.hard_cap_bytes

    def _next_key(self, key) -> str:
        if key is not None:
            return key
        self._anon_seq += 1
        return f"__anon_{self._anon_seq}"

    def contains(self, key: str) -> bool:
        with self._lock:
            return key in self._entry_tier

    def tier_of(self, key: str) -> AssetTier | None:
        with self._lock:
            return self._entry_tier.get(key)

    def is_pinned(self, key: str) -> bool:
        with self._lock:
            return key in self._pinned

    def keys(self) -> list[str]:
        with self._lock:
            return list(self._entry_tier.keys())

    def try_acquire(self, size_bytes, tier=AssetTier.WARM, key=None, *, evict_hot=False, pinned=False) -> bool:
        _validate_non_negative_int(size_bytes, "size_bytes")
        norm_tier = _normalize_tier(tier)
        with self._lock:
            entry_key = self._next_key(key)
            old_tier = self._entry_tier.get(entry_key)
            old_size = self._tiers[old_tier][entry_key] if old_tier is not None else 0
            delta = size_bytes - old_size
            evict_order = (AssetTier.COLD, AssetTier.WARM, AssetTier.HOT) if evict_hot else (AssetTier.COLD, AssetTier.WARM)
            if not self._ensure_headroom(delta, evict_order, exclude_key=entry_key):
                self.rejected_count += 1
                return False
            if old_tier is not None:
                del self._tiers[old_tier][entry_key]
            self._tiers[norm_tier][entry_key] = size_bytes
            self._entry_tier[entry_key] = norm_tier
            if pinned:
                self._pinned.add(entry_key)
            else:
                self._pinned.discard(entry_key)
            self.resident_bytes += delta
            self._record_peak()
            return True

    def touch(self, key: str) -> bool:
        with self._lock:
            tier = self._entry_tier.get(key)
            if tier is None:
                return False
            self._tiers[tier].move_to_end(key)
            return True

    def set_entry_tier(self, key: str, target_tier, *, pinned: bool | None = None) -> bool:
        norm_target = _normalize_tier(target_tier)
        with self._lock:
            old_tier = self._entry_tier.get(key)
            if old_tier is None:
                return False
            size = self._tiers[old_tier].pop(key)
            self._tiers[norm_target][key] = size
            self._entry_tier[key] = norm_target
            if pinned is True:
                self._pinned.add(key)
            elif pinned is False:
                self._pinned.discard(key)
            return True

    def release(self, key: str) -> int:
        with self._lock:
            tier = self._entry_tier.get(key)
            if tier is None:
                return 0
            return self._pop_resident_locked(tier, key, count_eviction=False)

    def demote_tier(self, source_tier, target_tier, *, unpin: bool = True) -> int:
        norm_source = _normalize_tier(source_tier)
        norm_target = _normalize_tier(target_tier)
        if norm_source == norm_target:
            return 0
        with self._lock:
            moved = 0
            source = self._tiers[norm_source]
            target = self._tiers[norm_target]
            while source:
                entry_key, size = source.popitem(last=False)
                target[entry_key] = size
                self._entry_tier[entry_key] = norm_target
                if unpin:
                    self._pinned.discard(entry_key)
                moved += 1
            return moved

    def evict_bytes(self, needed_bytes: int, *, allow_tiers=(AssetTier.COLD, AssetTier.WARM), exclude_key=None) -> int:
        if needed_bytes <= 0:
            return 0
        with self._lock:
            freed = 0
            for raw_tier in allow_tiers:
                tier = _normalize_tier(raw_tier)
                bucket = self._tiers[tier]
                for candidate in list(bucket.keys()):
                    if freed >= needed_bytes:
                        return freed
                    if candidate == exclude_key or candidate in self._pinned:
                        continue
                    freed += self._pop_resident_locked(tier, candidate, count_eviction=True)
            return freed

    def shrink_cold(self, target_free_bytes=None) -> int:
        with self._lock:
            bucket = self._tiers[AssetTier.COLD]
            freed = 0
            for entry_key in list(bucket.keys()):
                if target_free_bytes is not None and self.available_bytes >= target_free_bytes:
                    break
                if entry_key in self._pinned:
                    continue
                freed += self._pop_resident_locked(AssetTier.COLD, entry_key, count_eviction=True)
            return freed

    def reserve_inflight(self, size_bytes, *, shrink_tiers=(AssetTier.COLD, AssetTier.WARM)) -> bool:
        _validate_non_negative_int(size_bytes, "size_bytes")
        with self._lock:
            if not self._ensure_headroom(size_bytes, shrink_tiers):
                self.rejected_count += 1
                return False
            self.inflight_bytes += size_bytes
            self._record_peak()
            return True

    def release_inflight(self, size_bytes) -> None:
        _validate_non_negative_int(size_bytes, "size_bytes")
        with self._lock:
            if size_bytes > self.inflight_bytes:
                raise ValueError("cannot release more inflight bytes than reserved")
            self.inflight_bytes -= size_bytes

    def commit_inflight_entry(self, key: str, size_bytes: int, tier, *, pinned: bool = False) -> None:
        _validate_non_negative_int(size_bytes, "size_bytes")
        norm_tier = _normalize_tier(tier)
        with self._lock:
            if size_bytes > self.inflight_bytes:
                raise ValueError("cannot commit more inflight bytes than reserved")
            self.inflight_bytes -= size_bytes
            old_tier = self._entry_tier.get(key)
            if old_tier is not None:
                old_size = self._tiers[old_tier].pop(key)
                self.resident_bytes -= old_size
            self._tiers[norm_tier][key] = size_bytes
            self._entry_tier[key] = norm_tier
            if pinned:
                self._pinned.add(key)
            else:
                self._pinned.discard(key)
            self.resident_bytes += size_bytes
            self._record_peak()

    def set_active_window(self, size_bytes) -> bool:
        _validate_non_negative_int(size_bytes, "size_bytes")
        with self._lock:
            delta = size_bytes - self.active_window_bytes
            if delta > 0 and not self._ensure_headroom(delta, (AssetTier.COLD, AssetTier.WARM)):
                self.rejected_count += 1
                return False
            self.active_window_bytes = size_bytes
            self._record_peak()
            return True

    def stats(self) -> dict:
        with self._lock:
            tier_bytes = {tier: sum(bucket.values()) for tier, bucket in self._tiers.items()}
            tier_counts = {tier: len(bucket) for tier, bucket in self._tiers.items()}
            return {
                "hard_cap_bytes": self.hard_cap_bytes,
                "resident_bytes": self.resident_bytes,
                "inflight_bytes": self.inflight_bytes,
                "active_window_bytes": self.active_window_bytes,
                "total_bytes": self._current_total(),
                "peak_bytes": self.peak_bytes,
                "eviction_count": self.eviction_count,
                "evicted_bytes": self.evicted_bytes,
                "rejected_count": self.rejected_count,
                "tier_bytes": tier_bytes,
                "tier_counts": tier_counts,
            }


class SegmentedPackReader:
    """Bounded-window reader for warmup.blk avoiding full-file 32-bit mmap."""

    def __init__(
        self,
        directory,
        *,
        window_bytes=DEFAULT_WINDOW_BYTES,
        io_mode="pread",
        memory_lock=None,
    ):
        self.directory = Path(directory)
        self.window_bytes = _validate_positive_int(window_bytes, "window_bytes")
        if self.window_bytes > MAX_PACK:
            raise ValueError("window_bytes exceeds MAX_PACK")
        if io_mode not in {"pread", "mmap"}:
            raise ValueError("io_mode must be 'pread' or 'mmap'")
        if io_mode == "mmap" and self.window_bytes < mmap.ALLOCATIONGRANULARITY:
            raise ValueError("mmap window_bytes must be >= mmap.ALLOCATIONGRANULARITY")
        self.io_mode = io_mode
        self.memory_lock = memory_lock
        self._io_lock = threading.Lock()
        self._window_lock = threading.Lock()
        self._active_windows: dict[int, int] = {}
        self._closed = False
        self.active_window_bytes = 0
        self.peak_window_bytes = 0
        self.read_count = 0
        self.span_read_count = 0
        self.bytes_read = 0
        self.raw_bytes_read = 0
        self.index = Index(self.directory / "fast_vfs_chd.idx")
        try:
            self._file = (self.directory / "warmup.blk").open("rb")
            self.file_size = self._file.seek(0, 2)
            if self.index.archives != 1 or not 0 < self.file_size <= MAX_PACK:
                raise ValueError("wrong private pack size")
            self._fd = self._file.fileno()
        except Exception:
            self._cleanup_on_error()
            raise

    def _cleanup_on_error(self):
        file_obj = getattr(self, "_file", None)
        if file_obj is not None:
            file_obj.close()
        self.index.data.close()

    def _set_window(self, size: int) -> None:
        tid = threading.get_ident()
        with self._window_lock:
            prev = self._active_windows.get(tid, 0)
            total = self.active_window_bytes - prev + size
            if self.memory_lock is not None and not self.memory_lock.set_active_window(total):
                raise MemoryError("segmented window exceeds hard memory cap")
            if size == 0:
                self._active_windows.pop(tid, None)
            else:
                self._active_windows[tid] = size
            self.active_window_bytes = total
            if total > self.peak_window_bytes:
                self.peak_window_bytes = total

    def _pread_exact(self, offset: int, length: int) -> bytes:
        pieces = []
        cursor = offset
        remaining = length
        while remaining > 0:
            chunk_len = min(remaining, self.window_bytes)
            self._set_window(chunk_len)
            chunk = self._read_at(cursor, chunk_len)
            if not chunk:
                raise OSError("unexpected EOF while reading warmup.blk")
            pieces.append(chunk)
            cursor += len(chunk)
            remaining -= len(chunk)
        return b"".join(pieces)

    def _read_at(self, offset: int, length: int) -> bytes:
        if hasattr(os, "pread"):
            return os.pread(self._fd, length, offset)
        with self._io_lock:
            self._file.seek(offset)
            return self._file.read(length)

    def _mmap_window_read(self, offset: int, length: int) -> bytes:
        gran = mmap.ALLOCATIONGRANULARITY
        pieces = []
        cursor = offset
        remaining = length
        while remaining > 0:
            aligned = cursor & ~(gran - 1)
            lead = cursor - aligned
            map_len = min(self.window_bytes, self.file_size - aligned)
            self._set_window(map_len)
            with mmap.mmap(self._fd, map_len, access=mmap.ACCESS_READ, offset=aligned) as view:
                take = min(remaining, map_len - lead)
                pieces.append(view[lead:lead + take])
            cursor += take
            remaining -= take
        return b"".join(pieces)

    def _read_range(self, offset: int, length: int) -> bytes:
        try:
            if self.io_mode == "mmap":
                return self._mmap_window_read(offset, length)
            return self._pread_exact(offset, length)
        finally:
            self._set_window(0)

    def read_range(self, offset: int, length: int) -> bytes:
        """Read a raw byte span through the bounded sliding window for ExtentCoalescer."""
        if self._closed:
            raise ValueError("SegmentedPackReader is closed")
        if offset < 0 or length < 0 or offset + length > self.file_size:
            raise ValueError("extent range exceeds warmup.blk size")
        if length == 0:
            return b""
        raw = self._read_range(offset, length)
        with self._io_lock:
            self.span_read_count += 1
            self.raw_bytes_read += len(raw)
        return raw

    def read(self, key: str) -> bytes:
        if self._closed:
            raise ValueError("SegmentedPackReader is closed")
        _, record = self.index.locate(key)
        if record.codec not in {STORED, LZ4} or record.flags != WITH_CRC:
            raise ValueError("resource does not have a trusted payload")
        if record.offset + record.stored > self.file_size or record.decoded > LIMIT:
            raise ValueError("invalid file range or excessive decompression")
        raw = self._read_range(record.offset, record.stored)
        data = decompress(raw, record.decoded) if record.codec == LZ4 else raw
        if len(data) != record.decoded or crc32c(data) != record.checksum:
            raise ValueError("resource integrity")
        with self._io_lock:
            self.read_count += 1
            self.bytes_read += len(data)
        return data

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with self._window_lock:
            self._active_windows.clear()
            self.active_window_bytes = 0
            if self.memory_lock is not None:
                self.memory_lock.set_active_window(0)
        self._file.close()
        self.index.data.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args) -> None:
        self.close()


class MipBakeBudgetGuard:
    """32-bit Mip bake RSS estimator, concurrency serializer, and cold-cache gate."""

    def __init__(
        self,
        *,
        memory_lock=None,
        win32_constrained=True,
        max_concurrent_bakes=1,
        max_bake_bytes=None,
    ):
        _validate_positive_int(max_concurrent_bakes, "max_concurrent_bakes")
        if max_bake_bytes is not None:
            _validate_positive_int(max_bake_bytes, "max_bake_bytes")
        self.memory_lock = memory_lock
        self.win32_constrained = bool(win32_constrained)
        self.max_concurrent_bakes = 1 if self.win32_constrained else max_concurrent_bakes
        self.max_bake_bytes = max_bake_bytes
        self._semaphore = threading.Semaphore(self.max_concurrent_bakes)
        self._state_lock = threading.Lock()
        self.active_bakes = 0
        self.peak_concurrent_bakes = 0
        self.total_bakes = 0
        self.cold_bytes_freed = 0
        self.last_estimated_bytes = 0

    @staticmethod
    def estimate_peak_bytes(width: int, height: int) -> int:
        _validate_positive_int(width, "width")
        _validate_positive_int(height, "height")
        if width > MAX_MIP_EDGE or height > MAX_MIP_EDGE:
            raise ValueError("mip dimensions exceed 16384 limit")
        pixels = width * height
        if pixels > MAX_MIP_PIXELS:
            raise ValueError("mip pixel count exceeds 16M budget")
        return pixels * MIP_BYTES_PER_PIXEL

    @contextmanager
    def acquire_slot(self, width: int, height: int):
        est_bytes = self.estimate_peak_bytes(width, height)
        if self.max_bake_bytes is not None and est_bytes > self.max_bake_bytes:
            raise MemoryError(f"estimated mip bake {est_bytes} exceeds cap {self.max_bake_bytes}")
        self._semaphore.acquire()
        try:
            freed = self.memory_lock.shrink_cold() if self.memory_lock is not None else 0
            with self._state_lock:
                self.active_bakes += 1
                if self.active_bakes > self.peak_concurrent_bakes:
                    self.peak_concurrent_bakes = self.active_bakes
                self.total_bakes += 1
                self.cold_bytes_freed += freed
                self.last_estimated_bytes = est_bytes
            yield BakePermit(width, height, est_bytes, freed)
        finally:
            with self._state_lock:
                self.active_bakes -= 1
            self._semaphore.release()

    def run_bake(self, executable, width, height, fmt, rgba_bytes, *, inspect=False, timeout=120):
        cmd = [str(executable), str(width), str(height), str(fmt)]
        if inspect:
            cmd.append("--inspect")
        with self.acquire_slot(width, height):
            return subprocess.run(cmd, input=rgba_bytes, capture_output=True, timeout=timeout)


class PreemptiveTierQueue:
    """三层代际抢占优先队列：O(1) 惰性作废旧代际冷/温任务，并对 WARM 提供防饥饿老化。"""

    def __init__(self, aging_step: float = 0.05) -> None:
        _require(aging_step >= 0.0, "aging_step must be non-negative")
        self._aging_step = float(aging_step)
        self._heap: list[tuple[int, float, int, int, str]] = []
        self._pending: dict[str, tuple[int, PrefetchRequest]] = {}
        self._seq = 0
        self.current_round = 0
        self.generation = 0
        self.cancelled_stale_count = 0
        self.cancelled_budget_count = 0
        self.preemptions = 0

    def __len__(self) -> int:
        return len(self._pending)

    def advance_generation(self) -> int:
        self.generation += 1
        return self.generation

    def push(self, request: PrefetchRequest) -> tuple[bool, PrefetchRequest | None]:
        tier = _normalize_tier(request.tier)
        existing = self._pending.get(request.key)
        if existing is not None and tier > existing[1].tier and request.generation <= existing[1].generation:
            return False, None
        self._seq += 1
        stored = replace(request, tier=tier, enqueued_round=self.current_round)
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

    def pop_tier_batch(self, max_items: int | None = None) -> tuple[list[PrefetchRequest], list[PrefetchRequest]]:
        """Pop the highest-priority tier batch for physical-offset coalescing."""
        first, discarded = self.pop()
        if first is None:
            return [], discarded
        batch = [first]
        target_tier = first.tier
        while self._heap and (max_items is None or len(batch) < max_items):
            top_tier, _, _, seq, key = self._heap[0]
            entry = self._pending.get(key)
            if entry is None or entry[0] != seq:
                heapq.heappop(self._heap)
                continue
            if top_tier != int(target_tier):
                break
            req, more_discarded = self.pop()
            discarded.extend(more_discarded)
            if req is not None:
                batch.append(req)
        return batch, discarded

    def cancel_stale(self) -> list[PrefetchRequest]:
        stale = [k for k, (_, r) in self._pending.items() if r.tier > AssetTier.HOT and r.generation < self.generation]
        self.cancelled_stale_count += len(stale)
        return [self._pending.pop(k)[1] for k in stale]

    def cancel_evictable(self, needed_bytes: int, max_tier_exclusive: AssetTier) -> list[PrefetchRequest]:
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
            req = self._pending.pop(key)[1]
            self.cancelled_budget_count += 1
            reclaimed += req.size_bytes
            cancelled.append(req)
        return cancelled

    def clear_all(self) -> list[PrefetchRequest]:
        cancelled = [req for _, req in self._pending.values()]
        self._pending.clear()
        self._heap.clear()
        return cancelled


class TieredResidentCache:
    """驻留载荷表：全部字节计数、在途预留与 LRU 驱逐直接委托给唯一账本 MemoryResidencyHardLock。"""

    def __init__(self, hard_memory_cap_bytes: int, *, memory_lock: MemoryResidencyHardLock | None = None) -> None:
        if memory_lock is not None:
            _require(
                hard_memory_cap_bytes is None or hard_memory_cap_bytes == memory_lock.hard_cap_bytes,
                "hard_memory_cap_bytes must match shared memory_lock.hard_cap_bytes",
            )
            self.memory_lock = memory_lock
        else:
            self.memory_lock = MemoryResidencyHardLock(hard_cap_bytes=hard_memory_cap_bytes)
        self._entries: dict[str, ResidentEntry] = {}
        self._inflight: dict[str, int] = {}
        self.memory_lock.register_eviction_callback(self._on_ledger_evict)

    def _on_ledger_evict(self, key: str) -> None:
        self._entries.pop(key, None)

    @property
    def hard_memory_cap_bytes(self) -> int:
        return self.memory_lock.hard_cap_bytes

    @property
    def resident_bytes(self) -> int:
        return self.memory_lock.resident_bytes

    @property
    def inflight_bytes(self) -> int:
        return self.memory_lock.inflight_bytes

    @property
    def active_window_bytes(self) -> int:
        return self.memory_lock.active_window_bytes

    @property
    def available_bytes(self) -> int:
        return self.memory_lock.available_bytes

    @property
    def evicted_count(self) -> int:
        return self.memory_lock.eviction_count

    @property
    def evicted_bytes(self) -> int:
        return self.memory_lock.evicted_bytes

    def contains(self, key: str) -> bool:
        return key in self._entries and self.memory_lock.contains(key)

    def get(self, key: str, *, touch: bool = True) -> ResidentEntry | None:
        if not self.memory_lock.contains(key):
            self._entries.pop(key, None)
            return None
        entry = self._entries.get(key)
        if entry is None:
            return None
        if touch:
            self.memory_lock.touch(key)
        return entry

    def _move_tier(self, key: str, target_tier: AssetTier, pinned: bool) -> bool:
        norm_target = _normalize_tier(target_tier)
        if not self.memory_lock.set_entry_tier(key, norm_target, pinned=pinned):
            return False
        entry = self._entries.get(key)
        if entry is not None:
            self._entries[key] = replace(entry, tier=norm_target, pinned=pinned)
        return True

    def promote_or_touch(self, key: str, tier: AssetTier, pinned: bool) -> bool:
        old = self.memory_lock.tier_of(key)
        if old is None:
            return False
        entry = self._entries.get(key)
        merged_pin = (entry.pinned if entry is not None else self.memory_lock.is_pinned(key)) or pinned
        return self._move_tier(key, min(old, _normalize_tier(tier)), merged_pin)

    def demote_keys(self, keys: Iterable[str], target_tier: AssetTier = AssetTier.COLD, *, unpin: bool = True) -> int:
        moved = 0
        for key in keys:
            if not self.memory_lock.contains(key):
                continue
            entry = self._entries.get(key)
            keep_pin = False if unpin else (entry.pinned if entry is not None else self.memory_lock.is_pinned(key))
            if self._move_tier(key, target_tier, keep_pin):
                moved += 1
        return moved

    def demote_except(self, keep_keys: set[str], target_tier: AssetTier = AssetTier.COLD) -> int:
        targets = [key for key in self.memory_lock.keys() if key not in keep_keys]
        return self.demote_keys(targets, target_tier, unpin=True)

    def evict_for_budget(self, needed_bytes: int, *, allow_tiers: tuple[AssetTier, ...]) -> int:
        return self.memory_lock.evict_bytes(needed_bytes, allow_tiers=allow_tiers)

    def reserve_inflight(self, key: str, size_bytes: int) -> bool:
        _require(size_bytes > 0, "size_bytes must be positive")
        if key in self._inflight or self.contains(key):
            return True
        if not self.memory_lock.reserve_inflight(size_bytes, shrink_tiers=()):
            return False
        self._inflight[key] = size_bytes
        return True

    def release_inflight(self, key: str) -> int:
        size = self._inflight.pop(key, 0)
        if size > 0:
            self.memory_lock.release_inflight(size)
        return size

    def commit_inflight(self, key: str, entry: ResidentEntry) -> None:
        reserved = self._inflight.pop(key, 0)
        if entry.size_bytes != reserved:
            if reserved > 0:
                self.memory_lock.release_inflight(reserved)
            raise ValueError("committed size differs from reserved budget")
        self.memory_lock.commit_inflight_entry(key, entry.size_bytes, entry.tier, pinned=entry.pinned)
        self._entries[key] = entry

    def snapshot_keys(self, keys: Iterable[str], cutoff_ns: int | None) -> dict[str, ResidentEntry]:
        result = {}
        for key in keys:
            entry = self.get(key, touch=True)
            if entry is not None and (cutoff_ns is None or entry.published_ns <= cutoff_ns):
                result[key] = entry
        return result


class StagePrefetchScheduler:
    """统一流式预取调度器：串联冷/热抢占队列、物理偏移合并、介质自适应限流、分段读盘、硬锁驻留与 Mip 闸门。"""

    def __init__(
        self,
        hard_memory_cap_bytes: int,
        *,
        cache=None,
        pack_dir=None,
        pack_reader: SegmentedPackReader | None = None,
        reader: Callable[[str], bytes] | None = None,
        locator: Callable[[str], tuple[int, int]] | None = None,
        expected_digests: Mapping[str, str] | None = None,
        max_workers: int | None = None,
        aging_step: float = 0.05,
        pool: ThreadPoolExecutor | None = None,
        auto_dispatch: bool = True,
        memory_lock: MemoryResidencyHardLock | None = None,
        storage_controller: AdaptiveConcurrencyController | None = None,
        mip_guard: MipBakeBudgetGuard | None = None,
        window_bytes: int = DEFAULT_WINDOW_BYTES,
        io_mode: str = "pread",
        max_extent_bytes: int | None = None,
        coalesce_extents: bool | None = None,
    ) -> None:
        _require(
            cache is not None or pack_dir is not None or pack_reader is not None or reader is not None,
            "cache, pack_dir, pack_reader, or reader callback required",
        )
        self.memory_lock = self._resolve_memory_lock(hard_memory_cap_bytes, memory_lock, pack_reader)
        self.resident = TieredResidentCache(self.memory_lock.hard_cap_bytes, memory_lock=self.memory_lock)
        self.queue = PreemptiveTierQueue(aging_step)
        self.storage_controller = storage_controller
        self.mip_guard = mip_guard if mip_guard is not None else MipBakeBudgetGuard(
            memory_lock=self.memory_lock, win32_constrained=True,
        )
        self._pack_reader, self._owned_pack_reader = self._init_pack_reader(
            pack_dir, pack_reader, window_bytes, io_mode,
        )
        self._reader, self._locator, self._backing, self.coalescer, self.media_adapter = self._init_io_pipeline(
            cache, reader, locator, max_extent_bytes,
        )
        self._coalesce_extents = (
            bool(coalesce_extents)
            if coalesce_extents is not None
            else (self._pack_reader is not None or self.storage_controller is not None)
        )
        resolved_workers = self._resolve_max_workers(max_workers)
        self._expected_digests = dict(expected_digests or ())
        self._lock = threading.Lock()
        self._idle_cond = threading.Condition(self._lock)
        self._executing: dict[str, PrefetchRequest] = {}
        self._admission_failures: Counter = Counter()
        self._errors: list[BaseException] = []
        self._read_offsets: list[int] = []
        self._read_events: list[tuple[AssetTier, int]] = []
        self._span_count = 0
        self._max_workers = resolved_workers
        self._auto_dispatch = auto_dispatch
        self._owned_pool = pool is None
        self._pool = pool or ThreadPoolExecutor(max_workers=resolved_workers, thread_name_prefix="l158")
        self._workers = []
        self._closed = False

    @staticmethod
    def _resolve_memory_lock(hard_cap_bytes: int, memory_lock, pack_reader) -> MemoryResidencyHardLock:
        if memory_lock is not None:
            return memory_lock
        if pack_reader is not None and pack_reader.memory_lock is not None:
            return pack_reader.memory_lock
        return MemoryResidencyHardLock(hard_cap_bytes=hard_cap_bytes)

    def _init_pack_reader(self, pack_dir, pack_reader, window_bytes: int, io_mode: str):
        if pack_dir is not None:
            reader_obj = SegmentedPackReader(
                pack_dir, window_bytes=window_bytes, io_mode=io_mode, memory_lock=self.memory_lock,
            )
            return reader_obj, True
        if pack_reader is not None:
            if pack_reader.memory_lock is None:
                pack_reader.memory_lock = self.memory_lock
            return pack_reader, False
        return None, False

    def _init_io_pipeline(self, cache, reader, locator, max_extent_bytes):
        index = None
        backing = None
        resolved_reader = reader
        resolved_locator = locator
        if self._pack_reader is not None:
            index = self._pack_reader.index
            backing = self._pack_reader.read_range
            if resolved_reader is None:
                resolved_reader = self._pack_reader.read
            if resolved_locator is None:
                resolved_locator = lambda key: _locate_from_index(index, key)
        elif cache is not None:
            index = cache.index
            backing = cache.data
            if resolved_reader is None:
                resolved_reader = cache.read
            if resolved_locator is None:
                resolved_locator = lambda key: _locate_from_cache(cache, key)
        coalescer = None
        media_adapter = None
        if index is not None:
            gap = self.storage_controller.max_gap_bytes if self.storage_controller is not None else HDD_GAP_BYTES
            span_limit = (
                max_extent_bytes
                if max_extent_bytes is not None
                else (self.storage_controller.max_extent_bytes if self.storage_controller is not None else MAX_EXTENT_BYTES_LIMIT)
            )
            coalescer = ExtentCoalescer(index, max_gap_bytes=gap, max_extent_bytes=span_limit)
            if backing is not None:
                media_adapter = StorageMediaAdapter(index, backing, self.storage_controller)
                media_adapter.coalescer = coalescer
        return resolved_reader, resolved_locator, backing, coalescer, media_adapter

    def _resolve_max_workers(self, max_workers: int | None) -> int:
        if max_workers is None:
            return MAX_INFLIGHT_LIMIT if self.storage_controller is not None else 2
        _require(type(max_workers) is int and 1 <= max_workers <= 16, "invalid max_workers")
        return max_workers

    def _effective_max_workers(self) -> int:
        if self.storage_controller is None:
            return self._max_workers
        return max(1, min(self._max_workers, self.storage_controller.max_inflight, MAX_INFLIGHT_LIMIT))

    def _window_headroom_bytes(self) -> int:
        if self._pack_reader is None:
            return 0
        raw_headroom = self._pack_reader.window_bytes * self._effective_max_workers()
        return min(raw_headroom, self.memory_lock.hard_cap_bytes // 2)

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
        if self._owned_pack_reader and self._pack_reader is not None:
            self._pack_reader.close()
        if self._errors:
            raise self._errors.pop(0)

    def advance_generation(self) -> int:
        with self._lock:
            return self.queue.advance_generation()

    def seek_stats(self, *, tier: AssetTier | None = None) -> SeekStats:
        with self._lock:
            if tier is None:
                return measure_seek_stats(self._read_offsets)
            norm_tier = _normalize_tier(tier)
            return measure_seek_stats(offset for event_tier, offset in self._read_events if event_tier == norm_tier)

    def acquire_mip_bake_slot(self, width: int, height: int):
        return self.mip_guard.acquire_slot(width, height)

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
        headroom = self._window_headroom_bytes() if self.memory_lock.active_window_bytes == 0 else 0
        target_available = needed + headroom if needed + headroom <= self.memory_lock.hard_cap_bytes else needed
        if self.resident.available_bytes < target_available:
            for req in self.queue.cancel_stale():
                self.resident.release_inflight(req.key)
        if self.resident.available_bytes < target_available and tier < AssetTier.COLD:
            allow = (AssetTier.COLD, AssetTier.WARM) if tier == AssetTier.HOT else (AssetTier.COLD,)
            self.resident.evict_for_budget(target_available - self.resident.available_bytes, allow_tiers=allow)
            for req in self.queue.cancel_evictable(target_available - self.resident.available_bytes, tier):
                self.resident.release_inflight(req.key)
        if self.resident.available_bytes < target_available and tier == AssetTier.HOT:
            self.resident.evict_for_budget(target_available - self.resident.available_bytes, allow_tiers=(AssetTier.HOT,))
        if self.resident.available_bytes < target_available:
            self._admission_failures["hot_budget_exhausted" if tier == AssetTier.HOT else "over_budget"] += 1
            return False
        return self.resident.reserve_inflight(key, needed)

    def submit(
        self,
        key: str,
        tier: AssetTier,
        *,
        priority_score: float = 1.0,
        size_bytes: int | None = None,
        physical_offset: int | None = None,
        sector: str = "",
        pinned: bool | None = None,
        dispatch: bool | None = None,
    ) -> bool:
        norm_tier = _normalize_tier(tier)
        use_pin = (norm_tier == AssetTier.HOT) if pinned is None else pinned
        should_dispatch = self._auto_dispatch if dispatch is None else dispatch
        with self._lock:
            _require(not self._closed, "scheduler is closed")
            if self.resident.promote_or_touch(key, norm_tier, use_pin):
                return True
            if (prev := self._executing.get(key)) is not None:
                self._executing[key] = replace(
                    prev,
                    tier=min(prev.tier, norm_tier),
                    priority_score=max(prev.priority_score, priority_score),
                    generation=self.queue.generation,
                    sector=sector or prev.sector,
                    pinned=prev.pinned or use_pin,
                )
                return True
            if norm_tier == AssetTier.COLD and self.storage_controller is not None and not self.storage_controller.allow_cold_prefetch:
                self._admission_failures["cold_gated_hdd"] += 1
                return False
            meta = self._resolve_metadata(key, size_bytes, physical_offset)
            if meta is None or not self._reclaim_and_reserve_locked(key, norm_tier, meta[1]):
                return False
            self.queue.push(PrefetchRequest(key, norm_tier, priority_score, meta[1], meta[0], self.queue.generation, sector, use_pin))
            if should_dispatch:
                self._spawn_worker_locked()
            return True

    def observe_tier(
        self,
        sector_tiers: Mapping[AssetTier, Iterable[tuple[str, float, str]]],
        *,
        advance_generation: bool = True,
        demote_other_hot: bool = True,
        pin_hot: bool = True,
    ) -> dict[str, bool]:
        normalized = {_normalize_tier(tier): list(items) for tier, items in sector_tiers.items()}
        hot_keys = {item[0] for item in normalized.get(AssetTier.HOT, ())}
        with self._lock:
            _require(not self._closed, "scheduler is closed")
            if advance_generation:
                self.queue.advance_generation()
            if demote_other_hot:
                self.resident.demote_except(hot_keys, target_tier=AssetTier.COLD)
        admitted = {}
        for tier in (AssetTier.HOT, AssetTier.WARM, AssetTier.COLD):
            for key, score, sector in normalized.get(tier, ()):
                admitted[key] = self.submit(
                    key, tier, priority_score=score, sector=sector, pinned=(pin_hot and tier == AssetTier.HOT), dispatch=False,
                )
        if self._auto_dispatch:
            with self._lock:
                self._spawn_worker_locked()
        return admitted

    def _spawn_worker_locked(self) -> None:
        self._workers = [w for w in self._workers if not w.done()]
        if self._closed:
            return
        limit = self._effective_max_workers()
        needed = max(0, min(limit - len(self._workers), len(self.queue)))
        for _ in range(needed):
            self._workers.append(self._pool.submit(self._worker_loop))

    def _pop_next_locked(self) -> PrefetchRequest | None:
        req, discarded = self.queue.pop()
        for stale in discarded:
            self.resident.release_inflight(stale.key)
        if req is not None:
            self._executing[req.key] = req
        return req

    def _pop_batch_locked(self) -> list[PrefetchRequest]:
        batch, discarded = self.queue.pop_tier_batch()
        for stale in discarded:
            self.resident.release_inflight(stale.key)
        for req in batch:
            self._executing[req.key] = req
        return batch

    def _execute_request(self, req: PrefetchRequest, *, raise_on_error: bool) -> None:
        try:
            start_ns = time.perf_counter_ns()
            data = bytes(self._reader(req.key))
            elapsed_ms = (time.perf_counter_ns() - start_ns) / 1_000_000.0
            _require(len(data) == req.size_bytes, f"resource length changed: {req.key}")
            digest, expected = sha256(data).digest(), self._expected_digests.get(req.key)
            _require(expected is None or digest.hex() == expected, f"digest mismatch: {req.key}")
            if self.storage_controller is not None:
                self.storage_controller.record_sample(elapsed_ms, len(data), is_random=True)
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
            self._read_offsets.append(req.physical_offset)
            self._read_events.append((req.tier, req.physical_offset))
            final_req = self._executing.pop(req.key, req)
            if self._closed:
                self.resident.release_inflight(req.key)
            else:
                self.resident.commit_inflight(
                    req.key, ResidentEntry(data, digest, len(data), final_req.tier, final_req.pinned, time.perf_counter_ns()),
                )
            self._idle_cond.notify_all()

    def _execute_coalesced_batch(self, batch: list[PrefetchRequest], *, raise_on_error: bool) -> list[str]:
        req_map = {req.key: req for req in batch}
        gap = self.storage_controller.max_gap_bytes if self.storage_controller is not None else self.coalescer.max_gap_bytes
        span_limit = min(
            self.coalescer.max_extent_bytes,
            self.storage_controller.max_extent_bytes if self.storage_controller is not None else MAX_EXTENT_BYTES_LIMIT,
        )
        spans = self.coalescer.coalesce(
            [req.key for req in batch], priority=batch[0].tier, max_gap_bytes=gap, max_extent_bytes=span_limit,
        )
        completed: list[str] = []
        for span in spans:
            completed.extend(self._execute_span(span, req_map, raise_on_error=raise_on_error))
        return completed

    def _execute_span(self, span: ExtentSpan, req_map: dict[str, PrefetchRequest], *, raise_on_error: bool) -> list[str]:
        span_keys = [entry.key for entry in span.entries]
        try:
            start_ns = time.perf_counter_ns()
            decoded = self.coalescer.read_span(span, self._backing)
            elapsed_ms = (time.perf_counter_ns() - start_ns) / 1_000_000.0
            if self.storage_controller is not None:
                self.storage_controller.record_sample(elapsed_ms, span.total_bytes, is_random=True)
            verified = self._verify_span_entries(span.entries, decoded, req_map)
        except BaseException as error:
            self._abort_span_keys(span_keys, error, raise_on_error=raise_on_error)
            if raise_on_error:
                raise
            return []
        with self._lock:
            self._span_count += 1
            for entry in span.entries:
                self._read_offsets.append(entry.offset)
                self._read_events.append((span.priority, entry.offset))
                req = req_map[entry.key]
                data, digest = verified[entry.key]
                final_req = self._executing.pop(entry.key, req)
                if self._closed:
                    self.resident.release_inflight(entry.key)
                else:
                    self.resident.commit_inflight(
                        entry.key,
                        ResidentEntry(data, digest, len(data), final_req.tier, final_req.pinned, time.perf_counter_ns()),
                    )
            self._idle_cond.notify_all()
        return span_keys

    def _verify_span_entries(self, entries, decoded: dict[str, bytes], req_map: dict[str, PrefetchRequest]):
        verified = {}
        for entry in entries:
            req = req_map[entry.key]
            data = decoded[entry.key]
            _require(len(data) == req.size_bytes, f"resource length changed: {req.key}")
            digest = sha256(data).digest()
            expected = self._expected_digests.get(req.key)
            _require(expected is None or digest.hex() == expected, f"digest mismatch: {req.key}")
            verified[entry.key] = (data, digest)
        return verified

    def _abort_span_keys(self, keys: list[str], error: BaseException, *, raise_on_error: bool) -> None:
        with self._lock:
            for key in keys:
                self._executing.pop(key, None)
                self.resident.release_inflight(key)
            if not raise_on_error:
                self._errors.append(error)
            self._idle_cond.notify_all()

    def _worker_loop(self) -> None:
        use_coalesce = self._coalesce_extents and self.coalescer is not None and self._backing is not None
        while True:
            if use_coalesce:
                with self._lock:
                    batch = [] if self._closed else self._pop_batch_locked()
                    if not batch:
                        self._idle_cond.notify_all()
                        return
                self._execute_coalesced_batch(batch, raise_on_error=False)
            else:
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
        if self._coalesce_extents and self.coalescer is not None and self._backing is not None:
            completed: list[str] = []
            while True:
                with self._lock:
                    batch = self._pop_batch_locked()
                if not batch:
                    return completed
                completed.extend(self._execute_coalesced_batch(batch, raise_on_error=True))
        return list(iter(self.step_once, None))

    def wait_idle(self, timeout: float | None = None) -> bool:
        with self._lock:
            ok = self._idle_cond.wait_for(lambda: not self.queue and not self._executing, timeout=timeout)
            if self._errors:
                raise self._errors.pop(0)
            return ok

    def consume_sector(
        self,
        sector: str,
        required_keys: Iterable[str],
        *,
        terrain_key: str | None = None,
        cutoff_ns: int | None = None,
    ) -> tuple[dict[str, bytes], ScheduleReceipt]:
        keys, now = tuple(required_keys), time.perf_counter_ns()
        cutoff = now if cutoff_ns is None else min(now, cutoff_ns)
        with self._lock:
            entries = self.resident.snapshot_keys(keys, cutoff)
            ready_map = {k: e.data for k, e in entries.items()}
            req_n, rdy_n = len(keys), len(ready_map)
            t_ok = terrain_key is None or terrain_key in ready_map
            receipt = ScheduleReceipt(
                sector,
                self.queue.generation,
                req_n,
                rdy_n,
                (rdy_n / req_n) if req_n else 1.0,
                t_ok,
                t_ok and rdy_n == req_n,
                sum(len(v) for v in ready_map.values()),
                self.resident.resident_bytes,
                self.resident.inflight_bytes,
                self.resident.hard_memory_cap_bytes,
                self.resident.evicted_count,
                self.resident.evicted_bytes,
                self.queue.cancelled_stale_count,
                self.queue.cancelled_budget_count,
                self._admission_failures["hot_budget_exhausted"],
                self.queue.preemptions,
                dict(self._admission_failures),
                {k: e.digest for k, e in entries.items()},
            )
        return ready_map, receipt


class UnifiedStagePrefetchPipeline(StagePrefetchScheduler):
    """高阶统一入口：一键串联门区观测、冷/热抢占、物理偏移合并、介质自适应限流、分段读盘、硬锁驻留与 Mip 闸门。"""

    def __init__(
        self,
        pack_dir=None,
        *,
        hard_memory_cap_bytes: int = DEFAULT_HARD_CAP_BYTES,
        window_bytes: int = DEFAULT_WINDOW_BYTES,
        io_mode: str = "pread",
        storage_tier: StorageTier = StorageTier.AUTO,
        storage_controller: AdaptiveConcurrencyController | None = None,
        pack_reader: SegmentedPackReader | None = None,
        cache=None,
        expected_digests: Mapping[str, str] | None = None,
        max_workers: int | None = None,
        max_extent_bytes: int | None = None,
        aging_step: float = 0.05,
        auto_dispatch: bool = True,
        win32_constrained: bool = True,
        memory_lock: MemoryResidencyHardLock | None = None,
        mip_guard: MipBakeBudgetGuard | None = None,
    ) -> None:
        controller = storage_controller or AdaptiveConcurrencyController(storage_tier)
        lock = memory_lock or (
            pack_reader.memory_lock
            if pack_reader is not None and pack_reader.memory_lock is not None
            else MemoryResidencyHardLock(hard_cap_bytes=hard_memory_cap_bytes)
        )
        guard = mip_guard or MipBakeBudgetGuard(memory_lock=lock, win32_constrained=win32_constrained)
        super().__init__(
            lock.hard_cap_bytes,
            cache=cache,
            pack_dir=pack_dir,
            pack_reader=pack_reader,
            expected_digests=expected_digests,
            max_workers=max_workers,
            aging_step=aging_step,
            auto_dispatch=auto_dispatch,
            memory_lock=lock,
            storage_controller=controller,
            mip_guard=guard,
            window_bytes=window_bytes,
            io_mode=io_mode,
            max_extent_bytes=max_extent_bytes,
            coalesce_extents=True,
        )


__all__ = [
    "AdaptiveConcurrencyController",
    "AssetTier",
    "BakePermit",
    "DEFAULT_HARD_CAP_BYTES",
    "DEFAULT_WINDOW_BYTES",
    "ExtentCoalescer",
    "ExtentEntry",
    "ExtentRead",
    "ExtentSpan",
    "MAX_EXTENT_BYTES_LIMIT",
    "MAX_INFLIGHT_LIMIT",
    "MIP_BYTES_PER_PIXEL",
    "MemoryResidencyHardLock",
    "MipBakeBudgetGuard",
    "PreemptiveTierQueue",
    "PrefetchPriority",
    "PrefetchRequest",
    "ResidentEntry",
    "ScheduleReceipt",
    "SeekStats",
    "SegmentedPackReader",
    "StagePrefetchScheduler",
    "StorageMediaAdapter",
    "StorageMediaProfile",
    "StorageTier",
    "TIER_COLD",
    "TIER_HOT",
    "TIER_WARM",
    "TieredResidentCache",
    "UnifiedStagePrefetchPipeline",
    "VALID_TIERS",
    "measure_seek_stats",
]
