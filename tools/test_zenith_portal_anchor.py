# 【模块职责】检查空模型证据解析的固定来源、计数、冲突和负对照。
# 【上游入口与下游输出】只使用合成模型及骨骼，真实读取临时目录；禁止依赖个人游戏路径。
# 【线程模型与不变量】每个测试独占空目录，文件变化不得沿用上次解析结果。
# 【安全修改指南】预加载就绪与模型文件存在是两码事；任何诊断都不得改动门的正式状态。

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from test_zenith_legacy_bones import sample
from zenith_portal_anchor import pinned, visit


def inventory(data):
    return dict(bytes=len(data), sha256=sha256(data).hexdigest())


def xml(contents=""):
    text = '<allm><ModelInfo><SkeletonFilename type="resource" value="Rig.Bone"/>'
    return (text + '<DefaultMesh type="array"/>' + contents + '</ModelInfo></allm>').encode()


@unittest.skipUnless(sys.platform.startswith("linux"), "requires the local Linux resource reader")
class AnchorTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name)
        self.sources = {}
        self.label = "empty.modelinfo"
        self.write("rig.bone", sample())
        self.write(self.label, xml())
        digest = self.sources[self.label]["sha256"]
        self.entry = dict(source="declared_empty_default_mesh", model=self.label, sha256=digest)
        self.row = dict(stage="A", origin="s", gate="W", target="next", arrival="W2",
                        evidence=[self.entry], causes={"entry_no_default_mesh": 1})
        self.report = dict(formal_acceptance=False, unresolved=1, directions=[self.row])

    def write(self, label, body):
        (self.path / label).write_bytes(body)
        self.sources[label] = inventory(body)

    def check(self):
        return visit(self.report, self.path, self.sources)

    def test_single_skeleton_not_binding(self):
        before = deepcopy(self.report)
        active = self.check()
        self.assertEqual(self.report, before)
        self.assertEqual(active["direction_references"], {self.label: 1})
        self.assertEqual(active["unresolved"], 1)
        self.assertEqual(active["promoted"], 0)
        self.assertFalse(active["formal_acceptance"])
        entry = active["checked_anchors"][self.label]
        self.assertFalse(entry["visual_binding_certified"])
        self.assertEqual(entry["shape"]["joints"], 2)

    def test_repeated_directions(self):
        self.report["unresolved"] = 2
        self.report["directions"].append(deepcopy(self.row))
        with self.assertRaises(ValueError):
            self.check()
        self.report["directions"][-1]["gate"] = "W3"
        self.assertEqual(self.check()["direction_references"], {self.label: 2})
        self.report["directions"][-1]["evidence"][0]["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            self.check()

    def test_different_payload(self):
        self.assertTrue(self.check()["offline"])
        (self.path / "rig.bone").write_bytes(sample(parents=(-1, -1)))
        with self.assertRaises(ValueError):
            self.check()

    def test_invalid_model(self):
        self.write(self.label, xml("<Other/>"))
        self.entry["sha256"] = self.sources[self.label]["sha256"]
        with self.assertRaises(ValueError):
            self.check()

    def test_conflict(self):
        (self.path / "Rig.bone").write_bytes(sample())
        with self.assertRaises(ValueError):
            self.check()

    def test_manifest(self):
        path = self.path / "inventory.json"
        path.write_bytes(b'{"label":1,"label":2}')
        with self.assertRaises(ValueError):
            pinned(path, sha256(path.read_bytes()).hexdigest())
        with self.assertRaises(ValueError):
            pinned(path, "3" * 64)


if __name__ == "__main__":
    unittest.main()
