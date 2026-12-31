# 【模块职责】统一统计资源驻留、在途读取和烘焙窗口的内存预算。
# 【上游入口与下游输出】分段读取与 mip 烘焙先申请额度，成功或失败结束后释放。
# 【线程模型与不变量】同一把锁保护三类占用；可用字节由硬上限减三类已占用量计算。
# 【安全修改指南（供人类与轻量 AI 阅读）】不要为低内存路径绕过配额；修改时同时验证拒绝、归还与冷层逐出。
"""Memory budgets shared by segmented pack reads and native mip baking."""
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
import subprocess
import threading

TIER_COLD = "COLD"
TIER_WARM = "WARM"
TIER_HOT = "HOT"
VALID_TIERS = (TIER_COLD, TIER_WARM, TIER_HOT)

DEFAULT_HARD_CAP_BYTES = 192 << 20
MIP_BYTES_PER_PIXEL = 28
MAX_MIP_EDGE = 16384
MAX_MIP_PIXELS = 16 * 1024 * 1024


def _validate_positive_int(value, name):
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _validate_non_negative_int(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


class MemoryResidencyHardLock:
    """Global 32-bit memory residency hard lock with deterministic LRU eviction."""

    def __init__(self, hard_cap_bytes=DEFAULT_HARD_CAP_BYTES):
        self.hard_cap_bytes = _validate_positive_int(hard_cap_bytes, "hard_cap_bytes")
        self._lock = threading.RLock()
        self._tiers = {tier: OrderedDict() for tier in VALID_TIERS}
        self._entry_tier = {}
        self._anon_seq = 0
        self.resident_bytes = 0
        self.inflight_bytes = 0
        self.active_window_bytes = 0
        self._windows = {}
        self.peak_bytes = 0
        self.eviction_count = 0
        self.evicted_bytes = 0
        self.rejected_count = 0

    @property
    def total_bytes(self):
        with self._lock:
            return self.resident_bytes + self.inflight_bytes + self.active_window_bytes

    @property
    def available_bytes(self):
        with self._lock:
            return self.hard_cap_bytes - self.total_bytes

    def _record_peak(self):
        current = self.resident_bytes + self.inflight_bytes + self.active_window_bytes
        if current > self.peak_bytes:
            self.peak_bytes = current

    def _evict_from_tier(self, tier, needed_free, exclude_key=None):
        bucket = self._tiers[tier]
        freed = 0
        for candidate in list(bucket.keys()):
            if self.hard_cap_bytes - self._current_total() >= needed_free:
                break
            if candidate == exclude_key:
                continue
            size = bucket.pop(candidate)
            del self._entry_tier[candidate]
            self.resident_bytes -= size
            self.eviction_count += 1
            self.evicted_bytes += size
            freed += size
        return freed

    def _current_total(self):
        return self.resident_bytes + self.inflight_bytes + self.active_window_bytes

    def _ensure_headroom(self, needed_bytes, tiers, exclude_key=None):
        if needed_bytes <= 0:
            return True
        if self._current_total() + needed_bytes <= self.hard_cap_bytes:
            return True
        for tier in tiers:
            self._evict_from_tier(tier, needed_bytes, exclude_key=exclude_key)
            if self._current_total() + needed_bytes <= self.hard_cap_bytes:
                return True
        return self._current_total() + needed_bytes <= self.hard_cap_bytes

    def _next_key(self, key):
        if key is not None:
            return key
        self._anon_seq += 1
        return f"__anon_{self._anon_seq}"

    def try_acquire(self, size_bytes, tier=TIER_WARM, key=None, *, evict_hot=False):
        _validate_non_negative_int(size_bytes, "size_bytes")
        if tier not in self._tiers:
            raise ValueError(f"invalid tier: {tier}")
        with self._lock:
            entry_key = self._next_key(key)
            old_tier = self._entry_tier.get(entry_key)
            old_size = self._tiers[old_tier][entry_key] if old_tier is not None else 0
            delta = size_bytes - old_size
            evict_order = (TIER_COLD, TIER_WARM, TIER_HOT) if evict_hot else (TIER_COLD, TIER_WARM)
            if not self._ensure_headroom(delta, evict_order, exclude_key=entry_key):
                self.rejected_count += 1
                return False
            if old_tier is not None:
                del self._tiers[old_tier][entry_key]
            self._tiers[tier][entry_key] = size_bytes
            self._entry_tier[entry_key] = tier
            self.resident_bytes += delta
            self._record_peak()
            return True

    def touch(self, key):
        with self._lock:
            tier = self._entry_tier.get(key)
            if tier is None:
                return False
            self._tiers[tier].move_to_end(key)
            return True

    def release(self, key):
        with self._lock:
            tier = self._entry_tier.pop(key, None)
            if tier is None:
                return 0
            size = self._tiers[tier].pop(key)
            self.resident_bytes -= size
            return size

    def demote_tier(self, source_tier, target_tier):
        if source_tier not in self._tiers or target_tier not in self._tiers:
            raise ValueError("invalid tier for demotion")
        if source_tier == target_tier:
            return 0
        with self._lock:
            moved = 0
            source = self._tiers[source_tier]
            target = self._tiers[target_tier]
            while source:
                entry_key, size = source.popitem(last=False)
                target[entry_key] = size
                self._entry_tier[entry_key] = target_tier
                moved += 1
            return moved

    def shrink_cold(self, target_free_bytes=None):
        with self._lock:
            bucket = self._tiers[TIER_COLD]
            freed = 0
            while bucket:
                if target_free_bytes is not None and self.available_bytes >= target_free_bytes:
                    break
                entry_key, size = bucket.popitem(last=False)
                del self._entry_tier[entry_key]
                self.resident_bytes -= size
                self.eviction_count += 1
                self.evicted_bytes += size
                freed += size
            return freed

    def reserve_inflight(self, size_bytes, *, shrink_tiers=(TIER_COLD, TIER_WARM)):
        _validate_non_negative_int(size_bytes, "size_bytes")
        with self._lock:
            if not self._ensure_headroom(size_bytes, shrink_tiers):
                self.rejected_count += 1
                return False
            self.inflight_bytes += size_bytes
            self._record_peak()
            return True

    def release_inflight(self, size_bytes):
        _validate_non_negative_int(size_bytes, "size_bytes")
        with self._lock:
            if size_bytes > self.inflight_bytes:
                raise ValueError("cannot release more inflight bytes than reserved")
            self.inflight_bytes -= size_bytes

    def set_active_window(self, size_bytes, *, owner=None):
        _validate_non_negative_int(size_bytes, "size_bytes")
        with self._lock:
            delta = size_bytes - self._windows.get(owner, 0)
            if delta > 0 and not self._ensure_headroom(delta, (TIER_COLD, TIER_WARM)):
                self.rejected_count += 1
                return False
            if size_bytes:
                self._windows[owner] = size_bytes
            else:
                self._windows.pop(owner, None)
            self.active_window_bytes += delta
            self._record_peak()
            return True

    def stats(self):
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


@dataclass(frozen=True)
class BakePermit:
    width: int
    height: int
    estimated_bytes: int
    cold_freed_bytes: int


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
    def estimate_peak_bytes(width, height):
        _validate_positive_int(width, "width")
        _validate_positive_int(height, "height")
        if width > MAX_MIP_EDGE or height > MAX_MIP_EDGE:
            raise ValueError("mip dimensions exceed 16384 limit")
        pixels = width * height
        if pixels > MAX_MIP_PIXELS:
            raise ValueError("mip pixel count exceeds 16M budget")
        return pixels * MIP_BYTES_PER_PIXEL

    @contextmanager
    def acquire_slot(self, width, height):
        est_bytes = self.estimate_peak_bytes(width, height)
        if self.max_bake_bytes is not None and est_bytes > self.max_bake_bytes:
            raise MemoryError(f"estimated mip bake {est_bytes} exceeds cap {self.max_bake_bytes}")
        with self._semaphore:
            freed = self.memory_lock.shrink_cold() if self.memory_lock is not None else 0
            with self._state_lock:
                self.active_bakes += 1
                self.peak_concurrent_bakes = max(self.peak_concurrent_bakes, self.active_bakes)
                self.total_bakes += 1
                self.cold_bytes_freed += freed
                self.last_estimated_bytes = est_bytes
            try:
                yield BakePermit(width, height, est_bytes, freed)
            finally:
                with self._state_lock:
                    self.active_bakes -= 1

    def run_bake(self, executable, width, height, fmt, rgba_bytes, *, inspect=False, timeout=120):
        cmd = [str(executable), str(width), str(height), str(fmt)]
        if inspect:
            cmd.append("--inspect")
        with self.acquire_slot(width, height):
            return subprocess.run(cmd, input=rgba_bytes, capture_output=True, timeout=timeout)
