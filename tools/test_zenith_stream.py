# 【模块职责】从实际生产入口核对映射、反向带宽重排、压缩往返和拒绝不可信内容。
# 【上游入口与下游输出】小样本在全新临时目录中构建，覆盖孤点、环、重复别名、坏索引和损坏数据。
# 【线程模型与不变量】不读取真实游戏文件；失败时不覆盖已存在缓存。LZ4 原生测试需 Linux 系统库。
# 【安全修改指南（供人类与轻量 AI 阅读）】以静态已知哈希和原始字节核对，不允许把目录定位成功等同于载荷可用。
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kritika_client_toolkit.fast_streaming.chd_blocks import compress, decompress
from kritika_client_toolkit.fast_streaming.chd_hash import canonical, crc32c, xxh64
from kritika_client_toolkit.fast_streaming.chd_pack import ResourceCache, adjacency, bandwidth, rcm, stage_pack
from kritika_client_toolkit.fast_streaming.chd_perfect_hash import BLOCKED, INDEX_ONLY, Index, Record, build


class WarmupTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.pack = self.root / "compiled"
        self.keys = ("a.dds", "b.mesh", "c.modelinfo", "d.dds", "e.exportedmap")
        self.links = {"e.exportedmap": {"b.mesh", "a.dds"}, "b.mesh": {"c.modelinfo", "a.dds"}}
        self.files = {}
        for i, key in enumerate(self.keys):
            path = self.root / key
            path.write_bytes(bytes([65 + i]) * (8192 + i))
            self.files[key] = path

    def test_vectors(self):
        self.assertEqual(xxh64(b""), 0xEF46DB3751D8E999)
        self.assertEqual(xxh64(b"abc"), 0x44BC2CF5AD770999)
        self.assertEqual(crc32c(b"123456789"), 0xE3069283)
        self.assertEqual(canonical("ROOT\\AbC.dds"), "root/abc.dds")
        for illegal in ("../b", "c:/a", "a//b", "/b", "b.", "b\0a"):
            with self.assertRaises(ValueError):
                canonical(illegal)

    def test_cyclic_graph_and_isolate(self):
        edges = adjacency(self.keys, self.links)
        order = list(rcm(edges))
        self.assertCountEqual(order, self.keys)
        self.assertLess(bandwidth(edges, order), bandwidth(edges, sorted(self.keys)))
        self.assertEqual(order, list(rcm(adjacency(tuple(reversed(self.keys)), self.links))))
        with self.assertRaises(ValueError):
            adjacency(["A.dds", "a.dds"], self.links)

    def verify_roundtrip(self, mode):
        report = stage_pack(self.files, self.links, self.pack, mode)
        self.assertEqual(report["verified"], len(self.keys))
        self.assertEqual(report["collisions"], 0)
        self.assertEqual(report["image_size"], len(self.keys))
        self.assertEqual(report["table_slots"], len(self.keys))
        self.assertEqual(report["edges"], 4)
        with ResourceCache(self.pack) as runtime:
            for name, source in self.files.items():
                self.assertEqual(runtime.read(name.upper()), source.read_bytes())
                self.assertEqual(runtime.index.locate(name)[1].offset % 4096, 0)
            with self.assertRaises(KeyError):
                runtime.read("not-a-key.dds")
        return report

    def test_stored(self):
        report = self.verify_roundtrip("stored")
        self.assertEqual(report["lz4_blocks"], 0)
        with self.assertRaises(ValueError):
            stage_pack(self.files, self.links, self.pack, "stored")

    @unittest.skipUnless(sys.platform == "linux", "Requires the system LZ4-HC codec")
    def test_lz4(self):
        report = self.verify_roundtrip("lz4")
        self.assertEqual(report["lz4_blocks"], len(self.keys))
        block = compress(b"X" * 1024)
        with self.assertRaises(ValueError):
            decompress(block[:-2], 1024)
        with self.assertRaises(ValueError):
            decompress(block, 1025)

    def test_corrupt_payload(self):
        self.verify_roundtrip("stored")
        path = self.pack / "warmup.blk"
        key = (self.pack / "keys.txt").read_text("utf-8").splitlines()[0]
        with path.open("r+b") as fd:
            fd.write(b"\0")
        with ResourceCache(self.pack) as runtime:
            with self.assertRaisesRegex(ValueError, "integrity"):
                runtime.read(key)
        path.write_bytes(b"x")
        with ResourceCache(self.pack) as runtime:
            with self.assertRaisesRegex(ValueError, "range"):
                runtime.read(key)

    def test_invalid_index(self):
        self.verify_roundtrip("stored")
        path = self.pack / "fast_vfs_chd.idx"
        data = bytearray(path.read_bytes())
        data[-1] ^= 1
        path.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "digest"):
            ResourceCache(self.pack)
        path.write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "size"):
            ResourceCache(self.pack)

    def test_unverified(self):
        record = Record(0, 1, 1, 0, INDEX_ONLY, 0, 0)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            build([("A", record), ("a", BLOCKED)], 1, self.pack)
        build([("duplicate", BLOCKED), ("location", record)], 1, self.pack)
        with Index(self.pack) as idx:
            for key in ("duplicate", "location"):
                with self.assertRaisesRegex(ValueError, "trusted payload"):
                    idx.fetch(key, b"x")

    def test_no_partial_output(self):
        self.files[self.keys[-1]].write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "source size"):
            stage_pack(self.files, self.links, self.pack, "stored")
        self.assertFalse(self.pack.exists())


if __name__ == "__main__":
    unittest.main()
