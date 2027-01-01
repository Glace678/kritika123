# 【模块职责】按物理偏移升序重排并合并相邻 CHD 扇区，提供带迟滞状态机的 HDD/SATA/NVMe 自适应并发控制。
# 【上游入口与下游输出】只读调用 Index.locate、chd_blocks.decompress 与 chd_hash.crc32c；输出已校验字节与调优档位。
# 【线程模型与不变量】控制器以互斥锁保护滑动窗口与状态迁移；HDD 稳态强制单线程顺序读，NVMe 上限硬锁 4，单次合并 ≤ 2 MiB。
# 【安全修改指南（供人类与轻量 AI 阅读）】严禁修改 chd_blocks/chd_benchmark 或跳过 CRC32C 校验；改动后运行 test_l158_hdd_nvme_adaptive.py。
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import Enum, IntEnum
import math
from threading import Lock
import time

from .chd_blocks import LIMIT, decompress
from .chd_hash import canonical, crc32c
from .chd_perfect_hash import LZ4, STORED, WITH_CRC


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
SMALL_RANDOM_READ_BYTES = 64 << 10
SATA_MIN_THROUGHPUT_MIB_S = 150.0
DEFAULT_COOLDOWN_S = 1.0


class StorageTier(Enum):
    AUTO = "auto"
    HDD = "hdd"
    SATA_SSD = "sata_ssd"
    NVME = "nvme"


class PrefetchPriority(IntEnum):
    HOT = 0
    WARM = 1
    COLD = 2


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
    priority: PrefetchPriority = PrefetchPriority.WARM

    @property
    def end(self):
        return self.offset + self.stored


@dataclass(frozen=True)
class ExtentSpan:
    start_offset: int
    end_offset: int
    entries: tuple
    priority: PrefetchPriority = PrefetchPriority.WARM

    @property
    def total_bytes(self):
        return self.end_offset - self.start_offset

    @property
    def payload_bytes(self):
        return sum(entry.stored for entry in self.entries)

    @property
    def gap_bytes(self):
        return self.total_bytes - self.payload_bytes


ExtentRead = ExtentSpan


@dataclass(frozen=True)
class SeekStats:
    total_jump_bytes: int
    optimal_jump_bytes: int
    backward_seeks: int
    amplification_ratio: float


def _normalize_priority(priority):
    if isinstance(priority, PrefetchPriority):
        return priority
    if isinstance(priority, str):
        upper = priority.strip().upper()
        if upper in PrefetchPriority.__members__:
            return PrefetchPriority[upper]
    raise ValueError(f"unsupported prefetch priority: {priority!r}")


def _validate_extent_limits(max_gap_bytes, max_extent_bytes):
    if max_gap_bytes < 0:
        raise ValueError("max_gap_bytes must be non-negative")
    if not 0 < max_extent_bytes <= MAX_EXTENT_BYTES_LIMIT:
        raise ValueError("max_extent_bytes must be within 1 byte to 2 MiB")


def _percentile(values, ratio):
    ordered = sorted(values)
    rank = max(1, math.ceil(len(ordered) * ratio))
    return ordered[rank - 1]


