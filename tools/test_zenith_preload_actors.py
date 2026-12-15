# 【模块职责】独立验证模型、骨架、网格和开场候选波次的两层预载。
# 【上游入口与下游输出】使用合成资源和真实文件读取器；触发描述树解析、优先队列和文件摘要复查。
# 【线程模型与不变量】临时目录只保留到测试结束；区分未知与空集合，不为缺失职业或装备补魔法数据。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增描述字段先补正例和拒绝项；任何歧义键、环或源变更都不得静默按空集合通过。

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zenith_preload_actors import ActorGraph, parse_document, virtual
from zenith_preload_schedule import Provision


def item(name, value):
    return f'<{name} type="resource" value="{value}"/>'


def document(tag, *children):
    fields = "".join(children)
    return f"<allm><{tag}>{fields}</{tag}></allm>".encode("utf-16")


def write(root, name, raw):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return len(raw)


def examples(root):
    model = document("ModelInfo", item("SkeletonFilename", "Arm.BONE"), item("item", "Helmet.MeshInfo"))
    mesh = document("MeshInfo", item("Filename", "Head.Mesh"), item("Texture", "../atlas/Face.dds"))
    wave = document("ModelInfo", item("item", "/player/helmet.meshinfo"), item("DefaultPart", "gear.xml"))
    later = document("ModelInfo", item("item", "/player/helmet.meshinfo"), item("Filename", "Pose.anim"))
    return {
        "player/player.modelinfo": write(root, "player/player.modelinfo", model),
        "player/helmet.meshinfo": write(root, "player/helmet.meshinfo", mesh),
        "npc/next.modelinfo": write(root, "npc/next.modelinfo", later),
        "npc/guard.modelinfo": write(root, "npc/guard.modelinfo", wave),
        "player/head.mesh": 154,
        "player/arm.bone": 198,
        "atlas/face.dds": 96,
        "npc/pose.anim": 512,
    }


class ActorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.sizes = examples(self.root)
        self.graph = ActorGraph(self.root)

    def test_closure_and_waves(self):
        plan = Provision(entry={"player/player.modelinfo"}, start_waves={"npc/guard.modelinfo"})
        plan.later.update({"npc/guard.modelinfo", "npc/next.modelinfo", "player/head.mesh"})
        self.graph.apply(plan, self.sizes)
        self.assertEqual(plan.entry, {"player/player.modelinfo", "player/helmet.meshinfo",
                                     "player/head.mesh", "player/arm.bone", "npc/guard.modelinfo"})
        self.assertEqual(plan.later, {"atlas/face.dds", "npc/next.modelinfo", "npc/pose.anim"})
        self.assertEqual(plan.counts["entry_unsupported"], 1)
        self.assertEqual(self.graph.audit()["documents"], 4)

    def test_unknown_is_reported(self):
        self.sizes["player/helmet.meshinfo"] = None
        plan = Provision(entry={"player/player.modelinfo"})
        self.graph.apply(plan, self.sizes)
        self.assertEqual(plan.counts["entry_missing_documents"], 1)
        self.assertEqual(plan.counts["entry_unknown_keys"], 1)
        self.assertNotIn("player/head.mesh", plan.entry)

    def test_no_equipment_guess(self):
        name = "body.modelinfo"
        self.sizes[name] = write(self.root, name, document("ModelInfo", item("DefaultPart", "gear.xml")))
        plan = Provision(entry={name})
        ActorGraph(self.root).apply(plan, self.sizes)
        self.assertEqual(plan.counts["entry_no_default_mesh"], 1)
        self.assertEqual(plan.entry, {name})

    def test_body_mismatch(self):
        self.sizes["player/helmet.meshinfo"] += 2
        with self.assertRaises(ValueError):
            self.graph.expand_group({"player/player.modelinfo"}, self.sizes)

    def test_equal_length_edit(self):
        self.graph.expand_group({"player/player.modelinfo"}, self.sizes)
        path = self.root / "player/player.modelinfo"
        path.write_bytes(path.read_bytes().replace(b"A", b"B"))
        with self.assertRaises(ValueError):
            self.graph.audit()

    def test_cycle(self):
        for name, other in (("a", "b"), ("b", "a")):
            path = name + ".modelinfo"
            self.sizes[path] = write(self.root, path, document("ModelInfo", item("item", other + ".modelinfo")))
        with self.assertRaises(ValueError):
            ActorGraph(self.root).expand_group({"a.modelinfo"}, self.sizes)

    def test_safely_collapse_relative_names(self):
        self.assertEqual(virtual("arm/mesh/visor.meshinfo", "../Map/M.dds"), "arm/map/m.dds")
        for name in ("../../M.dds", "C:\\x", "//host", "/x//y", "x ", "/./x", "bad\x00"):
            with self.assertRaises(ValueError):
                virtual("arm/visor.meshinfo", name)

    def test_envelope_and_types(self):
        for body in (b"<a/>", b"<!DOCTYPE allm><allm/>", document("ModelInfo"), document("MeshInfo"),
                     document("MeshInfo", item("Filename", "glow.png"))):
            with self.assertRaises(ValueError):
                parse_document("x.meshinfo", body)


if __name__ == "__main__":
    unittest.main()
