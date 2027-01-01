# 【模块职责】验证 l158 三级流式预取调度器的换门冷区 LRU 驱逐、热任务抢占、温区防饥饿与只读包兼容。
# 【上游入口与下游输出】在临时目录构建真实 CHD ResourceCache 与可控回调；核验命中率、字节一致与内存硬上限。
# 【线程模型与不变量】并发与确定性单步测试均不依赖脆弱 sleep；全程检查 resident_bytes + inflight_bytes <= cap。
# 【安全修改指南（供人类与轻量 AI 阅读）】保持 40 KiB 双门换向、冷区积压抢占、老化、钉住超限与只读校验五类覆盖。

import sys
import unittest
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kritika_client_toolkit.fast_streaming.chd_pack import ResourceCache, stage_pack
from kritika_client_toolkit.fast_streaming.l158_stage_prefetch_scheduler_pr94 import (
    AssetTier,
    PreemptiveTierQueue,
    PrefetchRequest,
    ResidentEntry,
    ScheduleReceipt,
    StagePrefetchScheduler,
    TieredResidentCache,
)


def _sha_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _make_asset_bytes(name: str, size: int) -> bytes:
    seed = f"{name}|".encode()
    repeats = (size // len(seed)) + 1
    return (seed * repeats)[:size]


def _build_dual_gate_pack(root: Path, per_asset_bytes: int = 5120):
    source_dir = root / "sources"
    source_dir.mkdir()
    gate_a = [f"gate_a/asset_{i}.mesh" for i in range(8)]
    gate_b = [f"gate_b/asset_{i}.mesh" for i in range(8)]
    paths: dict[str, Path] = {}
    digests: dict[str, str] = {}
    for key in gate_a + gate_b:
        file_path = source_dir / key
        file_path.parent.mkdir(parents=True, exist_ok=True)
        raw = _make_asset_bytes(key, per_asset_bytes)
        file_path.write_bytes(raw)
        paths[key] = file_path
        digests[key] = sha256(raw).hexdigest()
    pack_dir = root / "pack"
    stage_pack(paths, {}, pack_dir, "lz4")
    return pack_dir, paths, digests, gate_a, gate_b


class TestL158PrefetchScheduler(unittest.TestCase):
    def test_dual_gate_switch_40kib_budget_reaches_100_percent_hit_rate(self):
        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory()))
            pack_dir, paths, digests, gate_a, gate_b = _build_dual_gate_pack(root, per_asset_bytes=5120)
            cache = stack.enter_context(ResourceCache(pack_dir))
            cap = 40 * 1024  # 40 KiB tight budget: fits exactly 8 x 5 KiB assets

            with StagePrefetchScheduler(cap, cache=cache, expected_digests=digests, max_workers=2) as sched:
                sched.observe_tier(
                    {AssetTier.HOT: [(k, 1.0 - idx * 0.05, "gate_a") for idx, k in enumerate(gate_a)]}
                )
                self.assertTrue(sched.wait_idle(timeout=5.0))
                self.assertEqual(sched.resident.resident_bytes, cap)
                self.assertEqual(sched.resident.inflight_bytes, 0)

                # Player switches direction to gate_b: gate_a is demoted to COLD and evicted by LRU.
                admitted = sched.observe_tier(
                    {
                        AssetTier.HOT: [(k, 1.0 - idx * 0.05, "gate_b") for idx, k in enumerate(gate_b)],
                        AssetTier.COLD: [(k, 0.1, "gate_a") for k in gate_a],
                    }
                )
                self.assertTrue(all(admitted[k] for k in gate_b))
                self.assertTrue(sched.wait_idle(timeout=5.0))

                payload, receipt = sched.consume_sector("gate_b", gate_b, terrain_key=gate_b[0])
                self.assertIsInstance(receipt, ScheduleReceipt)
                self.assertEqual(receipt.hit_rate, 1.0)
                self.assertTrue(receipt.terrain_ready)
                self.assertTrue(receipt.entry_ready)
                self.assertEqual(receipt.ready, 8)
                self.assertEqual(receipt.evicted_count, 8)
                self.assertEqual(receipt.evicted_bytes, cap)
                self.assertEqual(receipt.hot_budget_exhausted, 0)
                self.assertLessEqual(receipt.resident_bytes + receipt.inflight_bytes, cap)
                for key in gate_b:
                    self.assertEqual(payload[key], paths[key].read_bytes())
                    self.assertEqual(receipt.digests[key].hex(), digests[key])

    def test_hot_preempts_heavy_cold_backlog_and_discards_stale_generation(self):
        cold_keys = [f"cold/bg_{i:02d}.dds" for i in range(40)]
        hot_keys = ["hot/terrain.map", "hot/boss.mesh"]
        blobs = {k: _make_asset_bytes(k, 1024) for k in cold_keys + hot_keys}
        read_order: list[str] = []

        def reader(key: str) -> bytes:
            read_order.append(key)
            return blobs[key]

        def locator(key: str):
            return (0, len(blobs[key]))

        with StagePrefetchScheduler(
            128 * 1024, reader=reader, locator=locator, auto_dispatch=False
        ) as sched:
            for idx, key in enumerate(cold_keys):
                self.assertTrue(sched.submit(key, AssetTier.COLD, priority_score=0.5 - idx * 0.001))

            # Same-generation HOT preemption jumps ahead of all 40 queued COLD tasks.
            self.assertTrue(sched.submit(hot_keys[0], AssetTier.HOT, priority_score=1.0))
            self.assertEqual(sched.step_once(), hot_keys[0])
            self.assertGreaterEqual(sched.queue.preemptions, 1)

            # Generation bump lazily discards all 40 stale COLD tasks without reading them.
            sched.advance_generation()
            self.assertTrue(sched.submit(hot_keys[1], AssetTier.HOT, priority_score=1.0))
            executed = sched.drain()
            self.assertEqual(executed, [hot_keys[1]])
            self.assertEqual(read_order, hot_keys)
            self.assertEqual(sched.queue.cancelled_stale_count, len(cold_keys))
            self.assertEqual(sched.resident.inflight_bytes, 0)

    def test_concurrent_worker_preemption_zero_head_of_line_blocking(self):
        blobs = {f"cold/{i}.bin": _make_asset_bytes(f"cold/{i}.bin", 1024) for i in range(16)}
        blobs["hot/entry.bin"] = _make_asset_bytes("hot/entry.bin", 1024)
        first_started = Event()
        release_first = Event()
        completed: list[str] = []

        def reader(key: str) -> bytes:
            if key == "cold/0.bin":
                first_started.set()
                release_first.wait(timeout=5.0)
            completed.append(key)
            return blobs[key]

        with StagePrefetchScheduler(
            64 * 1024, reader=reader, locator=lambda k: (0, len(blobs[k])), max_workers=1
        ) as sched:
            for i in range(16):
                sched.submit(f"cold/{i}.bin", AssetTier.COLD, priority_score=0.5 - i * 0.01)
            self.assertTrue(first_started.wait(timeout=5.0))
            sched.observe_tier({AssetTier.HOT: [("hot/entry.bin", 1.0, "entry")]})
            release_first.set()
            self.assertTrue(sched.wait_idle(timeout=5.0))
            self.assertEqual(completed, ["cold/0.bin", "hot/entry.bin"])
            self.assertEqual(sched.queue.cancelled_stale_count, 15)

    def test_warm_anti_starvation_aging_preserves_hot_strict_preemption(self):
        queue = PreemptiveTierQueue(aging_step=0.1)
        queue.push(PrefetchRequest("warm/old", AssetTier.WARM, 0.2, 1024, physical_offset=10))
        # Advance 5 rounds via HOT pops so warm/old accumulates +0.5 aging bonus (effective 0.7).
        for i in range(5):
            queue.push(PrefetchRequest(f"hot/{i}", AssetTier.HOT, 1.0, 1024))
            popped, _ = queue.pop()
            self.assertEqual(popped.key, f"hot/{i}")

        # Newer WARM has higher base score (0.5) but lower aged score than warm/old (0.7).
        queue.push(PrefetchRequest("warm/new", AssetTier.WARM, 0.5, 1024, physical_offset=0))
        # Even a low-score HOT must still strictly beat both WARM requests.
        queue.push(PrefetchRequest("hot/urgent", AssetTier.HOT, 0.01, 1024))

        order = []
        while True:
            req, _ = queue.pop()
            if req is None:
                break
            order.append(req.key)
        self.assertEqual(order, ["hot/urgent", "warm/old", "warm/new"])

    def test_pinned_hot_budget_exhausted_never_exceeds_cap_or_blacklists(self):
        blobs = {f"hot/{i}.bin": _make_asset_bytes(f"hot/{i}.bin", 4096) for i in range(3)}
        with StagePrefetchScheduler(
            8192, reader=lambda k: blobs[k], locator=lambda k: (0, 4096), auto_dispatch=False
        ) as sched:
            self.assertTrue(sched.submit("hot/0.bin", AssetTier.HOT, pinned=True))
            self.assertTrue(sched.submit("hot/1.bin", AssetTier.HOT, pinned=True))
            sched.drain()
            self.assertEqual(sched.resident.resident_bytes, 8192)

            # All 8 KiB is pinned HOT: hot/2.bin must be rejected with hot_budget_exhausted.
            self.assertFalse(sched.submit("hot/2.bin", AssetTier.HOT, pinned=True))
            _, receipt = sched.consume_sector("s", ["hot/0.bin", "hot/1.bin", "hot/2.bin"])
            self.assertEqual(receipt.hot_budget_exhausted, 1)
            self.assertEqual(receipt.resident_bytes + receipt.inflight_bytes, 8192)

            # Once hot/0.bin is demoted/unpinned, retrying hot/2.bin succeeds (never blacklisted).
            sched.resident.demote_keys(["hot/0.bin"], AssetTier.COLD, unpin=True)
            self.assertTrue(sched.submit("hot/2.bin", AssetTier.HOT, pinned=True))
            sched.drain()
            payload, receipt2 = sched.consume_sector("s", ["hot/1.bin", "hot/2.bin"])
            self.assertTrue(receipt2.entry_ready)
            self.assertEqual(payload["hot/2.bin"], blobs["hot/2.bin"])
            self.assertEqual(receipt2.resident_bytes, 8192)

    def test_readonly_chd_pack_integrity_and_offset_ordering(self):
        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory()))
            pack_dir, _paths, digests, gate_a, _ = _build_dual_gate_pack(root, per_asset_bytes=4096)
            idx_before = _sha_file(pack_dir / "fast_vfs_chd.idx")
            blk_before = _sha_file(pack_dir / "warmup.blk")

            cache = stack.enter_context(ResourceCache(pack_dir))
            offsets = {k: cache.index.locate(k)[1].offset for k in gate_a}
            expected_order = sorted(gate_a, key=lambda k: offsets[k])

            with StagePrefetchScheduler(
                64 * 1024, cache=cache, expected_digests=digests, auto_dispatch=False
            ) as sched:
                for key in reversed(expected_order):
                    self.assertTrue(sched.submit(key, AssetTier.HOT, priority_score=1.0))
                self.assertEqual(sched.drain(), expected_order)
                payload, receipt = sched.consume_sector("gate_a", gate_a, cutoff_ns=0)
                self.assertEqual(payload, {})
                self.assertEqual(receipt.ready, 0)
                self.assertFalse(sched.submit("missing/key.bin", AssetTier.HOT))

            # Verify CHD index and data pack remain byte-for-byte untouched.
            self.assertEqual(_sha_file(pack_dir / "fast_vfs_chd.idx"), idx_before)
            self.assertEqual(_sha_file(pack_dir / "warmup.blk"), blk_before)

    def test_digest_mismatch_raises_and_releases_inflight_budget(self):
        blobs = {"bad.bin": b"tampered-payload"}
        with StagePrefetchScheduler(
            4096,
            reader=lambda k: blobs[k],
            locator=lambda k: (0, len(blobs[k])),
            expected_digests={"bad.bin": "0" * 64},
            auto_dispatch=False,
        ) as sched:
            self.assertTrue(sched.submit("bad.bin", AssetTier.HOT))
            self.assertEqual(sched.resident.inflight_bytes, len(blobs["bad.bin"]))
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                sched.step_once()
            self.assertEqual(sched.resident.inflight_bytes, 0)
            self.assertEqual(sched.resident.resident_bytes, 0)

    def test_tiered_cache_lru_evicts_cold_before_warm_and_touches_mru(self):
        cache = TieredResidentCache(hard_memory_cap_bytes=3072)
        for name, tier in (("c1", AssetTier.COLD), ("c2", AssetTier.COLD), ("w1", AssetTier.WARM)):
            self.assertTrue(cache.reserve_inflight(name, 1024))
            cache.commit_inflight(name, _entry(name, 1024, tier))
        # Touch c1 so c2 becomes the LRU cold item.
        self.assertIsNotNone(cache.get("c1", touch=True))
        freed = cache.evict_for_budget(1024, allow_tiers=(AssetTier.COLD, AssetTier.WARM))
        self.assertEqual(freed, 1024)
        self.assertFalse(cache.contains("c2"))
        self.assertTrue(cache.contains("c1"))
        self.assertTrue(cache.contains("w1"))

    def test_concurrent_inflight_gate_switch_32kib_reaches_100_percent(self):
        gate_a = [f"gate_a/asset_{i}.mesh" for i in range(2)]
        gate_b = [f"gate_b/asset_{i}.mesh" for i in range(8)]
        blobs = {k: _make_asset_bytes(k, 4096) for k in gate_a + gate_b}
        digests = {k: sha256(v).hexdigest() for k, v in blobs.items()}
        cap = 32 * 1024
        started_a = {k: Event() for k in gate_a}
        release_a = Event()

        def reader(key: str) -> bytes:
            if key in started_a:
                started_a[key].set()
                release_a.wait(timeout=5.0)
            return blobs[key]

        with StagePrefetchScheduler(
            cap, reader=reader, locator=lambda k: (0, len(blobs[k])), expected_digests=digests, max_workers=2
        ) as sched:
            sched.observe_tier({AssetTier.HOT: [(k, 1.0 - i * 0.05, "gate_a") for i, k in enumerate(gate_a)]})
            for ev in started_a.values():
                self.assertTrue(ev.wait(timeout=5.0))
            admitted = sched.observe_tier({AssetTier.HOT: [(k, 1.0 - i * 0.05, "gate_b") for i, k in enumerate(gate_b)]})
            self.assertTrue(all(admitted[k] for k in gate_b))
            self.assertLessEqual(sched.resident.resident_bytes + sched.resident.inflight_bytes, cap)
            release_a.set()
            self.assertTrue(sched.wait_idle(timeout=5.0))

            payload, receipt = sched.consume_sector("gate_b", gate_b, terrain_key=gate_b[0])
            self.assertEqual(receipt.hit_rate, 1.0)
            self.assertEqual(receipt.ready, 8)
            self.assertEqual(receipt.hot_budget_exhausted, 0)
            self.assertLessEqual(receipt.resident_bytes + receipt.inflight_bytes, cap)
            for key in gate_b:
                self.assertEqual(payload[key], blobs[key])
            for key in gate_a:
                entry = sched.resident.get(key, touch=False)
                self.assertTrue(entry is None or (entry.tier != AssetTier.HOT and not entry.pinned))

    def test_rapid_triple_gate_switch_preserves_cap_and_latest_gate(self):
        gates = {g: [f"{g}/asset_{i}.mesh" for i in range(8)] for g in ("gate_a", "gate_b", "gate_c")}
        blobs = {k: _make_asset_bytes(k, 4096) for keys in gates.values() for k in keys}
        cap, peak = 32 * 1024, [0]
        first_a, first_b, release_a, release_b = Event(), Event(), Event(), Event()
        sched_ref: list[StagePrefetchScheduler] = []

        def sample(sched: StagePrefetchScheduler) -> None:
            with sched._lock:
                peak[0] = max(peak[0], sched.resident.resident_bytes + sched.resident.inflight_bytes)

        def reader(key: str) -> bytes:
            if sched_ref:
                sample(sched_ref[0])
            if key.startswith("gate_a/"):
                first_a.set()
                release_a.wait(timeout=5.0)
            elif key.startswith("gate_b/"):
                first_b.set()
                release_b.wait(timeout=5.0)
            return blobs[key]

        with StagePrefetchScheduler(cap, reader=reader, locator=lambda k: (0, len(blobs[k])), max_workers=2) as sched:
            sched_ref.append(sched)
            sched.observe_tier({AssetTier.HOT: _hot_tier(gates["gate_a"], "gate_a")})
            self.assertTrue(first_a.wait(timeout=5.0))
            sched.observe_tier({AssetTier.HOT: _hot_tier(gates["gate_b"], "gate_b")})
            sample(sched)
            release_a.set()
            self.assertTrue(first_b.wait(timeout=5.0))
            sched.observe_tier({AssetTier.HOT: _hot_tier(gates["gate_c"], "gate_c")})
            sample(sched)
            release_b.set()
            self.assertTrue(sched.wait_idle(timeout=5.0))
            sample(sched)

            payload, receipt = sched.consume_sector("gate_c", gates["gate_c"], terrain_key=gates["gate_c"][0])
            self.assertLessEqual(peak[0], cap)
            self.assertGreaterEqual(receipt.hit_rate, 0.99)
            self.assertEqual((receipt.ready, receipt.hot_budget_exhausted), (8, 0))
            self.assertGreaterEqual(sched.gate_generation, 3)
            for key in gates["gate_c"]:
                self.assertEqual(payload[key], blobs[key])
            for key in gates["gate_a"] + gates["gate_b"]:
                entry = sched.resident.get(key, touch=False)
                self.assertTrue(entry is None or (entry.tier != AssetTier.HOT and not entry.pinned))

    def test_genuine_hot_budget_exhausted_when_current_gate_exceeds_cap(self):
        gate_a = [f"gate_a/asset_{i}.mesh" for i in range(2)]
        gate_b = [f"gate_b/asset_{i}.mesh" for i in range(9)]
        blobs = {k: _make_asset_bytes(k, 4096) for k in gate_a + gate_b}
        cap = 32 * 1024
        started_a = {k: Event() for k in gate_a}
        release_a = Event()

        def reader(key: str) -> bytes:
            if key in started_a:
                started_a[key].set()
                release_a.wait(timeout=5.0)
            return blobs[key]

        with StagePrefetchScheduler(
            cap, reader=reader, locator=lambda k: (0, len(blobs[k])), max_workers=2
        ) as sched:
            sched.observe_tier({AssetTier.HOT: [(k, 1.0 - i * 0.05, "gate_a") for i, k in enumerate(gate_a)]})
            for ev in started_a.values():
                self.assertTrue(ev.wait(timeout=5.0))
            admitted = sched.observe_tier({AssetTier.HOT: [(k, 1.0 - i * 0.05, "gate_b") for i, k in enumerate(gate_b)]})
            self.assertTrue(all(admitted[k] for k in gate_b[:8]))
            self.assertFalse(admitted[gate_b[8]])
            release_a.set()
            self.assertTrue(sched.wait_idle(timeout=5.0))
            _, receipt = sched.consume_sector("gate_b", gate_b[:8], terrain_key=gate_b[0])
            self.assertEqual(receipt.hit_rate, 1.0)
            self.assertEqual(receipt.hot_budget_exhausted, 1)
            self.assertLessEqual(receipt.resident_bytes + receipt.inflight_bytes, cap)


def _hot_tier(keys: list[str], sector: str) -> list[tuple[str, float, str]]:
    return [(k, 1.0 - idx * 0.05, sector) for idx, k in enumerate(keys)]


def _entry(name: str, size: int, tier: AssetTier):
    raw = _make_asset_bytes(name, size)
    return ResidentEntry(raw, sha256(raw).digest(), size, tier, False, 1)


if __name__ == "__main__":
    unittest.main()
