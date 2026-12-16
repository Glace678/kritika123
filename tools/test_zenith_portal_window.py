# 【模块职责】用实际 CHD 文件核查双向口、有限容量、旧计划失效和真实到达截止时间。
# 【上游入口与下游输出】只在临时目录写入几份人工字节；真实构建和读取缓存，逐字节检查交付。
# 【线程模型与不变量】不依赖线程调度速度；过期与成功用事件边界而非几毫秒的偶然时延区分。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改预读后必须验证错误摘要、延后才读完以及零预算保护。

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Event
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from zenith_portal_book import Need, endpoints, read_table
from zenith_portal_chain import Door
from zenith_portal_window import Window, catalog
from zenith_portal_trace import Player, proof

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from kritika_client_toolkit.fast_streaming.chd_pack import ResourceCache, stage_pack
finally:
    sys.path.pop(0)


class WindowTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        names = {"a.exportedmap", "b.exportedmap", "b.modelinfo", "other.anim"}
        self.sources = {key: self.root / key for key in names}
        for key, path in self.sources.items():
            path.write_bytes(key.encode() * 128)
        destination = self.root / "pack"
        stage_pack(self.sources, {}, destination, "lz4")
        self.cache = stack.enter_context(ResourceCache(destination))
        self.doors = [Door("e", "B", "in", 11, 1), Door("w", "A", "in", -28, 0)]
        self.needs = {"A": Need("a.exportedmap", frozenset({"a.exportedmap"}), 0),
                      "B": Need("b.exportedmap", frozenset({"b.exportedmap", "b.modelinfo"}), 0)}

    def window(self, cap=65536):
        return Window(self.cache, catalog(self.sources), self.needs, self.doors, cap)

    def test_read_only_and_coalesced(self):
        with self.window() as w:
            w.observe((1, 1), 0.9, {})
            w.observe((2, 1), 0.9, {})
            self.assertEqual(len(w.jobs), 3)
            for job in w.jobs.values():
                job.result()
            payload, row = w.consume("e", "B", "in")
            self.assertTrue(row["entry_ready"])
            self.assertEqual(set(payload), self.needs["B"].keys)
            for key in payload:
                self.assertEqual(payload[key], self.sources[key].read_bytes())
            check = sha256()
            for name, data in sorted(payload.items()):
                check.update(sha256(name.encode("utf-8")).digest())
                check.update(sha256(data).digest())
            self.assertEqual(proof(w.digests), check.hexdigest())
            with self.assertRaises(ValueError):
                w.observe((1, 1), 0, {})
            with self.assertRaises(ValueError):
                w.consume("e", "B", "in")

    def test_do_not_retroactively_credit(self):
        with self.window() as w:
            w.observe((1, 1), 0.9, {})
            for job in w.jobs.values():
                job.result()
            payload, result = w.consume("e", "B", "in", cutoff_ns=0)
            self.assertEqual(payload, {})
            self.assertEqual(w.digests, {})
            self.assertEqual(result["ready"], 0)
            self.assertFalse(result["terrain_ready"])

    def test_nearest_first(self):
        cap = self.sources["b.exportedmap"].stat().st_size
        with self.window(cap) as w:
            w.observe((10, 1), 0.75, {})
            self.assertEqual(list(w.jobs), ["b.exportedmap"])
            w.jobs["b.exportedmap"].result()
            _, result = w.consume("e", "B", "in")
            self.assertTrue(result["terrain_ready"])
            self.assertFalse(result["entry_ready"])
            self.assertEqual(result["held_bytes"], cap)
            self.assertEqual(result["admission_failures"]["over_budget"], 2)

    def test_no_implicit_access_or_unknown_target(self):
        with self.window() as w:
            w.observe((55, 11), 1, {})
            self.assertEqual(len(w.jobs), 0)
            with self.assertRaises(ValueError):
                w.consume("e", "A", "in")
            _, row = w.consume("e", "B", "in")
            self.assertFalse(row["entry_ready"])
        with self.assertRaises(ValueError):
            self.window(0)

    def test_source_changed(self):
        path = self.sources["a.exportedmap"]
        path.write_bytes(b"x" * path.stat().st_size)
        with self.assertRaises(ValueError):
            with self.window() as w:
                w.observe((-28, 0), 0.3, {})
                w.jobs["a.exportedmap"].result()

    def test_changed_size_after_open(self):
        with self.assertRaises(ValueError):
            with self.window() as w:
                self.sources["a.exportedmap"].write_bytes(b"longer than before" * 2000)
                w.observe((-28, 0), 0.3, {})
                w.jobs["a.exportedmap"].result()

    def test_changed_bytes_after_open(self):
        with self.assertRaises(ValueError):
            with self.window() as w:
                path = self.sources["a.exportedmap"]
                replacement = self.root / "next-version.bin"
                replacement.write_bytes(b"q" * path.stat().st_size)
                replacement.replace(path)
                w.observe((-28, 0), 0.3, {})
                w.jobs["a.exportedmap"].result()

    def test_unresolved_is_not_a_full_hit(self):
        self.needs["A"] = Need("a.exportedmap", frozenset({"a.exportedmap"}), 1)
        with self.window() as w:
            w.observe((-28, 0), 0.8, {})
            w.jobs["a.exportedmap"].result()
            _, row = w.consume("w", "A", "in")
            self.assertTrue(row["declared_keys_ready"])
            self.assertFalse(row["entry_ready"])
            self.assertEqual(row["unresolved"], 1)

    def test_coalesce_missing_aliases_without_inventing_data(self):
        self.doors.append(Door("ew", "B", "other", -10, 1))
        del self.sources["b.modelinfo"]
        with self.window() as w:
            for _ in range(10):
                w.observe((-10, 1), 1, {})
            w.jobs["b.exportedmap"].result()
            _, row = w.consume("ew", "B", "other")
            self.assertEqual(row["admission_failures"], {"not_in_cache": 1})
            self.assertTrue(row["terrain_ready"])
            self.assertFalse(row["declared_keys_ready"])
            self.assertFalse(row["entry_ready"])

    def test_individual_cutoffs_and_publication(self):
        with self.window() as w:
            w.observe((1, 1), 0.1, {})
            for job in w.jobs.values():
                job.result()
            times = {key: w.publications[key][1] for key in self.needs["B"].keys}
            contents, data = w.consume("e", "B", "in", min(times.values()))
            due = {k for k, t in times.items() if t == min(times.values())}
            self.assertEqual(set(contents), due)
            self.assertEqual(set(w.digests), due)
            self.assertEqual(data["ready"], len(due))

    def test_deadline_requires_open(self):
        player = Player(None, self.cache, self.sources, 8)
        self.addCleanup(player.release)
        with self.assertRaises(ValueError):
            player.accept(dict(kind="observe", ms=2000, hp_fraction=1, x=3, z=8))
        with self.assertRaises(ValueError):
            player.accept(dict(kind="grant", ms=1))
        with self.assertRaises(ValueError):
            player.accept(dict(kind="new_session"))

    def test_pool_is_borrowed_and_reads_are_grouped(self):
        origins = catalog(self.sources)
        with ThreadPoolExecutor(max_workers=2) as pool:
            for _ in range(3):
                with Window(self.cache, origins, self.needs, self.doors, 65536, pool) as w:
                    for i in range(10):
                        w.observe((1, i), 0.2, {})
                    self.assertEqual(len(w.jobs), 3)
                    self.assertEqual(len(w.workers), 2)
                    for job in w.jobs.values():
                        job.result()
                    self.assertTrue(w.consume("e", "B", "in")[1]["entry_ready"])
            self.assertEqual(pool.submit(len, self.sources).result(), 4)

    def test_crossing_is_not_a_barrier(self):
        # 读取器一定排在显式阻塞事件之后。consume 不应等待读取或将尚未送达的一片计入。
        release = Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            guard = pool.submit(release.wait, 4)
            with Window(self.cache, catalog(self.sources), self.needs, self.doors, 65536, pool) as w:
                try:
                    w.observe((1, 1), 0.9, {})
                    payload, row = w.consume("e", "B", "in")
                    self.assertFalse(guard.done())
                    self.assertFalse(payload)
                    self.assertEqual(row["ready"], 0)
                finally:
                    release.set()
            self.assertTrue(guard.result())

    def test_cross_check_table(self):
        pairs = [["a", "w", "b", "e", 3, 4], ["b", "e", "a", "w", 8, 1]]
        row = dict(routes=pairs, endpoints=2, excluded={}, sha256="Q")
        source = dict(scope="native-door-pair-suggestion-v1", handoff_sha256="H", stages={"map": row})
        target = self.root / "index.json"
        target.write_text(json.dumps(source), encoding="utf-8")
        digest = sha256(target.read_bytes()).hexdigest()
        stages = {"map": dict(sha256="Q", sectors={"a", "b"})}
        routes, misses = read_table(target, digest, "H", stages)
        self.assertEqual(misses, {})
        self.assertEqual(routes["map"]["a"][0], Door("w", "b", "e", 3, 4))
        for sha, binding in ((digest, "V"), ("bad", "H")):
            with self.assertRaises(ValueError):
                read_table(target, sha, binding, stages)
        for bad in (pairs[:1], [pairs[0], pairs[0]]):
            with self.assertRaises(ValueError):
                endpoints(dict(row, routes=bad), {"a", "b"})


if __name__ == "__main__":
    unittest.main()
