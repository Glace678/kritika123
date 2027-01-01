# 【模块职责】提供 32 位分段包读取器、全局驻留内存硬锁与 Mip 烘焙内存预算闸门，防切图 OOM。
# 【上游入口与下游输出】关卡预加载与 Mip 烘焙调用；复用只读 CHD 索引与块校验，导出遥测与受控许可。
# 【线程模型与不变量】硬锁由可重入互斥锁保护，驻留+在途+窗口恒不超过上限；32 位烘焙默认串行。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更配额或窗口逻辑后运行 tests/test_l158_win32_memory_and_mip_guard.py。

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
import mmap
import os
from pathlib import Path
import subprocess
import threading

from .chd_blocks import LIMIT, decompress
from .chd_hash import crc32c
from .chd_pack import MAX_PACK
from .chd_perfect_hash import Index, LZ4, STORED, WITH_CRC


TIER_COLD, TIER_WARM, TIER_HOT = "COLD", "WARM", "HOT"
VALID_TIERS = (TIER_COLD, TIER_WARM, TIER_HOT)
DEFAULT_WINDOW_BYTES = 16 << 20
DEFAULT_HARD_CAP_BYTES = 192 << 20
MIP_BYTES_PER_PIXEL = 28
MAX_MIP_EDGE = 16384
MAX_MIP_PIXELS = 16 * 1024 * 1024


def _validate_int(value, name, min_val=0):
    if type(value) is not int or value < min_val:
        kind = "positive" if min_val > 0 else "non-negative"
        raise ValueError(f"{name} must be a {kind} integer")
    return value


class MemoryResidencyHardLock:
    """Global 32-bit memory residency hard lock with deterministic LRU eviction."""

    def __init__(self, hard_cap_bytes=DEFAULT_HARD_CAP_BYTES):
        self.hard_cap_bytes = _validate_int(hard_cap_bytes, "hard_cap_bytes", 1)
        self._lock = threading.RLock()
        self._tiers = {tier: OrderedDict() for tier in VALID_TIERS}
        self._entry_tier = {}
        self._anon_seq = self.resident_bytes = self.inflight_bytes = 0
        self._active_window_bytes = self._bake_reserved_bytes = 0
        self.peak_bytes = self.eviction_count = self.evicted_bytes = self.rejected_count = 0

    @property
    def active_window_bytes(self):
        with self._lock:
            return self._active_window_bytes

    @property
    def bake_reserved_bytes(self):
        with self._lock:
            return self._bake_reserved_bytes

    @property
    def total_bytes(self):
        with self._lock:
            return self._current_total()

    @property
    def available_bytes(self):
        with self._lock:
            return self.hard_cap_bytes - self._current_total()

    def _record_peak(self):
        self.peak_bytes = max(self.peak_bytes, self._current_total())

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
        return self.resident_bytes + self.inflight_bytes + self._active_window_bytes + self._bake_reserved_bytes

    def _ensure_headroom(self, needed_bytes, tiers, exclude_key=None):
        if needed_bytes <= 0 or self._current_total() + needed_bytes <= self.hard_cap_bytes:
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
        _validate_int(size_bytes, "size_bytes")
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

    def _reserve_counter(self, attr, size_bytes, shrink_tiers):
        _validate_int(size_bytes, "size_bytes")
        with self._lock:
            if not self._ensure_headroom(size_bytes, shrink_tiers):
                self.rejected_count += 1
                return False
            setattr(self, attr, getattr(self, attr) + size_bytes)
            self._record_peak()
            return True

    def _release_counter(self, attr, size_bytes, label):
        _validate_int(size_bytes, "size_bytes")
        with self._lock:
            current = getattr(self, attr)
            if size_bytes > current:
                raise ValueError(f"cannot release more {label} bytes than reserved")
            setattr(self, attr, current - size_bytes)

    def reserve_inflight(self, size_bytes, *, shrink_tiers=(TIER_COLD, TIER_WARM)):
        return self._reserve_counter("inflight_bytes", size_bytes, shrink_tiers)

    def release_inflight(self, size_bytes):
        self._release_counter("inflight_bytes", size_bytes, "inflight")

    def set_active_window(self, size_bytes):
        _validate_int(size_bytes, "size_bytes")
        with self._lock:
            delta = size_bytes - self._active_window_bytes
            if delta > 0 and not self._ensure_headroom(delta, (TIER_COLD, TIER_WARM)):
                self.rejected_count += 1
                return False
            self._active_window_bytes = size_bytes
            self._record_peak()
            return True

    def acquire_window(self, size_bytes):
        return self._reserve_counter("_active_window_bytes", size_bytes, (TIER_COLD, TIER_WARM))

    def release_window(self, size_bytes):
        self._release_counter("_active_window_bytes", size_bytes, "window")

    @contextmanager
    def window_scope(self, size_bytes):
        if not self.acquire_window(size_bytes):
            raise MemoryError("segmented window exceeds hard memory cap")
        try:
            yield size_bytes
        finally:
            self.release_window(size_bytes)

    def reserve_bake(self, size_bytes, *, shrink_tiers=(TIER_COLD,)):
        return self._reserve_counter("_bake_reserved_bytes", size_bytes, shrink_tiers)

    def release_bake(self, size_bytes):
        self._release_counter("_bake_reserved_bytes", size_bytes, "bake")

    def stats(self):
        with self._lock:
            tier_bytes = {tier: sum(bucket.values()) for tier, bucket in self._tiers.items()}
            tier_counts = {tier: len(bucket) for tier, bucket in self._tiers.items()}
            return {
                "hard_cap_bytes": self.hard_cap_bytes, "resident_bytes": self.resident_bytes,
                "inflight_bytes": self.inflight_bytes, "active_window_bytes": self._active_window_bytes,
                "bake_reserved_bytes": self._bake_reserved_bytes, "total_bytes": self._current_total(),
                "peak_bytes": self.peak_bytes, "eviction_count": self.eviction_count,
                "evicted_bytes": self.evicted_bytes, "rejected_count": self.rejected_count,
                "tier_bytes": tier_bytes, "tier_counts": tier_counts,
            }


