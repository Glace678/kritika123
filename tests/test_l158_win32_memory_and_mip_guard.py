# 【模块职责】验证 32 位分段包读取、驻留内存硬锁与 Mip 烘焙预算闸门的正确性与抗 OOM 不变量。
# 【上游入口与下游输出】测试 l158_stage_prefetch_scheduler 与真实 stage_pack、mip_bake.cpp 产物。
# 【线程模型与不变量】所有临时目录与编译产物均在隔离沙箱内创建并销毁，不修改仓库内任何既有文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】运行 pytest tests/test_l158_win32_memory_and_mip_guard.py -v 验证。

from concurrent.futures import ThreadPoolExecutor
import mmap
from pathlib import Path
import random
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from kritika_client_toolkit.fast_streaming.chd_pack import ResourceCache, stage_pack
from kritika_client_toolkit.fast_streaming.l158_stage_prefetch_scheduler import (
    MIP_BYTES_PER_PIXEL,
    MemoryResidencyHardLock,
    MipBakeBudgetGuard,
    SegmentedPackReader,
    TIER_COLD,
    TIER_HOT,
    TIER_WARM,
)


MIP_BAKE_CPP = REPO_ROOT / "kritika_client_toolkit" / "fast_streaming" / "mip_bake.cpp"

EXTREME_MIP_DIMENSIONS = (
    (1, 1),
    (2, 2),
    (3, 3),
    (3, 1),
    (1, 3),
    (5, 7),
    (13, 29),
    (255, 257),
    (513, 259),
    (16384, 1),
    (1, 16384),
    (4096, 4096),
)


