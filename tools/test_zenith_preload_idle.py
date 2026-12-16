# 【模块职责】用两种独立构造的全局行验证逐位回装、地图绑定、同模型多实例及错误拒绝。
# 【上游入口与下游输出】执行 unittest；内存 SQLite 承载预热行，临时只读实例表承载两个不同的 NPC。
# 【线程模型与不变量】每个测试独享输入；按规范化虚拟路径去重，但不得丢失重复放置实例。
# 【安全修改指南（供人类与轻量 AI 阅读）】合成行不替代同版本原库全量核对和真实缓存读取。

from contextlib import closing
from pathlib import Path
from struct import pack
import sqlite3
import tempfile
import unittest

from zenith_preload_idle import classify, connect, global_assets, model, placements
from zenith_preload_schedule import capacities, route, token
from zenith_preload_sdb import EMPTY, Sector, padded, stage_hash
from zenith_preload_store import COLUMNS, IDLE, NPCS, add, sha, signature


def word(text):
    encoded = text.encode("utf-16le") + b"\0\0"
    return pack("<I", len(encoded) // 2) + encoded


def strings(items):
    return pack("<I", len(items)) + b"".join(map(word, items))


def global_list():
    return padded(pack("<I", 0) + strings(["//effect/rain", "/effect/fog"]) + bytes(12))


def location(x=2.):
    return pack("<9f", x, -0., 4., 0., 0., 3.2, 1., 1., 3.2)


def row(place, actors, x=2.):
    items = b"".join(word(name) + location(x) for name in actors)
    return word(place) + pack("<I", len(actors)) + items


def spatial(*blocks):
    return padded(pack("<I", len(blocks)) + b"".join(blocks))


def npc(name):
    return b"".join(map(word, [name, "text", "", "label", "/Model/Light.ModelInfo"]))


def insert(db, name, owner):
    db.execute("INSERT INTO NpcList VALUES(?,?)", (stage_hash(name), npc(owner)))


def maps():
    return spatial(row("/River.ExportedMap", ["LampA", "LampB", "LampB"]), row("/road.exportedmap", []))


class IdleRows(unittest.TestCase):
    def test_global_and_world_by_shape_not_order(self):
        self.assertEqual(classify(global_list())[1]["slot_counts"], [0, 2, 0, 0, 0])
        kind, payload = classify(maps())
        self.assertEqual(kind, "placements")
        self.assertEqual(payload["river.exportedmap"], {"LampA": 1, "LampB": 2})
        self.assertEqual(payload["road.exportedmap"], {})

    def test_global_file_and_event_accounting(self):
        refs = ["/fx/a.effectinfo", "FX/A.effectinfo", "//fx/b.effectinfo", "/fx/trail.effectinfo "]
        values = global_assets([[], refs, ["/model/A.anim"], ["sound/event"], []])
        self.assertEqual(values["requests"], {"fx/a.effectinfo", "model/a.anim"})
        self.assertEqual(values["duplicates"], 1)
        self.assertEqual(values["nonfile_or_unknown"], 1)
        self.assertEqual(values["invalid_path"], 2)
        self.assertEqual(values["doubled_prefixes"], 1)

    def test_invalid_float_and_tail(self):
        broken = spatial(row("/world.exportedmap", ["LampB"], float("nan")))
        for data in (broken, maps()[:-1], maps()[:-1] + b"X", bytes(1024), maps() + bytes(1024)):
            with self.assertRaises(ValueError):
                classify(data)

    def test_disallow_alias_and_wrong_suffix(self):
        block = row("/River.ExportedMap", [])
        for wrong in ("river.exportedmap", "road.xml", "/../bad.exportedmap", "/r//x.exportedmap"):
            with self.assertRaises(ValueError):
                placements(spatial(block, row(wrong, [])))

    def test_display_name_does_not_prove_identity(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE NpcList " + COLUMNS)
            insert(db, "LampB", "LampA")
            with self.assertRaises(ValueError):
                model(db, "LampB")
            with self.assertRaises(ValueError):
                model(db, "NotThere")

    def test_source_and_instance_merge(self):
        with tempfile.TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
            path = Path(directory) / "actors.db"
            with closing(sqlite3.connect(path)) as actors:
                actors.execute("CREATE TABLE NpcList " + COLUMNS)
                insert(actors, "LampA", "LampA")
                insert(actors, "LampB", "LampB")
                actors.commit()
            db.execute("CREATE TABLE IdlePreloadingList " + COLUMNS)
            add(db, IDLE, -17, maps())
            add(db, IDLE, 3, global_list())
            expected = [signature(-17, maps()), signature(3, global_list())]
            meta = {}
            models = connect(db, expected, path, sha(path), meta)
            self.assertEqual(models["river.exportedmap"], {"model/light.modelinfo": 3})
            self.assertEqual((meta["names"], meta["unique_models"], meta["instances"]), (2, 1, 3))
            with self.assertRaises(ValueError):
                connect(db, expected[::-1], path, sha(path), {})
            with self.assertRaises(ValueError):
                connect(db, expected, path, "bad", {})

    def test_entry_only_and_absent_model(self):
        keys = {"a.exportedmap", "b.exportedmap", "a.modelinfo", "b.modelinfo"}
        graph = {}
        records = {}
        for name in ("a", "b"):
            path = name + ".exportedmap"
            graph[name] = dict(map=token(path), initial={}, waves={}, absent_initial={}, absent_waves={})
            records[path] = {name + ".modelinfo": 3, "unknown.modelinfo": 1}
        sectors = [Sector("b", EMPTY, ()), Sector("a", EMPTY, ())]
        plan = route(dict(start="a", sectors=graph), sectors, capacities(dict.fromkeys(keys, 8)), (records, keys))
        self.assertEqual(plan.entry, {"a.exportedmap", "a.modelinfo"})
        self.assertEqual(plan.later, {"b.exportedmap", "b.modelinfo"})
        self.assertEqual(plan.counts["idle_unresolved"], 2)
        self.assertEqual(plan.counts["idle_instance_references"], 8)


if __name__ == "__main__":
    unittest.main()
