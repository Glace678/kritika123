# 【模块职责】验证 L158 扇区合并与 HDD/NVMe 自适应并发控制器的寻道放大、稳态收敛与 CRC32C 完整性。
# 【上游入口与下游输出】在临时目录构建 60 项 RCM 打包 CHD 缓存，覆盖 stored/lz4、模拟介质与字节损坏场景。
# 【线程模型与不变量】所有测试均使用确定性临时夹具与合成延迟，不触碰真实游戏目录或任何既定禁区文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】同时支持 pytest 与 unittest 运行；禁止放宽寻道放大比 ≤ 1.05x 或吞掉 CRC32C 异常。
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Lock
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kritika_client_toolkit.fast_streaming.chd_pack import ResourceCache, stage_pack
from kritika_client_toolkit.fast_streaming import l158_stage_prefetch_scheduler as scheduler_mod
from kritika_client_toolkit.fast_streaming.l158_stage_prefetch_scheduler import (
    AdaptiveConcurrencyController,
    ExtentCoalescer,
    ExtentEntry,
    ExtentSpan,
    MAX_EXTENT_BYTES_LIMIT,
    MAX_INFLIGHT_LIMIT,
    PrefetchPriority,
    StorageMediaAdapter,
    StorageTier,
    measure_seek_stats,
)


def _build_rcm_60_pack(root, mode="stored"):
    pack_dir = root / f"pack_{mode}"
    keys = []
    files = {}
    for idx in range(60):
        # 故意令字母序与 RCM 依赖链顺序显著错位，复现 60 项打包资产寻道放大
        bucket_tag = chr(ord("a") + ((idx * 7) % 26))
        key = f"stage/{bucket_tag}_{idx:02d}_asset.bin"
        keys.append(key)
        payload = (bytes([(idx * 19 + b) % 251 for b in range(256)]) * 48)[: 12288 + (idx % 5) * 256]
        src = root / f"src_{mode}_{idx:02d}.bin"
        src.write_bytes(payload)
        files[key] = src
    links = {}
    for idx in range(59):
        links[keys[idx]] = {keys[idx + 1]}
    stage_pack(files, links, pack_dir, mode)
    return pack_dir, keys, files


class ExtentCoalescerTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def _verify_60_item_pack(self, mode):
        pack_dir, keys, files = _build_rcm_60_pack(self.root, mode=mode)
        with ResourceCache(pack_dir) as cache:
            alpha_keys = sorted(keys)
            alpha_offsets = [cache.index.locate(k)[1].offset for k in alpha_keys]
            alpha_stats = measure_seek_stats(alpha_offsets)
            self.assertGreater(alpha_stats.backward_seeks, 10)
            self.assertGreater(alpha_stats.amplification_ratio, 2.0)

            coalescer = ExtentCoalescer(cache.index, max_gap_bytes=64 << 10, max_extent_bytes=2 << 20)
            spans = coalescer.coalesce(alpha_keys, priority=PrefetchPriority.HOT)
            ordered_offsets = [entry.offset for span in spans for entry in span.entries]
            coalesced_stats = measure_seek_stats(ordered_offsets)

            self.assertEqual(coalesced_stats.backward_seeks, 0)
            self.assertLessEqual(coalesced_stats.amplification_ratio, 1.05)
            self.assertAlmostEqual(coalesced_stats.amplification_ratio, 1.0, places=6)
            self.assertLess(len(spans), len(keys))

            decoded = {}
            for span in spans:
                self.assertLessEqual(span.total_bytes, MAX_EXTENT_BYTES_LIMIT)
                decoded.update(coalescer.read_span(span, cache.data))
            self.assertEqual(len(decoded), 60)
            for key, src in files.items():
                self.assertEqual(decoded[key], src.read_bytes())
                self.assertEqual(decoded[key], cache.read(key))

    def test_rcm_60_stored_seek_amplification_eliminated(self):
        self._verify_60_item_pack("stored")

    @unittest.skipUnless(sys.platform == "linux", "Requires system liblz4 on Linux")
    def test_rcm_60_lz4_seek_amplification_eliminated(self):
        self._verify_60_item_pack("lz4")

    def test_extent_span_limit_and_priority_buckets(self):
        pack_dir, keys, _ = _build_rcm_60_pack(self.root, mode="stored")
        with ResourceCache(pack_dir) as cache:
            coalescer = ExtentCoalescer(cache.index, max_gap_bytes=64 << 10, max_extent_bytes=64 << 10)
            with self.assertRaises(ValueError):
                ExtentCoalescer(cache.index, max_extent_bytes=MAX_EXTENT_BYTES_LIMIT + 1)

            hot_keys = keys[:15]
            warm_keys = keys[10:35]
            cold_keys = keys[35:]
            buckets = {
                PrefetchPriority.HOT: hot_keys,
                PrefetchPriority.WARM: warm_keys,
                PrefetchPriority.COLD: cold_keys,
            }
            spans_all = coalescer.coalesce_buckets(buckets, allow_cold=True)
            seen_priorities = [span.priority for span in spans_all]
            self.assertEqual(seen_priorities, sorted(seen_priorities))
            for span in spans_all:
                self.assertLessEqual(span.total_bytes, 64 << 10)
            all_keys = [e.key for s in spans_all for e in s.entries]
            self.assertEqual(len(all_keys), len(set(all_keys)))
            self.assertEqual(len(all_keys), 60)

            spans_hdd = coalescer.coalesce_buckets(buckets, allow_cold=False)
            self.assertTrue(all(span.priority != PrefetchPriority.COLD for span in spans_hdd))
            hdd_keys = {e.key for s in spans_hdd for e in s.entries}
            self.assertEqual(hdd_keys, set(hot_keys) | set(warm_keys))

    def _assert_corrupt_rejected(self, mode):
        pack_dir, keys, _ = _build_rcm_60_pack(self.root, mode=mode)
        with ResourceCache(pack_dir) as cache:
            coalescer = ExtentCoalescer(cache.index)
            target = coalescer.coalesce(keys[:5])[0]
            corrupted = bytearray(cache.data[target.start_offset:target.end_offset])
            corrupted[len(corrupted) // 2] ^= 0xFF
            with self.assertRaises(ValueError):
                coalescer.decode_span(target, bytes(corrupted))

    def test_corrupt_bytes_caught_by_crc32c_stored_and_lz4(self):
        self._assert_corrupt_rejected("stored")
        if sys.platform == "linux":
            self._assert_corrupt_rejected("lz4")


class AdaptiveConcurrencyControllerTests(unittest.TestCase):
    def test_hdd_simulation_shrinks_to_single_inflight_without_oscillation(self):
        controller = AdaptiveConcurrencyController(StorageTier.AUTO)
        self.assertEqual(controller.tier, StorageTier.SATA_SSD)
        self.assertEqual(controller.max_inflight, 2)

        for _ in range(3):
            controller.record_sample(latency_ms=10.0, bytes_read=800 << 10, throughput_mib_s=80.0)
        self.assertEqual(controller.tier, StorageTier.HDD)
        self.assertEqual(controller.max_inflight, 1)
        self.assertEqual(controller.max_gap_bytes, 64 << 10)
        self.assertFalse(controller.allow_cold_prefetch)
        self.assertEqual(controller.transition_count, 1)

        # 偶发一次高速缓存命中不应引起状态震荡
        controller.record_sample(latency_ms=0.2, bytes_read=64 << 10, throughput_mib_s=1200.0)
        for _ in range(10):
            controller.record_sample(latency_ms=10.0, bytes_read=800 << 10, throughput_mib_s=80.0)
        self.assertEqual(controller.tier, StorageTier.HDD)
        self.assertEqual(controller.max_inflight, 1)
        self.assertEqual(controller.transition_count, 1)

    def test_nvme_simulation_stabilizes_at_four_without_oscillation(self):
        controller = AdaptiveConcurrencyController(StorageTier.AUTO)
        for _ in range(5):
            controller.record_sample(latency_ms=0.1, bytes_read=150 << 10, throughput_mib_s=1500.0)
        self.assertEqual(controller.tier, StorageTier.NVME)
        self.assertEqual(controller.max_inflight, 4)
        self.assertLessEqual(controller.max_inflight, MAX_INFLIGHT_LIMIT)
        self.assertEqual(controller.max_gap_bytes, 4 << 10)
        self.assertTrue(controller.allow_cold_prefetch)
        self.assertEqual(controller.transition_count, 1)

        # 偶发一次抖动不应导致 NVMe 退化震荡
        controller.record_sample(latency_ms=2.0, bytes_read=64 << 10, throughput_mib_s=300.0)
        for _ in range(10):
            controller.record_sample(latency_ms=0.1, bytes_read=150 << 10, throughput_mib_s=1500.0)
        self.assertEqual(controller.tier, StorageTier.NVME)
        self.assertEqual(controller.max_inflight, 4)
        self.assertEqual(controller.transition_count, 1)

    def test_sata_intermediate_and_explicit_overrides(self):
        sata = AdaptiveConcurrencyController(StorageTier.AUTO)
        for _ in range(12):
            sata.record_sample(latency_ms=2.5, bytes_read=256 << 10, throughput_mib_s=250.0)
        self.assertEqual(sata.tier, StorageTier.SATA_SSD)
        self.assertEqual(sata.max_inflight, 2)
        self.assertEqual(sata.transition_count, 0)

        forced_hdd = AdaptiveConcurrencyController(StorageTier.HDD)
        for _ in range(10):
            forced_hdd.record_sample(latency_ms=0.1, bytes_read=150 << 10, throughput_mib_s=1500.0)
        self.assertEqual(forced_hdd.tier, StorageTier.HDD)
        self.assertEqual(forced_hdd.max_inflight, 1)

        forced_nvme = AdaptiveConcurrencyController(StorageTier.NVME)
        for _ in range(10):
            forced_nvme.record_sample(latency_ms=12.0, bytes_read=800 << 10, throughput_mib_s=70.0)
        self.assertEqual(forced_nvme.tier, StorageTier.NVME)
        self.assertEqual(forced_nvme.max_inflight, 4)

    def test_hdd_recovers_to_sata_on_4ms_random_samples_after_cooldown(self):
        now = [0.0]
        controller = AdaptiveConcurrencyController(StorageTier.AUTO, cooldown_s=1.0, clock=lambda: now[0])
        for _ in range(3):
            controller.record_sample(latency_ms=10.0, bytes_read=64 << 10, throughput_mib_s=80.0)
            now[0] += 0.1
        self.assertEqual(controller.tier, StorageTier.HDD)
        self.assertEqual(controller.max_inflight, 1)

        # 连续 10 次 4.0 ms 随机样本（间隔满足冷却期），验证单并发 IOPS 公式不再锁死恢复分支
        for _ in range(10):
            now[0] += 0.25
            controller.record_sample(latency_ms=4.0, bytes_read=16 << 10, is_random=True)
        self.assertEqual(controller.tier, StorageTier.SATA_SSD)
        self.assertGreater(controller.max_inflight, 1)
        self.assertEqual(controller.max_inflight, 2)
        self.assertTrue(controller.allow_cold_prefetch)


class StorageMediaAdapterTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def test_adapter_hdd_sequential_and_nvme_bounded_concurrent(self):
        pack_dir, keys, files = _build_rcm_60_pack(self.root, mode="stored")
        with ResourceCache(pack_dir) as cache:
            buckets = {
                PrefetchPriority.HOT: keys[:20],
                PrefetchPriority.WARM: keys[20:45],
                PrefetchPriority.COLD: keys[45:],
            }
            lock = Lock()
            active = {"now": 0, "peak": 0}

            def tracked_reader(offset, length):
                with lock:
                    active["now"] += 1
                    active["peak"] = max(active["peak"], active["now"])
                time.sleep(0.002)
                raw = cache.data[offset:offset + length]
                with lock:
                    active["now"] -= 1
                return raw

            hdd_ctrl = AdaptiveConcurrencyController(StorageTier.HDD)
            hdd_adapter = StorageMediaAdapter(cache.index, tracked_reader, hdd_ctrl)
            hdd_data, hdd_spans = hdd_adapter.execute_buckets(buckets, measure_io=False)
            self.assertEqual(active["peak"], 1)
            self.assertEqual(len(hdd_data), 45)
            self.assertLess(len(hdd_spans), 45)

            active["now"] = 0
            active["peak"] = 0
            nvme_ctrl = AdaptiveConcurrencyController(StorageTier.NVME)
            nvme_adapter = StorageMediaAdapter(cache.index, tracked_reader, nvme_ctrl)
            nvme_adapter.coalescer.max_extent_bytes = 64 << 10
            nvme_data, _ = nvme_adapter.execute_buckets(buckets, measure_io=False)
            self.assertLessEqual(active["peak"], 4)
            self.assertEqual(len(nvme_data), 60)
            for key, src in files.items():
                self.assertEqual(nvme_data[key], src.read_bytes())

    def test_sata_2mib_coalesced_reads_do_not_misclassify_as_hdd(self):
        pack_dir, keys, _ = _build_rcm_60_pack(self.root, mode="stored")
        with ResourceCache(pack_dir) as cache:
            ctrl = AdaptiveConcurrencyController(StorageTier.AUTO)
            adapter = StorageMediaAdapter(cache.index, cache.data, ctrl)
            # 构造 2 MiB 多资产合并跨度，模拟 250 MiB/s SATA SSD 每次耗时 8.0 ms
            two_mib = 2 << 20
            entries = (
                ExtentEntry("stage/a.bin", 0, 1 << 20, 1 << 20, 0, 0),
                ExtentEntry("stage/b.bin", 1 << 20, 1 << 20, 1 << 20, 0, 0),
            )
            span = ExtentSpan(0, two_mib, entries, PrefetchPriority.WARM)
            ns_ticks = iter([i * 8_000_000 for i in range(20)])
            with (
                patch.object(adapter.coalescer, "read_span", return_value={"stage/a.bin": b""}),
                patch.object(scheduler_mod.time, "perf_counter_ns", side_effect=lambda: next(ns_ticks)),
            ):
                for _ in range(10):
                    adapter._read_one(span, measure_io=True)
            self.assertEqual(ctrl.tier, StorageTier.SATA_SSD)
            self.assertEqual(ctrl.max_inflight, 2)
            self.assertEqual(ctrl.transition_count, 0)


if __name__ == "__main__":
    unittest.main()
