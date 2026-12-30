# 【模块职责】在全新的 SQLite 夹具上检验出生扇区切分、条件数组和损坏恢复。
# 【上游入口与下游输出】直接调用离线预热器的生成、校验、查段入口；不接受外部数据库路径。
# 【线程模型与不变量】每次创建空目录，原始夹具不覆盖。拒绝未知表、损坏行、有活动日志的源与非法虚拟路径。
# 【安全修改指南（供人类与轻量 AI 阅读）】先运行本文件，再在私有副本上全量编译并单独 verify。不得以夹具测量替代客户端观察。

import json
import os
import sqlite3
from struct import pack
import tempfile
import unittest
from unittest.mock import patch
from contextlib import closing
from pathlib import Path

from zenith_preload import HEAD, READY, TAIL, compile_layers, resolve_sector, verify_layers
from zenith_preload_graph import graph_bytes, resource_key
from zenith_preload_sdb import EMPTY, Quest, Sector, decode_stage, encode_stage, joined, split_by_entry
from zenith_preload_sdb import Reader, stage_hash, write_string
from zenith_preload_store import CLASSES, COLUMNS, IDLE, INDEX, PRELOAD, STAGES, add, fresh, sha


def slots(*values):
    return (values,) + EMPTY[1:]


def example():
    modes = ("CHALLENGE", "MASTER")
    conditional = Quest("bonus", modes, slots("/optional.m"))
    head = Sector("spawn", slots("/Hero.m", ""), (conditional,))
    boss = Sector("boss", slots("/hero.m", "/not_there.m ", "/B.m", "//absolute"), ())
    return boss, head


def tiny_stage(path, key, name):
    data = bytearray()
    for value in ("STAGE", name, "", "", "", ""):
        write_string(data, value)
    data.extend(bytes(52))
    write_string(data, "spawn")
    with closing(sqlite3.connect(path)) as db:
        db.execute(f"CREATE TABLE {INDEX} {COLUMNS}")
        db.execute(f"INSERT INTO {INDEX} VALUES (?,?)", (key, data))
        db.commit()


