# 【模块职责】检查模型 XML 的默认网格、换装候选和部位正则只作数据的约束。
# 【上游入口与下游输出】用小型独立声明启动真实 ActorGraph 和双队列；输出只读断言。
# 【线程模型与不变量】在临时目录隔离；同路径重复、未识别类型和无法证明的嵌套不可自动放行。
# 【安全修改指南（供人类与轻量 AI 阅读）】添加新表时分别加入选择、缺文件和坏字段用例，保留动态穿戴未知。

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_zenith_preload_actors import document, item, write
from zenith_actor_tables import LOOKUP, PART, VARIANTS, actor_table, table_links
from zenith_preload_actors import ActorGraph, decode, virtual
from zenith_preload_schedule import Provision


def table(kind, *fields):
    tag = f'<{kind} type="{kind}" version="(1,0)">'
    return ("<allm>" + tag + "".join(fields) + f"</{kind}></allm>").encode("utf-8")


def entries(name, key, target, repeat=1):
    label = f'<key type="wstring" value="{key}"/>'
    row = f'<item type="pair">{label}{item("value", target)}</item>'
    return f'<{name} type="associative_array">{row * repeat}</{name}>'


def fixture(root):
    model = document("ModelInfo", item("Binding", "ReplaceableMeshInfo_A.xml"))
    info = table(LOOKUP, entries("ReplaceableMeshInfoFilenames", "hair", "ReplaceableMeshList_Hair.xml"))
    link = table(VARIANTS, item("DefaultMesh", "default.meshinfo"), entries("Meshes", "hat", "hat.meshinfo"))
    base = document("MeshInfo", item("Filename", "plain.mesh"))
    hat = document("MeshInfo", item("Filename", "hat.mesh"), item("Diffuse", "hat.dds"))
    return {
        "model/a.modelinfo": write(root, "model/a.modelinfo", model),
        "model/replaceablemeshinfo_a.xml": write(root, "model/replaceablemeshinfo_a.xml", info),
        "model/replaceablemeshlist_hair.xml": write(root, "model/replaceablemeshlist_hair.xml", link),
        "model/default.meshinfo": write(root, "model/default.meshinfo", base),
        "model/hat.meshinfo": write(root, "model/hat.meshinfo", hat),
        "model/plain.mesh": 240, "model/hat.mesh": 160, "model/hat.dds": 128,
    }


class TestActorTables(unittest.TestCase):
    def test_default(self):
        with TemporaryDirectory() as folder:
            sizes = fixture(Path(folder))
            graph = ActorGraph(folder)
            plan = Provision(entry={"model/a.modelinfo"})
            graph.apply(plan, sizes)
            self.assertIn("model/plain.mesh", plan.entry)
            self.assertEqual(plan.later, {"model/hat.meshinfo", "model/hat.mesh", "model/hat.dds"})
            self.assertEqual(graph.audit()["configuration_tables"], 2)
            self.assertEqual(plan.counts["replacement_candidates"], 1)

    def test_missing_option(self):
        with TemporaryDirectory() as folder:
            sizes = fixture(Path(folder))
            sizes.pop("model/hat.meshinfo")
            plan = Provision(entry={"model/a.modelinfo"})
            ActorGraph(folder).apply(plan, sizes)
            self.assertEqual(plan.counts["replacement_missing"], 1)
            self.assertNotIn("model/hat.mesh", plan.later)
            self.assertIn("model/plain.mesh", plan.entry)

    def test_part_regex_is_data(self):
        fields = '<item type="PartInfo"><Name type="wstring" value="arm"/><Regex type="wstring" value="["/>'
        fields += '<ExcludeList type="array"/><IncludeList type="array"/></item>'
        raw = table(PART, f'<PartInfos type="array">{fields}</PartInfos>')
        self.assertEqual(table_links(decode(raw, PART), "model/partani.xml", virtual), (set(), set()))
        self.assertIsNone(actor_table("other/partani.xml"))
        self.assertIsNone(actor_table("model/config.xml"))

    def test_wrong_table(self):
        label = "ReplaceableMeshInfoFilenames"
        choices = (entries(label, "arm", "file.xml"), entries(label, "arm", "replaceablemeshlist_a.xml", 2))
        for entries_xml in choices:
            node = decode(table(LOOKUP, entries_xml), LOOKUP)
            with self.assertRaises(ValueError):
                table_links(node, "model/replaceablemeshinfo_arm.xml", virtual)


if __name__ == "__main__":
    unittest.main()
