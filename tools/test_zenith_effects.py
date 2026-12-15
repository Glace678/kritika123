# 【模块职责】给地图编译器输入独立构造的 SB4 小地图，检查发射器的引用、变换和密度。
# 【上游入口与下游输出】原生产 build 直接读取临时目录；对比未启用流式预热的旧行为和显式启用后的缓存图。
# 【线程模型与不变量】不读取商业资产；真实游戏加载、原生效果和渲染成本不能从该夹具推出。
# 【安全修改指南（供人类与轻量 AI 阅读）】改动须保留空列表、恶意路径、畸形矩阵、负坐标和循环引用的反例。

from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest

from p9_map_water_unlocker import Map
from p9_sb4 import Entry, Node, chunk_name_hash
from p9_turbo_v5_mapload_compiler import build, dependencies
import zenith_effect_map as fx


def field(name, offset, child=0):
    return Entry(chunk_name_hash(name), 1, (offset,), (child,))


def marker(name):
    return pack("<III", chunk_name_hash(name), 0, 0)


def effect(body, path, x, scale):
    body.extend(marker("EffectItem"))
    pos = len(body)
    value = (path + "\0").encode("utf-16le")
    body.extend(pack("<I", len(value)) + value)
    matrix = len(body)
    body.extend(marker("float4x4"))
    body.extend(pack("<16f", scale, 0, 0, 0, 0, scale, 0, 0, 0, 0, scale, 0, x, 0, 2, 1))
    return Node([field("Filename", pos), field("Orientation", matrix)], [])


def fixture(rows):
    body = bytearray(pack("<II", 0xFE126, 0) + marker("ExportedMap"))
    body.extend(marker("ExportedMapObject") + marker("Objects"))
    body.extend(marker("ExportedEffect") + marker("Effects"))
    offsets = []
    children = []
    for row in rows:
        offsets.append(len(body))
        children.append(effect(body, *row))
    count = len(rows)
    items = Entry(chunk_name_hash("item"), count, tuple(offsets), tuple(range(count)))
    listing = Node([items] if count else [], children)
    objects = Node([field("Objects", 32)], [Node([], [])])
    emitters = Node([field("Effects", 56)], [listing])
    main = Node([field("ExportedMapObject", 20), field("ExportedEffect", 44, 1)], [objects, emitters])
    pack_into("<I", body, 4, len(body))
    return bytes(body) + main.dump()


class EnvironmentCase(unittest.TestCase):
    def test_coverage(self):
        path = "/Effect/Flame.effectInfo"
        data = fixture([(path, -0.5, 2), (path, -7.99, 1), (path, 0, 4)])
        view = Map(data)
        coverage = fx.effect_coverage(view)
        self.assertEqual(coverage["occupied"], 2)
        self.assertEqual(coverage["zeroEntropyOccupied"], 2)
        self.assertEqual(coverage["instances"], 3)
        self.assertEqual(coverage["paths"], {"effect/flame.effectinfo": 3})
        self.assertEqual(view.dump(), data)
        self.assertEqual(fx.entropy({"flare": 1, "mist": 1}), 1)
        self.assertEqual(fx.effect_coverage(Map(fixture([])))["occupied"], 0)

    def test_rejections(self):
        for name in ("//outside.effectinfo", "../escape.effectinfo", "D:/bad.effectinfo", "/effect/x.xml"):
            with self.assertRaises(ValueError):
                fx.effect_coverage(Map(fixture([(name, 1, 1)])))
        with self.assertRaises(ValueError):
            fx.effect_coverage(Map(fixture([("/fx.effectinfo", 0, float("nan"))])))
        with self.assertRaises(ValueError):
            fx.cell((float("inf"), 0, 0))
        view = Map(fixture([("x.effectinfo", 1, 1)]))
        listing = view.root.child("ExportedEffect").child("Effects")
        listing.field("item").vec_b = (1,)
        with self.assertRaises(ValueError):
            fx.effect_coverage(view)

    def test_resource_only(self):
        raw = b'<allm><a type="wstring" value="ignore.dds"/><r type="resource" value="/FX/f.DDS"/></allm>'
        self.assertEqual(dependencies(raw, "fx/start.effectinfo"), {"fx/f.dds"})
        with self.assertRaises(ValueError):
            dependencies(raw.replace(b"/FX/f.DDS", b"../../file.dds"), "fx/start.effectinfo")

    def test_polygon_fields(self):
        body = bytearray(pack("<II", 0xFE126, 0) + marker("Polygon"))
        entries = []
        for name, target in [("Name", "wrong.dds"), ("TextureFilename", "/tex/d.dds"), ("Material", "/fx/a.xml")]:
            entries.append(field(name, len(body)))
            raw = (target + "\0").encode("utf-16le")
            body.extend(pack("<I", len(raw)))
            body.extend(raw)
        pack_into("<I", body, 4, len(body))
        blob = bytes(body) + Node(entries, []).dump()
        self.assertEqual(dependencies(blob, "fx/test.poly"), {"tex/d.dds", "fx/a.xml"})
        with self.assertRaises(ValueError):
            dependencies(blob + b"broken", "fx/test.poly")

    def test_real_command_path(self):
        with TemporaryDirectory() as work:
            root = Path(work) / "input"
            root.mkdir()
            (root / "map.exportedmap").write_bytes(fixture([("/fire.effectinfo", 2, 1)]))
            (root / "fire.effectinfo").write_bytes(b'<allm><r type="resource" value="a.particleinfo2"/></allm>')
            (root / "a.particleinfo2").write_bytes(
                b'<allm><r type="resource" value="fire.effectinfo"/><r type="resource" value="absent.dds"/></allm>'
            )
            classic = build(root, Path(work) / "classic")
            self.assertEqual(classic["allReferences"], 0)
            result = build(root, Path(work) / "hot", stream="stored")
            row = result["maps"]["map.exportedmap"]
            self.assertEqual(row["objects"], 0)
            self.assertEqual(row["missing"], ["absent.dds"])
            self.assertEqual(row["resolved"], ["a.particleinfo2", "fire.effectinfo"])
            self.assertEqual(result["stream"]["verified"], 3)


if __name__ == "__main__":
    unittest.main()
