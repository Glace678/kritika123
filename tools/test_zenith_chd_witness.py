# 【模块职责】自建小集合核验每个资源键及冲突标志，拒绝用错误域、错误档案、残缺索引或重复进程对账。
# 【上游入口与下游输出】在私有临时目录创建自编 JSONL 和生产索引；不打开原始资源，不向网络请求数据。
# 【线程模型与不变量】每项独立重建。诊断拒绝与成功情况必须同时覆盖，超时和内容可用性不在这里证明。
# 【安全修改指南（供人类与轻量 AI 阅读）】更新索引时保留不相干资源、同名异偏移以及相同键重复三类负对照。
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kritika_client_toolkit.fast_streaming.chd_catalog import catalog
from kritika_client_toolkit.fast_streaming.chd_hash import crc32c_python
from kritika_client_toolkit.fast_streaming.chd_perfect_hash import BLOCKED, Index
from kritika_client_toolkit.fast_streaming.chd_witness import native_scope, private_snapshot, trace


def crc_reference(data):
    value = 0xffffffff
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0x82f63b78 if value & 1 else 0)
    return value ^ 0xffffffff


class CrcFallback(unittest.TestCase):
    def test_exact_castagnoli_word_and_tail(self):
        self.assertEqual(crc32c_python(b""), 0)
        self.assertEqual(crc32c_python(b"123456789"), 0xe3069283)
        for length in list(range(0, 40)) + [127, 128, 129, 255, 256, 257, 4093]:
            data = bytes((i * 71 + length * 19) & 255 for i in range(length))
            expected = crc_reference(data)
            self.assertEqual(crc32c_python(data), expected)
            self.assertEqual(crc32c_python(bytearray(data)), expected)
            self.assertEqual(crc32c_python(memoryview(data)), expected)
            self.assertEqual(crc32c_python(list(data)), expected)


class Domain(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.index = self.root / "index"
        self.inventory = self.root / "names.jsonl"
        self.data = [dict(pair="scene", path=f"scene/mesh{i}", offset=i * 20, zsize=7, size=20)
                     for i in range(211)]
        self.data.append(dict(self.data[0], offset=7850, path="SCENE/MESH0"))
        self.store()
        catalog(self.inventory, self.index)

    def store(self):
        with self.inventory.open("w", encoding="utf-8") as output:
            for entry in self.data:
                output.write(json.dumps(entry) + "\n")

    def rehearse(self):
        # 本项只校验域与记录，脚本本身仅用作普通文件指纹，不启动任何程序。
        before = private_snapshot(self.inventory, self.index, Path(__file__))
        return trace(self.inventory, self.index, before)

    def test_domain_and_conflict(self):
        result = self.rehearse()
        self.assertEqual(result["unique_keys"], 211)
        self.assertEqual(result["conflicts"], 1)
        self.assertEqual(result["table_slots"], 211)
        self.assertEqual(result["image_size"], 211)
        with Index(self.index / "fast_vfs_chd.idx") as view:
            self.assertEqual(view.locate("scene/mesh0")[1], BLOCKED)
            with self.assertRaises(ValueError):
                view.fetch("scene/mesh0", b"")

    def test_wrong_target(self):
        self.data[19]["offset"] += 10
        self.store()
        with self.assertRaisesRegex(ValueError, "CHD proof"):
            self.rehearse()

    def test_wrong_archive_name(self):
        (self.index / "archives.json").write_text('{"other":0}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "archive numbering"):
            self.rehearse()

    def test_wrong_quantity(self):
        report = self.index / "proof.json"
        obj = json.loads(report.read_bytes())
        obj["table_slots"] += 1
        report.write_text(json.dumps(obj), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "claimed proof"):
            self.rehearse()

    def test_incomplete_and_repeated(self):
        path = self.index / "keys.txt"
        lines = path.read_bytes().splitlines(keepends=True)
        for data in (lines[:-1], lines + lines[-1:], [lines[1]] + lines[1:]):
            path.write_bytes(b"".join(data))
            with self.assertRaisesRegex(ValueError, "key"):
                self.rehearse()

    def test_truncated_and_damaged(self):
        path = self.index / "fast_vfs_chd.idx"
        data = path.read_bytes()
        for partial in (data[:30], data[:-1], data[:-1] + bytes([data[-1] ^ 1])):
            path.write_bytes(partial)
            with self.assertRaises(ValueError):
                self.rehearse()

    def test_reused_process_or_false_readability(self):
        domain = self.rehearse()
        samples = [dict(slots=211, conflicts=1, readable=0, batch=1024,
                        blocks=1024, pid=pid, digest=33) for pid in (1, 2, 1)]
        with self.assertRaisesRegex(ValueError, "reused"):
            native_scope(dict(runs=samples), domain)
        samples[2].update(pid=3, readable=210)
        with self.assertRaisesRegex(ValueError, "trust flags"):
            native_scope(dict(runs=samples), domain)


if __name__ == "__main__":
    unittest.main()
