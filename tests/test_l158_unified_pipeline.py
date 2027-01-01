# 【模块职责】端到端验证 L158 合流主模块的统一分级枚举、单账本硬锁、60 项乱序 RCM 顺序合并与 HDD/Mip 协同不变量。
# 【上游入口与下游输出】直接导入规范主文件 l158_stage_prefetch_scheduler 及 _pr82/_pr94 兼容层；校验热命中率、寻道放大比与硬锁上限。
# 【线程模型与不变量】在受控临时夹具与模拟机械盘延迟下，全程校验 active_window_bytes + resident_bytes + inflight_bytes <= hard_cap_bytes。
# 【安全修改指南（供人类与轻量 AI 阅读）】运行 python3 -m unittest discover -s tests -p 'test_l158_*.py' -v；严禁放宽热命中率 ≥ 99% 或寻道放大 ≤ 1.05x。

from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Lock
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from kritika_client_toolkit.fast_streaming.chd_pack import stage_pack
from kritika_client_toolkit.fast_streaming import l158_stage_prefetch_scheduler as canonical_mod
from kritika_client_toolkit.fast_streaming import l158_stage_prefetch_scheduler_pr82 as pr82_mod
from kritika_client_toolkit.fast_streaming import l158_stage_prefetch_scheduler_pr94 as pr94_mod
from kritika_client_toolkit.fast_streaming.l158_stage_prefetch_scheduler import (
    AdaptiveConcurrencyController,
    AssetTier,
    DEFAULT_HARD_CAP_BYTES,
    ExtentCoalescer,
    MemoryResidencyHardLock,
    MipBakeBudgetGuard,
    PreemptiveTierQueue,
    PrefetchPriority,
    SegmentedPackReader,
    StagePrefetchScheduler,
    StorageMediaAdapter,
    StorageTier,
    TIER_COLD,
    TIER_HOT,
    TIER_WARM,
    TieredResidentCache,
    UnifiedStagePrefetchPipeline,
    measure_seek_stats,
)