class SegmentedPackReader:
    """Bounded-window reader for warmup.blk avoiding full-file 32-bit mmap."""

    def __init__(self, directory, *, window_bytes=DEFAULT_WINDOW_BYTES, io_mode="pread", memory_lock=None):
        self.directory = Path(directory)
        self.window_bytes = _validate_int(window_bytes, "window_bytes", 1)
        if self.window_bytes > MAX_PACK:
            raise ValueError("window_bytes exceeds MAX_PACK")
        if io_mode not in {"pread", "mmap"}:
            raise ValueError("io_mode must be 'pread' or 'mmap'")
        if io_mode == "mmap" and self.window_bytes < mmap.ALLOCATIONGRANULARITY:
            raise ValueError("mmap window_bytes must be >= mmap.ALLOCATIONGRANULARITY")
        self.io_mode = io_mode
        self.memory_lock = memory_lock
        self._io_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._closed = False
        self._active_window_bytes = self.peak_window_bytes = self.read_count = self.bytes_read = 0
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

    @property
    def active_window_bytes(self):
        with self._state_lock:
            return self._active_window_bytes

    def _cleanup_on_error(self):
        file_obj = getattr(self, "_file", None)
        if file_obj is not None:
            file_obj.close()
        self.index.data.close()

    @contextmanager
    def _window_scope(self, size):
        if self.memory_lock is not None and not self.memory_lock.acquire_window(size):
            raise MemoryError("segmented window exceeds hard memory cap")
        with self._state_lock:
            self._active_window_bytes += size
            self.peak_window_bytes = max(self.peak_window_bytes, self._active_window_bytes)
        try:
            yield
        finally:
            with self._state_lock:
                self._active_window_bytes -= size
            if self.memory_lock is not None:
                self.memory_lock.release_window(size)

    def _pread_exact(self, offset, length):
        pieces, cursor, remaining = [], offset, length
        while remaining > 0:
            chunk_len = min(remaining, self.window_bytes)
            with self._window_scope(chunk_len):
                chunk = self._read_at(cursor, chunk_len)
            if not chunk:
                raise OSError("unexpected EOF while reading warmup.blk")
            pieces.append(chunk)
            cursor += len(chunk)
            remaining -= len(chunk)
        return b"".join(pieces)

    def _read_at(self, offset, length):
        if hasattr(os, "pread"):
            return os.pread(self._fd, length, offset)
        with self._io_lock:
            self._file.seek(offset)
            return self._file.read(length)

    def _mmap_window_read(self, offset, length):
        gran = mmap.ALLOCATIONGRANULARITY
        pieces, cursor, remaining = [], offset, length
        while remaining > 0:
            aligned = cursor & ~(gran - 1)
            lead = cursor - aligned
            map_len = min(self.window_bytes, self.file_size - aligned)
            with self._window_scope(map_len):
                with mmap.mmap(self._fd, map_len, access=mmap.ACCESS_READ, offset=aligned) as view:
                    take = min(remaining, map_len - lead)
                    pieces.append(view[lead:lead + take])
            cursor += take
            remaining -= take
        return b"".join(pieces)

    def _read_range(self, offset, length):
        return self._mmap_window_read(offset, length) if self.io_mode == "mmap" else self._pread_exact(offset, length)

    def read(self, key):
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
        with self._state_lock:
            self.read_count += 1
            self.bytes_read += len(data)
        return data

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._file.close()
        self.index.data.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


