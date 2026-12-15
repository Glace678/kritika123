# 【模块职责】验证关卡地面索引强绑定，避免把相似文件名或二义路径当成同一幅地图。
# 【上游入口与下游输出】在临时目录编译最小的双扇区 SQLite 行与 CHD 包，对比出生区和显式选择。
# 【线程模型与不变量】所有输入为独立合成样本；负例分别改动路径、原始字节摘要、扇区、同名重复项和外部钉住值。
# 【安全修改指南（供人类与轻量 AI 阅读）】直接运行此脚本。任何正例不能代替真实关卡和原客户端回放。

import hashlib
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest

from test_zenith_preload import tiny_stage
from zenith_build_ground import compile_sources
from zenith_physics import camera_source
from zenith_preload_ground import encode
from zenith_preload_schedule import token
from zenith_preload_sdb import stage_hash
from zenith_preload_store import INDEX, reader, rows, sha
from zenith_stage_ground import compile_index, logical_name, pinned, stage_key


def save(path, doc):
    path.write_text(json.dumps(doc), encoding="utf-8")
    return sha(path)


def setup_cache(folder):
    packets = []
    maps = []
    sectors = {}
    for pos, label in enumerate(("later", "spawn")):
        name = "maps/" + label + "/same.exportedmap"
        source = token("synthetic:" + label)
        geom = [2, 2, 1.0, 0.5]
        body = struct.pack("<ffff", pos, 2, 3, 4)
        packets.append((name, source, encode(source, geom, body)))
        sectors[label] = dict(map=token(name))
        path = "kritika_test/resource/AppleMain/" + name
        maps.append(dict(path=path, grid=geom, sha256=source, roundtrip=True))
    compile_sources(folder / "cache", "stored", packets)
    return maps, sectors


def stage_fixture(folder):
    maps, sectors = setup_cache(folder)
    bank = folder / "StageList.db"
    key = stage_hash("training")
    tiny_stage(bank, key, "training")
    with reader(bank, (INDEX,)) as db:
        raw = next(rows(db, INDEX))[1]
    row = dict(sha256=hashlib.sha256(raw).hexdigest(), sectors=sectors, key=key, start="spawn")
    npc = folder / "NpcList.db"
    npc.write_bytes(b"empty fixture used for fingerprint only")
    inputs = {p.name: sha(p) for p in (bank, npc)}
    payload = dict(inputs=inputs, scope="stage-prefix+npc-model-prefix-v1", stages=dict(training=row))
    manifest = folder / "inventory.jsonl"
    manifest.write_text("".join(json.dumps(m) + "\n" for m in maps), encoding="utf-8")
    graph = folder / "handoff.json"
    cache = folder / "cache"
    return SimpleNamespace(sdb=folder, handoff=graph, ground_cache=cache, inventory=manifest,
                           inventory_sha256=sha(manifest), catalog_sha256=sha(cache / "ground.json"),
                           handoff_sha256=save(graph, payload))


class TestGround(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.opts = stage_fixture(self.folder)
        self.index = self.folder / "index.json"
        self.digest = save(self.index, compile_index(self.opts))

    def test_camera_source(self):
        opt = SimpleNamespace(operator="camera", stage_index=self.index, stage_index_sha256=self.digest,
                              stage="training", ground_cache=self.opts.ground_cache, map=None)
        start, primary = camera_source(opt).load()
        self.assertEqual(primary, token("synthetic:spawn"))
        self.assertEqual(start[0][0], 1)
        opt.sector = "later"
        other, secondary = camera_source(opt).load()
        self.assertEqual(secondary, token("synthetic:later"))
        self.assertEqual(other[0][0], 0)
        opt.ground_key = primary + ":" + secondary
        with self.assertRaises(ValueError):
            camera_source(opt)

    def test_selection(self):
        for sector in ("", "typo"):
            with self.assertRaises(ValueError):
                stage_key(self.index, self.digest, "training", sector)
        with self.assertRaises(ValueError):
            stage_key(self.index, self.digest, "new", None)
        with self.assertRaises(ValueError):
            stage_key(self.index, "a" * 64, "training", None)

    def test_repeat(self):
        self.index.write_bytes(b'{"sectors":{},"sectors":{}}')
        with self.assertRaises(ValueError):
            pinned(self.index, sha(self.index))

    def test_stage_evidence(self):
        doc = pinned(self.opts.handoff, self.opts.handoff_sha256)
        doc["stages"]["training"]["start"] = "later"
        self.opts.handoff_sha256 = save(self.opts.handoff, doc)
        with self.assertRaises(ValueError):
            compile_index(self.opts)

    def test_map_identity(self):
        value = self.opts.inventory.read_text(encoding="utf-8")
        changed = value.replace(token("synthetic:spawn"), token("synthetic:later"))
        self.opts.inventory.write_text(changed, encoding="utf-8")
        self.opts.inventory_sha256 = sha(self.opts.inventory)
        with self.assertRaises(ValueError):
            compile_index(self.opts)

    def test_invalid(self):
        for wrong in ("../map", "maps//b.exportedmap", "C:/a.exportedmap", "maps/./a.exportedmap"):
            with self.assertRaises(ValueError):
                logical_name(wrong)
        for field in ("inventory_sha256", "catalog_sha256", "handoff_sha256"):
            saved = getattr(self.opts, field)
            setattr(self.opts, field, "b" * 64)
            with self.assertRaises(ValueError):
                compile_index(self.opts)
            setattr(self.opts, field, saved)


if __name__ == "__main__":
    unittest.main()