def _build_sample_pack(base_dir, mode):
    src_dir = base_dir / f"src_{mode}"
    src_dir.mkdir()
    rng = random.Random(15801)
    sizes = {
        "stage/a_small.bin": 512,
        "stage/b_medium.bin": 12288,
        "stage/c_large.bin": 45056,
        "stage/d_repeat.bin": 32768,
        "stage/e_tail.bin": 4097,
    }
    paths = {}
    for key, length in sizes.items():
        file_path = src_dir / key.replace("/", "_")
        if "repeat" in key:
            payload = (b"KRITIKA_L158_PATTERN_" * (length // 21 + 1))[:length]
        else:
            payload = rng.randbytes(length)
        file_path.write_bytes(payload)
        paths[key] = file_path
    graph = {
        "stage/a_small.bin": ["stage/b_medium.bin"],
        "stage/b_medium.bin": ["stage/c_large.bin"],
        "stage/c_large.bin": ["stage/d_repeat.bin"],
    }
    pack_dir = base_dir / f"pack_{mode}"
    stage_pack(paths, graph, pack_dir, mode)
    return pack_dir, list(paths.keys())


def _run_low_memory_stress(case, hard_cap_bytes, seed):
    rng = random.Random(seed)
    lock = MemoryResidencyHardLock(hard_cap_bytes=hard_cap_bytes)
    hot_count = 8
    hot_size = hard_cap_bytes // 16
    hot_keys = [f"stage0/hot_{idx}" for idx in range(hot_count)]
    for key in hot_keys:
        case.assertTrue(lock.try_acquire(hot_size, TIER_HOT, key=key))
    hot_requests = 0
    hot_hits = 0
    stage_id = 0
    for step in range(500):
        if step > 0 and step % 125 == 0:
            stage_id += 1
            lock.demote_tier(TIER_HOT, TIER_WARM)
            hot_keys = [f"stage{stage_id}/hot_{idx}" for idx in range(hot_count)]
            for key in hot_keys:
                case.assertTrue(lock.try_acquire(hot_size, TIER_HOT, key=key))
        roll = rng.random()
        if roll < 0.55:
            hot_requests += 1
            if lock.touch(rng.choice(hot_keys)):
                hot_hits += 1
        elif roll < 0.80:
            warm_key = f"stage{stage_id}/warm_{rng.randint(0, 63)}"
            lock.try_acquire(rng.randint(2048, 8192), TIER_WARM, key=warm_key)
        else:
            cold_key = f"stage{stage_id}/cold_{step}"
            lock.try_acquire(rng.randint(4096, 16384), TIER_COLD, key=cold_key)
        case.assertLessEqual(lock.total_bytes, hard_cap_bytes)
    return lock, hot_hits, hot_requests


class TestMemoryResidencyHardLock(unittest.TestCase):
    def test_low_memory_64k_and_128k_stress(self):
        for cap, seed in ((64 << 10, 101), (128 << 10, 202)):
            lock, hot_hits, hot_requests = _run_low_memory_stress(self, cap, seed)
            self.assertLessEqual(lock.peak_bytes, cap)
            self.assertGreater(lock.eviction_count, 0)
            self.assertGreater(hot_requests, 0)
            hit_rate = hot_hits / hot_requests
            self.assertGreaterEqual(hit_rate, 0.99)

    def test_unified_accounting_and_rejection_telemetry(self):
        lock = MemoryResidencyHardLock(hard_cap_bytes=32 << 10)
        self.assertTrue(lock.try_acquire(16 << 10, TIER_HOT, key="hero"))
        self.assertTrue(lock.try_acquire(8 << 10, TIER_COLD, key="prop_a"))
        self.assertTrue(lock.reserve_inflight(12 << 10))
        self.assertEqual(lock.resident_bytes, 16 << 10)
        self.assertEqual(lock.inflight_bytes, 12 << 10)
        self.assertFalse(lock.set_active_window(8 << 10))
        self.assertEqual(lock.rejected_count, 1)
        self.assertTrue(lock.set_active_window(4 << 10))
        self.assertEqual(lock.total_bytes, 32 << 10)
        self.assertLessEqual(lock.peak_bytes, 32 << 10)
        lock.release_inflight(12 << 10)
        self.assertTrue(lock.set_active_window(0))
        stats = lock.stats()
        self.assertEqual(stats["total_bytes"], 16 << 10)
        self.assertGreaterEqual(stats["eviction_count"], 1)

    def test_anonymous_acquire_and_shrink_cold(self):
        lock = MemoryResidencyHardLock(hard_cap_bytes=16 << 10)
        self.assertTrue(lock.try_acquire(6 << 10, TIER_COLD))
        self.assertTrue(lock.try_acquire(6 << 10, TIER_COLD))
        self.assertTrue(lock.try_acquire(4 << 10, TIER_HOT, key="pinned"))
        freed = lock.shrink_cold()
        self.assertEqual(freed, 12 << 10)
        self.assertEqual(lock.resident_bytes, 4 << 10)
        self.assertTrue(lock.touch("pinned"))


class TestSegmentedPackReader(unittest.TestCase):
    def test_two_open_readers_cannot_spend_the_same_window_budget(self):
        started = threading.Event()
        release = threading.Event()

        class PausedReader(SegmentedPackReader):
            def _read_at(self, offset, length):
                started.set()
                if not release.wait(10):
                    raise TimeoutError("second reader did not complete")
                return super()._read_at(offset, length)

        with TemporaryDirectory() as tmp:
            pack, _ = _build_sample_pack(Path(tmp), "stored")
            key = "stage/c_large.bin"
            budget = MemoryResidencyHardLock(hard_cap_bytes=4096)
            with PausedReader(pack, window_bytes=4096, memory_lock=budget) as first:
                with SegmentedPackReader(pack, window_bytes=4096, memory_lock=budget) as second:
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        pending = pool.submit(first.read, key)
                        try:
                            self.assertTrue(started.wait(10))
                            with self.assertRaises(MemoryError):
                                second.read(key)
                            self.assertEqual(budget.active_window_bytes, 4096)
                        finally:
                            release.set()
                        expected = pending.result()
                        self.assertEqual(second.read(key), expected)
            self.assertEqual(budget.active_window_bytes, 0)

    def test_byte_parity_and_window_cap_stored_and_lz4(self):
        window_cap = max(8192, mmap.ALLOCATIONGRANULARITY)
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            for mode in ("stored", "lz4"):
                pack_dir, keys = _build_sample_pack(base, mode)
                self._verify_pack_readers(pack_dir, keys, window_cap)

    def _verify_pack_readers(self, pack_dir, keys, window_cap):
        with ResourceCache(pack_dir) as reference:
            expected = {key: reference.read(key) for key in keys}
        for io_mode in ("pread", "mmap"):
            lock = MemoryResidencyHardLock(hard_cap_bytes=window_cap * 2)
            with SegmentedPackReader(
                pack_dir,
                window_bytes=window_cap,
                io_mode=io_mode,
                memory_lock=lock,
            ) as reader:
                for key in keys:
                    self.assertEqual(reader.read(key), expected[key])
                    self.assertEqual(reader.active_window_bytes, 0)
                self.assertLessEqual(reader.peak_window_bytes, window_cap)
                self.assertLessEqual(lock.peak_bytes, window_cap)
                self.assertEqual(reader.read_count, len(keys))

    def _read_all(self, pack_dir, keys):
        with SegmentedPackReader(pack_dir, window_bytes=4096) as reader:
            for key in keys:
                reader.read(key)

    def test_corruption_and_missing_key_detection(self):
        with TemporaryDirectory() as tmp:
            pack_dir, keys = _build_sample_pack(Path(tmp), "stored")
            with SegmentedPackReader(pack_dir, window_bytes=4096) as reader:
                self.assertRaises(KeyError, reader.read, "stage/nonexistent.bin")
            blk_path = pack_dir / "warmup.blk"
            raw = bytearray(blk_path.read_bytes())
            raw[0] ^= 0xFF
            blk_path.write_bytes(raw)
            self.assertRaises(ValueError, self._read_all, pack_dir, keys)


class TestMipBakeBudgetGuard(unittest.TestCase):
    def test_failed_admission_leaves_no_active_bake(self):
        class UnavailableColdCache:
            def shrink_cold(self):
                raise OSError("cold cache unavailable")

        guard = MipBakeBudgetGuard(memory_lock=UnavailableColdCache())
        with self.assertRaisesRegex(OSError, "cold cache unavailable"):
            with guard.acquire_slot(4, 4):
                self.fail("a failed admission cannot start a native bake")
        self.assertEqual((guard.active_bakes, guard.total_bakes), (0, 0))

    def test_peak_estimation_accuracy_and_bounds(self):
        est_4k = MipBakeBudgetGuard.estimate_peak_bytes(4096, 4096)
        self.assertEqual(est_4k, 4096 * 4096 * MIP_BYTES_PER_PIXEL)
        measured_4k = int(450.33 * 1024 * 1024)
        relative_err = abs(est_4k - measured_4k) / measured_4k
        self.assertLess(relative_err, 0.01)
        self.assertEqual(MipBakeBudgetGuard.estimate_peak_bytes(2048, 2048), 112 << 20)
        for bad in ((0, 16), (16, 0), (-1, 8), (16385, 1), (4097, 4097)):
            with self.assertRaises(ValueError):
                MipBakeBudgetGuard.estimate_peak_bytes(*bad)

    def test_serialization_and_cold_cache_shrink(self):
        lock = MemoryResidencyHardLock(hard_cap_bytes=64 << 10)
        lock.try_acquire(16 << 10, TIER_HOT, key="hud")
        lock.try_acquire(24 << 10, TIER_COLD, key="far_terrain")
        guard = MipBakeBudgetGuard(
            memory_lock=lock,
            win32_constrained=True,
            max_concurrent_bakes=4,
        )
        self.assertEqual(guard.max_concurrent_bakes, 1)
        overlap = []

        def worker():
            with guard.acquire_slot(512, 512):
                overlap.append(guard.active_bakes)
                time.sleep(0.02)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(guard.peak_concurrent_bakes, 1)
        self.assertEqual(max(overlap), 1)
        self.assertEqual(guard.total_bakes, 4)
        self.assertEqual(guard.cold_bytes_freed, 24 << 10)
        self.assertTrue(lock.touch("hud"))
        self.assertFalse(lock.touch("far_terrain"))

    def test_mip_bake_cpp_asan_ubsan_extreme_dimensions(self):
        compiler = shutil.which("g++") or shutil.which("clang++")
        if compiler is None:
            self.skipTest("g++/clang++ unavailable for ASan/UBSan mip_bake regression")
        with TemporaryDirectory() as tmp:
            binary = Path(tmp) / "mip_bake_asan"
            compile_cmd = [
                compiler,
                "-std=c++20",
                "-O1",
                "-g",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                str(MIP_BAKE_CPP),
                "-o",
                str(binary),
            ]
            build = subprocess.run(compile_cmd, capture_output=True, text=True, timeout=60)
            self.assertEqual(build.returncode, 0, build.stderr)
            self._run_mip_bake_matrix(binary)

    def _run_mip_bake_matrix(self, binary):
        lock = MemoryResidencyHardLock(hard_cap_bytes=64 << 20)
        guard = MipBakeBudgetGuard(memory_lock=lock, win32_constrained=True)
        for width, height in EXTREME_MIP_DIMENSIONS:
            rgba = bytes(width * height * 4)
            result = guard.run_bake(binary, width, height, 1, rgba, timeout=120)
            stderr_text = result.stderr.decode("utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, f"{width}x{height}: {stderr_text}")
            self.assertEqual(stderr_text, "", f"sanitizer output on {width}x{height}: {stderr_text}")
            if width == 1 and height == 1:
                self.assertEqual(len(result.stdout), 0)
            else:
                self.assertGreater(len(result.stdout), 0)
        self.assertEqual(guard.peak_concurrent_bakes, 1)


if __name__ == "__main__":
    unittest.main()