@dataclass(frozen=True)
class BakePermit:
    width: int
    height: int
    estimated_bytes: int
    cold_freed_bytes: int


class MipBakeBudgetGuard:
    """32-bit Mip bake RSS estimator, concurrency serializer, and cold-cache gate."""

    def __init__(self, *, memory_lock=None, win32_constrained=True, max_concurrent_bakes=1, max_bake_bytes=None):
        _validate_int(max_concurrent_bakes, "max_concurrent_bakes", 1)
        if max_bake_bytes is not None:
            _validate_int(max_bake_bytes, "max_bake_bytes", 1)
        self.memory_lock = memory_lock
        self.win32_constrained = bool(win32_constrained)
        self.max_concurrent_bakes = 1 if self.win32_constrained else max_concurrent_bakes
        self.max_bake_bytes = max_bake_bytes
        self._semaphore = threading.Semaphore(self.max_concurrent_bakes)
        self._state_lock = threading.Lock()
        self.active_bakes = self.peak_concurrent_bakes = self.total_bakes = 0
        self.cold_bytes_freed = self.last_estimated_bytes = 0

    @staticmethod
    def estimate_peak_bytes(width, height):
        _validate_int(width, "width", 1)
        _validate_int(height, "height", 1)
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
        self._semaphore.acquire()
        reserved = False
        entered = False
        try:
            freed = 0
            if self.memory_lock is not None:
                freed = self.memory_lock.shrink_cold()
                if not self.memory_lock.reserve_bake(est_bytes, shrink_tiers=(TIER_COLD,)):
                    raise MemoryError(f"mip bake {est_bytes} bytes exceeds hard cap {self.memory_lock.hard_cap_bytes}")
                reserved = True
            with self._state_lock:
                self.active_bakes += 1
                entered = True
                self.peak_concurrent_bakes = max(self.peak_concurrent_bakes, self.active_bakes)
                self.total_bakes += 1
                self.cold_bytes_freed += freed
                self.last_estimated_bytes = est_bytes
            yield BakePermit(width, height, est_bytes, freed)
        finally:
            if entered:
                with self._state_lock:
                    self.active_bakes -= 1
            if reserved:
                self.memory_lock.release_bake(est_bytes)
            self._semaphore.release()

    def run_bake(self, executable, width, height, fmt, rgba_bytes, *, inspect=False, timeout=120):
        cmd = [str(executable), str(width), str(height), str(fmt)]
        if inspect:
            cmd.append("--inspect")
        with self.acquire_slot(width, height):
            return subprocess.run(cmd, input=rgba_bytes, capture_output=True, timeout=timeout)


__all__ = [
    "BakePermit", "DEFAULT_HARD_CAP_BYTES", "DEFAULT_WINDOW_BYTES", "MIP_BYTES_PER_PIXEL",
    "MemoryResidencyHardLock", "MipBakeBudgetGuard", "SegmentedPackReader",
    "TIER_COLD", "TIER_HOT", "TIER_WARM",
]