class BinaryTests(unittest.TestCase):
    def test_split(self):
        original = example()
        now, then = split_by_entry(original, "spawn")
        self.assertEqual(now[0], original[0].empty())
        self.assertEqual(now[1].quests[0].modes, ("CHALLENGE", "MASTER"))
        self.assertEqual(then[1].quests[0].slots, EMPTY)
        self.assertEqual(joined(now, then, "spawn"), original)
        with self.assertRaises(ValueError):
            joined(now, original, "spawn")
        with self.assertRaises(ValueError):
            joined(now, then[::-1], "spawn")
        with self.assertRaises(ValueError):
            split_by_entry(original, "missing")

    def test_invalid_payload(self):
        data = encode_stage(example())
        copies = [data[:-1], data + b"\0", data[:-1] + b"!", b"\xff" * 8]
        copies.append(data[:8] + b"\0\0" + data[10:])
        copies.append(encode_stage([example()[0]] * 2))
        for blob in copies:
            with self.assertRaises(ValueError):
                decode_stage(blob)

    def test_string_wire_boundaries(self):
        for value in ("", "Folder\\显卡", "🌌" * 257, "a" * 4095):
            original = value.encode("utf-16le") + b"\0\0"
            target = bytearray()
            for _ in range(2):
                write_string(target, value)
            wire = pack("<I", len(original) // 2) + original
            self.assertEqual(target, wire * 2)
            reader = Reader(bytes(target))
            self.assertEqual((reader.string(), reader.string()), (value, value))
        for invalid in ("a" * 4096, "a\0b"):
            with self.assertRaises(ValueError):
                write_string(bytearray(), invalid)
        for invalid in (b"\1", pack("<I", 0), pack("<I", 1) + b"a\0", pack("<I", 2) + bytes(4)):
            with self.assertRaises(ValueError):
                Reader(invalid).string()

    def test_direct_edges(self):
        sizes = {"hero.m": 25, "optional.m": 2, "b.m": 16}
        graph = graph_bytes(example(), "spawn", sizes)
        self.assertEqual(graph["entry_known_and_unknown"]["bytes"], 27)
        self.assertEqual(graph["deferred_only_known_and_unknown"]["bytes"], 16)
        self.assertEqual(graph["deferred_only_known_and_unknown"]["unresolved"], 1)
        self.assertEqual(graph["direct_path_totals"]["invalid"], 1)
        self.assertEqual(graph["direct_path_totals"]["blank"], 1)
        for path in ("//x", "A/../b", "C:/local", "X\0"):
            with self.assertRaises(ValueError):
                resource_key(path)


class StoreTests(unittest.TestCase):
    def setUp(self):
        where = tempfile.TemporaryDirectory()
        self.addCleanup(where.cleanup)
        folder = Path(where.name)
        self.src = folder / "source.db"
        self.idx = folder / "stage.db"
        self.out = folder / "pair"
        self.key = stage_hash("教学区")
        self.args = (self.src, self.idx, self.out)
        tiny_stage(self.idx, self.key, "教学区")
        with fresh(self.src, PRELOAD) as db:
            add(db, STAGES, self.key, encode_stage(example()))
            add(db, IDLE, -1, b"idle-opaque")
            add(db, CLASSES, -2, bytes(1024))

    def test_read_and_restore(self):
        before = sha(self.src)
        report = compile_layers(*self.args)
        self.assertEqual(verify_layers(*self.args), report)
        self.assertEqual(report["stages"][0]["entry_index"], 1)
        for section in example():
            self.assertEqual(resolve_sector(self.out, "教学区", section.name), section)
        with self.assertRaises(ValueError):
            resolve_sector(self.out, "教学区", "missing")
        with self.assertRaises(FileExistsError):
            compile_layers(*self.args)
        self.assertEqual(before, sha(self.src))

    def test_wrong_start_identity(self):
        with closing(sqlite3.connect(self.idx)) as db:
            db.execute(f"UPDATE {INDEX} SET Hash=0")
            db.commit()
        with self.assertRaises(ValueError):
            compile_layers(*self.args)
        self.assertFalse((self.out / READY).exists())

    def test_later_changed(self):
        compile_layers(*self.args)
        with closing(sqlite3.connect(self.out / TAIL)) as db:
            db.execute(f"UPDATE {STAGES} SET SerializedBinary=?", (encode_stage(example()),))
            db.commit()
        with self.assertRaises(ValueError):
            resolve_sector(self.out, "教学区", "boss")
        with self.assertRaises(ValueError):
            verify_layers(*self.args)

    def test_bad_schema(self):
        with closing(sqlite3.connect(self.src)) as db:
            db.execute("CREATE TABLE Another (X INTEGER)")
            db.commit()
        with self.assertRaises(ValueError):
            compile_layers(*self.args)
        self.assertFalse((self.out / READY).exists())

    def test_offline_only(self):
        self.src.with_suffix(".db-wal").touch()
        with self.assertRaises(ValueError):
            compile_layers(*self.args)
        self.assertFalse((self.out / HEAD).exists())

    def test_readiness_is_published_only_after_serialization(self):
        def interrupted_encoder(*args, **kwargs):
            yield '{"incomplete":'
            raise OSError("owned manifest serialization interrupted")

        with patch.object(json.JSONEncoder, "iterencode", interrupted_encoder):
            with self.assertRaisesRegex(OSError, "owned manifest serialization interrupted"):
                compile_layers(*self.args)
        self.assertTrue((self.out / HEAD).is_file())
        self.assertTrue((self.out / TAIL).is_file())
        self.assertFalse((self.out / READY).exists(), "broken readiness marker was published")

    def test_manifest_bytes_match_original_text_output(self):
        report = compile_layers(*self.args)
        text = json.dumps(report, indent=2, ensure_ascii=False)
        self.assertEqual((self.out / READY).read_bytes(), text.replace("\n", os.linesep).encode("utf-8"))
        self.assertEqual(verify_layers(*self.args), report)

    def test_wrong_binding(self):
        compile_layers(*self.args)
        path = self.out / READY
        report = json.loads(path.read_bytes())
        report["inputs"]["source"] = "0" * 64
        path.write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaises(ValueError):
            verify_layers(*self.args)


if __name__ == "__main__":
    unittest.main()