def _sha_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _build_rcm_60_pack(root: Path, *, mode: str = "stored", payload_bytes: int = 3584):
    pack_dir = root / f"unified_pack_{mode}"
    keys = []
    files = {}
    digests = {}
    for idx in range(60):
        bucket_tag = chr(ord("a") + ((idx * 7) % 26))
        key = f"stage/{bucket_tag}_{idx:02d}_asset.bin"
        keys.append(key)
        raw = (bytes([(idx * 23 + b) % 251 for b in range(256)]) * ((payload_bytes // 256) + 2))[:payload_bytes]
        src = root / f"src_{mode}_{idx:02d}.bin"
        src.write_bytes(raw)
        files[key] = src
        digests[key] = sha256(raw).hexdigest()
    links = {keys[idx]: {keys[idx + 1]} for idx in range(59)}
    stage_pack(files, links, pack_dir, mode)
    return pack_dir, keys, files, digests


class InstrumentedSegmentedPackReader(SegmentedPackReader):
    """Instrumented reader verifying memory hard lock invariant and HDD concurrency on every read."""

    def __init__(self, directory, *, window_bytes, io_mode="pread", memory_lock=None, simulated_delay_s=0.0):
        super().__init__(directory, window_bytes=window_bytes, io_mode=io_mode, memory_lock=memory_lock)
        self.simulated_delay_s = simulated_delay_s
        self._probe_lock = Lock()
        self.active_reads = 0
        self.peak_reads = 0
        self.observed_totals = []
        self.span_offsets = []

    def _set_window(self, size: int) -> None:
        super()._set_window(size)
        if self.memory_lock is not None:
            total = (
                self.memory_lock.active_window_bytes
                + self.memory_lock.resident_bytes
                + self.memory_lock.inflight_bytes
            )
            with self._probe_lock:
                self.observed_totals.append(total)

    def read_range(self, offset: int, length: int) -> bytes:
        with self._probe_lock:
            self.active_reads += 1
            self.peak_reads = max(self.peak_reads, self.active_reads)
            self.span_offsets.append(offset)
        try:
            if self.simulated_delay_s > 0.0:
                time.sleep(self.simulated_delay_s)
            return super().read_range(offset, length)
        finally:
            with self._probe_lock:
                self.active_reads -= 1


class TestUnifiedL158Pipeline(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def test_canonical_exports_aliases_and_thin_shim_identity(self):
        self.assertIs(PrefetchPriority, AssetTier)
        self.assertIs(TIER_HOT, AssetTier.HOT)
        self.assertIs(TIER_WARM, AssetTier.WARM)
        self.assertIs(TIER_COLD, AssetTier.COLD)
        self.assertLess(AssetTier.HOT, AssetTier.WARM)
        self.assertLess(AssetTier.WARM, AssetTier.COLD)

        for name in (
            "MemoryResidencyHardLock",
            "SegmentedPackReader",
            "MipBakeBudgetGuard",
            "BakePermit",
            "TIER_HOT",
            "TIER_WARM",
            "TIER_COLD",
        ):
            self.assertIs(getattr(pr82_mod, name), getattr(canonical_mod, name))

        for name in (
            "AssetTier",
            "PreemptiveTierQueue",
            "PrefetchRequest",
            "ResidentEntry",
            "ScheduleReceipt",
            "StagePrefetchScheduler",
            "TieredResidentCache",
        ):
            self.assertIs(getattr(pr94_mod, name), getattr(canonical_mod, name))

        for required in (
            AssetTier,
            ExtentCoalescer,
            AdaptiveConcurrencyController,
            StorageMediaAdapter,
            MemoryResidencyHardLock,
            SegmentedPackReader,
            MipBakeBudgetGuard,
            PreemptiveTierQueue,
            TieredResidentCache,
            StagePrefetchScheduler,
            UnifiedStagePrefetchPipeline,
        ):
            self.assertIsNotNone(required)

    def test_single_ledger_delegation_and_mip_bake_cold_eviction_sync(self):
        pack_dir, keys, _files, digests = _build_rcm_60_pack(self.root, mode="stored", payload_bytes=2048)
        hard_cap = 48 << 10
        with UnifiedStagePrefetchPipeline(
            pack_dir,
            hard_memory_cap_bytes=hard_cap,
            window_bytes=4 << 10,
            storage_tier=StorageTier.SATA_SSD,
            expected_digests=digests,
        ) as pipeline:
            self.assertIs(pipeline.resident.memory_lock, pipeline.memory_lock)
            self.assertIs(pipeline.mip_guard.memory_lock, pipeline.memory_lock)
            self.assertIs(pipeline._pack_reader.memory_lock, pipeline.memory_lock)

            hot_keys = keys[:6]
            cold_keys = keys[6:12]
            pipeline.observe_tier(
                {
                    AssetTier.HOT: [(k, 1.0, "sector_0") for k in hot_keys],
                    AssetTier.COLD: [(k, 0.2, "sector_1") for k in cold_keys],
                }
            )
            self.assertTrue(pipeline.wait_idle(timeout=5.0))
            self.assertEqual(pipeline.resident.resident_bytes, pipeline.memory_lock.resident_bytes)
            self.assertEqual(pipeline.resident.resident_bytes, 12 * 2048)

            with pipeline.acquire_mip_bake_slot(512, 512) as permit:
                self.assertEqual(permit.cold_freed_bytes, 6 * 2048)
                self.assertEqual(pipeline.resident.resident_bytes, 6 * 2048)
                for key in hot_keys:
                    self.assertTrue(pipeline.resident.contains(key))
                for key in cold_keys:
                    self.assertFalse(pipeline.resident.contains(key))
                    self.assertIsNone(pipeline.resident.get(key))

            self.assertLessEqual(pipeline.memory_lock.peak_bytes, hard_cap)

    def _run_end_to_end_60_item_hdd_stress(self, mode: str):
        pack_dir, keys, files, digests = _build_rcm_60_pack(self.root, mode=mode, payload_bytes=3584)
        idx_sha_before = _sha_file(pack_dir / "fast_vfs_chd.idx")
        blk_sha_before = _sha_file(pack_dir / "warmup.blk")

        hard_cap = 48 << 10  # 48 KiB tight 32-bit scaled hard lock
        window_bytes = 4 << 10
        shared_lock = MemoryResidencyHardLock(hard_cap_bytes=hard_cap)
        controller = AdaptiveConcurrencyController(StorageTier.AUTO)

        with InstrumentedSegmentedPackReader(
            pack_dir,
            window_bytes=window_bytes,
            io_mode="pread",
            memory_lock=shared_lock,
            simulated_delay_s=0.008,  # >= 6ms HDD latency triggers AUTO -> HDD convergence
        ) as reader:
            alpha_keys = sorted(keys)
            naive_offsets = [reader.index.locate(k)[1].offset for k in alpha_keys]
            naive_stats = measure_seek_stats(naive_offsets)
            self.assertGreater(naive_stats.backward_seeks, 10)
            self.assertGreater(naive_stats.amplification_ratio, 2.0)

            with UnifiedStagePrefetchPipeline(
                pack_reader=reader,
                hard_memory_cap_bytes=hard_cap,
                storage_controller=controller,
                memory_lock=shared_lock,
                expected_digests=digests,
            ) as pipeline:
                total_hot_required = 0
                total_hot_ready = 0
                # Walk 6 sectors of 10 out-of-order assets (60 total); 10 * 3.5 KiB = 35 KiB + 4 KiB window <= 48 KiB.
                for sector_idx in range(6):
                    sector_name = f"sector_{sector_idx}"
                    sector_hot = alpha_keys[sector_idx * 10 : (sector_idx + 1) * 10]
                    next_warm = alpha_keys[((sector_idx + 1) % 6) * 10 : ((sector_idx + 1) % 6) * 10 + 2]
                    before_event_count = len(pipeline._read_events)

                    pipeline.observe_tier(
                        {
                            AssetTier.HOT: [(k, 1.0 - i * 0.05, sector_name) for i, k in enumerate(sector_hot)],
                            AssetTier.WARM: [(k, 0.4, f"next_{sector_idx}") for k in next_warm],
                        }
                    )
                    self.assertTrue(pipeline.wait_idle(timeout=10.0))

                    payload, receipt = pipeline.consume_sector(sector_name, sector_hot, terrain_key=sector_hot[0])
                    total_hot_required += receipt.required
                    total_hot_ready += receipt.ready
                    self.assertEqual(receipt.hit_rate, 1.0)
                    self.assertTrue(receipt.terrain_ready)
                    self.assertTrue(receipt.entry_ready)
                    for key in sector_hot:
                        self.assertEqual(payload[key], files[key].read_bytes())
                        self.assertEqual(receipt.digests[key].hex(), digests[key])

                    # Every sector's HOT span read must have 0 backward seeks and <= 1.05x amplification.
                    sector_hot_offsets = [
                        offset for tier, offset in pipeline._read_events[before_event_count:] if tier == AssetTier.HOT
                    ]
                    sector_seek = measure_seek_stats(sector_hot_offsets)
                    self.assertEqual(sector_seek.backward_seeks, 0)
                    self.assertLessEqual(sector_seek.amplification_ratio, 1.05)

                    self.assertLessEqual(
                        shared_lock.active_window_bytes + shared_lock.resident_bytes + shared_lock.inflight_bytes,
                        hard_cap,
                    )

                overall_hit_rate = total_hot_ready / total_hot_required
                self.assertGreaterEqual(overall_hit_rate, 0.99)
                self.assertEqual(controller.tier, StorageTier.HDD)
                self.assertEqual(controller.max_inflight, 1)
                self.assertFalse(controller.allow_cold_prefetch)
                self.assertLessEqual(shared_lock.peak_bytes, hard_cap)
                self.assertGreater(len(reader.observed_totals), 0)
                self.assertTrue(all(total <= hard_cap for total in reader.observed_totals))
                self.assertEqual(shared_lock.active_window_bytes, 0)
                self.assertEqual(shared_lock.inflight_bytes, 0)

        self.assertEqual(_sha_file(pack_dir / "fast_vfs_chd.idx"), idx_sha_before)
        self.assertEqual(_sha_file(pack_dir / "warmup.blk"), blk_sha_before)

    def test_end_to_end_60_item_stored_hdd_tight_48kib_hard_lock(self):
        self._run_end_to_end_60_item_hdd_stress("stored")

    @unittest.skipUnless(sys.platform == "linux", "Requires system liblz4 on Linux")
    def test_end_to_end_60_item_lz4_hdd_tight_48kib_hard_lock(self):
        self._run_end_to_end_60_item_hdd_stress("lz4")

    def test_end_to_end_60_item_192mib_single_pass_coalescing_zero_backward_seeks(self):
        pack_dir, keys, files, digests = _build_rcm_60_pack(self.root, mode="stored", payload_bytes=4096)
        alpha_keys = sorted(keys)
        with UnifiedStagePrefetchPipeline(
            pack_dir,
            hard_memory_cap_bytes=DEFAULT_HARD_CAP_BYTES,
            window_bytes=64 << 10,
            storage_tier=StorageTier.HDD,
            expected_digests=digests,
        ) as pipeline:
            pipeline.observe_tier(
                {AssetTier.HOT: [(k, 1.0 - idx * 0.01, "full_stage") for idx, k in enumerate(alpha_keys)]}
            )
            self.assertTrue(pipeline.wait_idle(timeout=5.0))
            payload, receipt = pipeline.consume_sector("full_stage", alpha_keys, terrain_key=alpha_keys[0])
            self.assertEqual(receipt.hit_rate, 1.0)
            self.assertEqual(receipt.ready, 60)
            self.assertLess(pipeline._span_count, 60)
            seek = pipeline.seek_stats()
            self.assertEqual(seek.backward_seeks, 0)
            self.assertLessEqual(seek.amplification_ratio, 1.05)
            self.assertLessEqual(pipeline.memory_lock.peak_bytes, DEFAULT_HARD_CAP_BYTES)
            for key in alpha_keys:
                self.assertEqual(payload[key], files[key].read_bytes())


if __name__ == "__main__":
    unittest.main()
