# 【模块职责】检验分片地图从归档目录、单帧解码、缓存打包至门户读取的字节一致性与拒绝路径。
# 【上游入口与下游输出】只使用本地生成的两个短样本，独立核对原始字节，不把该样本当作真实地图数量。
# 【线程模型与不变量】每个测试使用独立临时目录；两个读取者共享只读凭据与缓存，不共享解码状态。
# 【安全修改指南（供人类与轻量 AI 阅读）】在 python-zstandard 和 liblz4 就绪的环境运行，保留损坏、重名和预算反例。

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import zstandard

from zenith_map_depot import open_maps
from zenith_portal_identity import resources
from zenith_portal_window import catalog, fetch
from zenith_preload_ahead import cached_files, read_group, verified_request
from zenith_preload_cache_plan import build_cache

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kritika_client_toolkit.fast_streaming import chd_pack
from kritika_client_toolkit.fast_streaming.chd_pack import ResourceCache, stage_pack


def fingerprint(data):
    return sha256(data).hexdigest()


def record(obj):
    return json.dumps(obj, sort_keys=True).encode() + b"\n"


class TerrainQueue(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.folder = self.root / "depot"
        self.assets = self.root / "plain"
        self.output = self.root / "cache"
        self.assets.mkdir()
        self.inventory = self.root / "archive.jsonl"
        self.receipt = self.folder / "selection.jsonl"
        self.key = "maps/case/one.exportedmap"
        self.raw = bytes(range(255)) * 256
        self.packed = zstandard.ZstdCompressor(write_checksum=True).compress(self.raw)
        sha = fingerprint(self.raw)
        obj = "refs/" + sha + ".zst"
        self.path = self.folder / obj
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(self.packed)
        name = "kritika_test/resource/AppleMain/Maps/Case/One.exportedmap"
        self.row = dict(path=name, sha256=sha, roundtrip=True, size=len(self.raw))
        self.proof = dict(source=name, logical=self.key, local=obj, bytes=len(self.raw), sha256=sha,
                          stored=len(self.packed), storage_sha256=fingerprint(self.packed))
        self.inventory.write_bytes(record(self.row))
        self.receipt.write_bytes(record(self.proof))

    def load(self):
        digest = fingerprint(self.receipt.read_bytes())
        return open_maps(self.folder, digest, self.inventory, fingerprint(self.inventory.read_bytes()))

    def test_build_and_two_portal_readers(self):
        maps = self.load()
        plain = self.assets / "hud.dds"
        plain.write_bytes(b"sample")
        plan = SimpleNamespace(maps={self.key}, entry={self.key}, later={"hud.dds"})
        args = SimpleNamespace(cache=self.output, resource=self.assets, actors=None, class_xml=None, sdb=None,
                               preview_out=None, map_depot=self.folder, map_inputs=maps, build_cache="lz4")
        stats = build_cache(args, {"stage": plan}, set())
        self.assertEqual(stats["verified"], 2)
        self.assertEqual(stats["input_bytes"], len(self.raw) + 6)
        files = cached_files(self.output, self.assets, maps)
        source = catalog(files)[self.key]
        self.assertEqual(source.size, len(self.raw))
        with ResourceCache(self.output) as cache, ThreadPoolExecutor(max_workers=2) as workers:
            for data in workers.map(lambda _: files[self.key].read(), range(8)):
                self.assertEqual(data, self.raw)
            inventory = catalog(files)
            checked = read_group(workers, cache, set(files), files)
            self.assertEqual(resources(inventory), checked["ordered_sha256"])
            inventory[self.key] = replace(source, digest="1" * 64)
            self.assertNotEqual(resources(inventory), checked["ordered_sha256"])
            self.assertEqual(verified_request(cache, self.key, files)[2], fingerprint(self.raw))
            self.assertEqual(fetch(cache, self.key, source).value, self.raw)
            self.assertEqual(cache.read("hud.dds"), b"sample")
            self.path.write_bytes(self.packed[:-1])
            with self.assertRaises(ValueError):
                fetch(cache, self.key, source)

    def test_path_and_size(self):
        for patch_row in (dict(local="../other"), dict(stored=True), dict(bytes=len(self.raw) + 1),
                          dict(logical="maps/other.exportedmap"), dict(logical="maps/../bad.exportedmap"),
                          dict(logical="maps/a/.b.exportedmap"), dict(logical="maps/a/b.dds")):
            self.receipt.write_bytes(record(dict(self.proof, **patch_row)))
            with self.assertRaises(ValueError):
                self.load()

    def test_consumed_inventory_matches_original_manifest(self):
        import zenith_map_depot as depot

        original = self.inventory.read_bytes()
        alternate = original + record(dict(path="unrelated/ordinary.txt", size=1))
        actual_sha = depot.sha
        attempted = []

        def source_changes(path):
            if path != self.inventory:
                return actual_sha(path)
            if not attempted:
                expected = actual_sha(path)
                self.inventory.write_bytes(alternate)
            else:
                self.inventory.write_bytes(original)
                expected = actual_sha(path)
            attempted.append(expected)
            return expected

        try:
            with patch.object(depot, "sha", side_effect=source_changes):
                self.assertRaisesRegex(ValueError, "map inventory changed", self.load)
        finally:
            self.inventory.write_bytes(original)
        self.assertEqual(set(self.load()), {self.key})

    def test_manifest_identity(self):
        digest = fingerprint(self.receipt.read_bytes())
        with self.assertRaises(ValueError):
            open_maps(self.folder, "0" * 64, self.inventory, fingerprint(self.inventory.read_bytes()))
        with self.assertRaises(ValueError):
            open_maps(self.folder, digest, self.inventory, "0" * 64)
        for delta in (dict(roundtrip=False), dict(sha256="f" * 64), dict(size=True)):
            self.inventory.write_bytes(record(dict(self.row, **delta)))
            with self.assertRaises(ValueError):
                self.load()

    def test_ambiguous_records(self):
        self.inventory.write_bytes(2 * record(self.row))
        with self.assertRaises(ValueError):
            self.load()
        self.inventory.write_bytes(record(self.row))
        cases = [2 * record(self.proof), b'{"bytes":1,' + record(self.proof)[1:]]
        for line in cases:
            self.receipt.write_bytes(line)
            with self.assertRaises(ValueError):
                self.load()

    def test_independent_frames_only(self):
        source = self.load()[self.key]
        no_checksum = zstandard.ZstdCompressor(write_checksum=False).compress(self.raw)
        no_length = zstandard.ZstdCompressor(write_checksum=True, write_content_size=False).compress(self.raw)
        last = self.packed[-1] ^ 1
        for data in [no_checksum, no_length, self.packed * 2, self.packed[:-1], self.packed[:-1] + bytes([last])]:
            self.path.write_bytes(data)
            changed = replace(source, stored=len(data), stored_hash=fingerprint(data))
            with self.assertRaises(ValueError):
                changed.read()

    def test_source_integrity(self):
        source = self.load()[self.key]
        for delta in (dict(decoded=1), dict(decoded=(64 << 20) + 1), dict(stored=0),
                      dict(source_hash="0" * 64), dict(stored_hash="0" * 64)):
            with self.assertRaises(ValueError):
                stage_pack({self.key: replace(source, **delta)}, {}, self.output, "stored")
            self.assertFalse(self.output.exists())

    def test_plain_duplicate(self):
        maps = self.load()
        other = self.assets / self.key
        other.parent.mkdir(parents=True)
        other.write_bytes(self.raw)
        self.output.mkdir()
        (self.output / "keys.txt").write_text(self.key + "\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            cached_files(self.output, self.assets, maps)

    def test_budget_recheck(self):
        maps = self.load()
        reserve = 256 << 20
        count = len(chd_pack.compress(self.raw))
        plan = chd_pack.disk_budget(maps, [self.key], self.output, "lz4", block_limit=count)
        self.assertEqual((plan.slack, plan.block_bytes), (reserve, count))
        plan.check_remaining(reserve + count)
        with self.assertRaisesRegex(OSError, "storage changed"):
            plan.check_remaining(reserve + count - 1)
        self.assertFalse(self.output.exists())
        with self.assertRaisesRegex(OSError, "exceed"):
            stage_pack(maps, {}, self.output, "lz4", block_limit=count - 1)
        self.assertFalse(self.output.exists())
        receipt = stage_pack(maps, {}, self.output, "lz4", block_limit=count)
        self.assertEqual(receipt["measured_size_before_write"], count)
        self.assertEqual(receipt["block_limit_bytes"], count)
        self.assertEqual(receipt["block_bytes"], count)
        self.assertEqual((self.output / "warmup.blk").stat().st_size, count)
        with ResourceCache(self.output) as cache:
            self.assertEqual(cache.read(self.key), self.raw)

    def test_refuse_changed_bytes_of_equal_length_before_writing(self):
        path = self.assets / "first.dds"
        path.write_bytes(b"alpha")
        sources = {path.name: path}
        order = [path.name]
        plan = chd_pack.disk_budget(sources, order, self.output, "stored", block_limit=5)
        path.write_bytes(b"bravo")
        stage = self.root / "scratch"
        stage.mkdir()
        with self.assertRaisesRegex(ValueError, "source changed after cache sizing"):
            chd_pack.build_verified(sources, order, stage, "stored", plan=plan)
        self.assertEqual((stage / "warmup.blk").stat().st_size, 0)
        self.assertFalse(self.output.exists())

    def test_alignment_and_write_budget_are_not_just_payload_sizes(self):
        paths = {"a.bin": self.assets / "a.bin", "b.bin": self.assets / "b.bin"}
        for path in paths.values():
            path.write_bytes(b"x")
        page = chd_pack.ALIGN
        with self.assertRaises(OSError):
            stage_pack(paths, {}, self.output, "stored", block_limit=page)
        self.assertFalse(self.output.exists())
        report = stage_pack(paths, {}, self.output, "stored", block_limit=page + 1)
        self.assertEqual(report["block_bytes"], page + 1)
        with BytesIO() as stream:
            stream.write(b"x")
            with self.assertRaisesRegex(OSError, "configured block budget"):
                chd_pack.append_file(stream, b"y", "stored", block_limit=page)
            self.assertEqual(stream.getvalue(), b"x")

    def test_invalid_configured_budgets_fail_before_publishing(self):
        maps = self.load()
        for bad in (True, False, 0, -1, 2.5, chd_pack.MAX_PACK + 1):
            with self.assertRaises(ValueError):
                stage_pack(maps, {}, self.output, "lz4", block_limit=bad)
            self.assertFalse(self.output.exists())

    def test_preload_plan_forwards_user_ceiling(self):
        maps = self.load()
        count = len(chd_pack.compress(self.raw))
        plan = SimpleNamespace(maps={self.key}, entry={self.key}, later=set())
        args = SimpleNamespace(cache=self.output, resource=self.assets, actors=None, class_xml=None, sdb=None,
                               preview_out=None, map_depot=self.folder, map_inputs=maps, build_cache="lz4",
                               cache_block_limit=count - 1)
        with self.assertRaises(OSError):
            build_cache(args, {"stage": plan}, set())
        self.assertFalse(self.output.exists())
        args.cache_block_limit = count
        report = build_cache(args, {"stage": plan}, set())
        self.assertEqual(report["block_limit_bytes"], count)
        self.assertEqual(report["block_bytes"], count)


if __name__ == "__main__":
    unittest.main()