def measure_seek_stats(offsets):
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

    def locate_entries(self, keys, priority=PrefetchPriority.WARM):
        bucket = _normalize_priority(priority)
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

    def coalesce(self, keys, *, priority=PrefetchPriority.WARM, max_gap_bytes=None, max_extent_bytes=None):
        gap_limit = self.max_gap_bytes if max_gap_bytes is None else max_gap_bytes
        span_limit = self.max_extent_bytes if max_extent_bytes is None else max_extent_bytes
        _validate_extent_limits(gap_limit, span_limit)
        entries = self.locate_entries(keys, priority=priority)
        if not entries:
            return []
        return self._merge_sorted_entries(entries, gap_limit, span_limit)

    def _merge_sorted_entries(self, entries, gap_limit, span_limit):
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
        normalized = {}
        for raw_prio, raw_keys in buckets.items():
            prio = _normalize_priority(raw_prio)
            normalized[prio] = list(raw_keys)
        claimed = set()
        spans = []
        for prio in (PrefetchPriority.HOT, PrefetchPriority.WARM, PrefetchPriority.COLD):
            if prio == PrefetchPriority.COLD and not allow_cold:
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
    def __init__(self, tier=StorageTier.AUTO, window_size=16, cooldown_s=DEFAULT_COOLDOWN_S, clock=time.monotonic):
        if not isinstance(tier, StorageTier) or window_size < 3 or cooldown_s < 0:
            raise ValueError("invalid tier, window_size, or cooldown_s")
        self._lock = Lock()
        self.configured_tier = tier
        self._current_tier = StorageTier.SATA_SSD if tier == StorageTier.AUTO else tier
        self._random_latencies = deque(maxlen=window_size)
        self._throughputs = deque(maxlen=window_size)
        self._seq_throughputs = deque(maxlen=window_size)
        self._cooldown_s = float(cooldown_s)
        self._clock = clock
        self._last_transition_ts = None
        self._hdd_streak = self._nvme_streak = self._sata_streak = self._transition_count = 0

    @property
    def tier(self):
        with self._lock:
            return self._current_tier

    @property
    def profile(self):
        with self._lock:
            return TIER_PROFILES[self._current_tier]

    @property
    def max_inflight(self):
        return self.profile.max_inflight

    @property
    def max_gap_bytes(self):
        return self.profile.max_gap_bytes

    @property
    def max_extent_bytes(self):
        return self.profile.max_extent_bytes

    @property
    def allow_cold_prefetch(self):
        return self.profile.allow_cold_prefetch

    @property
    def transition_count(self):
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
                if not is_random:
                    self._seq_throughputs.append(computed_tp)
            if self.configured_tier == StorageTier.AUTO:
                self._evaluate_transition(latency_ms, computed_tp, random_iops, is_random)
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

    def _evaluate_transition(self, latency_ms, sample_tp, random_iops, is_random=True):
        if not is_random:
            return
        p90_ms = _percentile(self._random_latencies, 0.90) if self._random_latencies else float(latency_ms)
        avg_tp = sum(self._throughputs) / len(self._throughputs) if self._throughputs else sample_tp
        if self._is_hdd_signal(p90_ms, random_iops):
            self._hdd_streak += 1
            self._nvme_streak = self._sata_streak = 0
            if self._hdd_streak >= HDD_CONFIRM_STREAK:
                self._set_tier(StorageTier.HDD)
            return
        if latency_ms <= NVME_MAX_LATENCY_MS and sample_tp >= NVME_MIN_THROUGHPUT_MIB_S and avg_tp >= NVME_MIN_THROUGHPUT_MIB_S:
            self._nvme_streak += 1
            self._hdd_streak = self._sata_streak = 0
            if self._nvme_streak >= NVME_CONFIRM_STREAK:
                self._set_tier(StorageTier.NVME)
            return
        self._evaluate_sata_recovery(p90_ms)

    def _is_hdd_signal(self, p90_ms, random_iops):
        if p90_ms >= HDD_P90_LATENCY_MS:
            return True
        if self._current_tier == StorageTier.HDD:
            return random_iops is not None and random_iops < HDD_MIN_RANDOM_IOPS
        inflight = TIER_PROFILES[self._current_tier].max_inflight
        return self._estimate_iops(p90_ms, inflight, random_iops) < HDD_MIN_RANDOM_IOPS

    def _evaluate_sata_recovery(self, p90_ms):
        self._hdd_streak = self._nvme_streak = 0
        seq_ok = not self._seq_throughputs or (
            sum(self._seq_throughputs) / len(self._seq_throughputs) >= SATA_MIN_THROUGHPUT_MIB_S
        )
        if self._current_tier == StorageTier.HDD and p90_ms < SATA_RECOVER_LATENCY_MS and seq_ok:
            self._sata_streak += 1
        elif self._current_tier == StorageTier.NVME and p90_ms > NVME_DEGRADE_LATENCY_MS:
            self._sata_streak += 1
        else:
            self._sata_streak = 0
        if self._sata_streak >= SATA_CONFIRM_STREAK:
            self._set_tier(StorageTier.SATA_SSD)

    def _cooldown_elapsed(self):
        if self._last_transition_ts is None or self._cooldown_s <= 0.0:
            return True
        return (self._clock() - self._last_transition_ts) >= self._cooldown_s

    @staticmethod
    def _estimate_iops(p90_ms, inflight, random_iops):
        if random_iops is not None:
            return float(random_iops)
        return float("inf") if p90_ms <= 0.0 else (inflight * 1000.0) / p90_ms

    def _set_tier(self, target):
        if self._current_tier != target:
            if not self._cooldown_elapsed():
                return
            self._current_tier = target
            self._transition_count += 1
            self._last_transition_ts = self._clock()
            self._random_latencies.clear()
        self._hdd_streak = self._nvme_streak = self._sata_streak = 0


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
            is_random = len(span.entries) == 1 and span.total_bytes <= SMALL_RANDOM_READ_BYTES
            self.controller.record_sample(elapsed_ms, span.total_bytes, is_random=is_random)
        return decoded


__all__ = [
    "AdaptiveConcurrencyController", "ExtentCoalescer", "ExtentEntry", "ExtentRead", "ExtentSpan",
    "MAX_EXTENT_BYTES_LIMIT", "MAX_INFLIGHT_LIMIT", "PrefetchPriority", "SeekStats",
    "StorageMediaAdapter", "StorageMediaProfile", "StorageTier", "measure_seek_stats",
]
