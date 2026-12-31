# 【模块职责】给地图编译器输入独立构造的 SB4 小地图，检查发射器的引用、变换和密度。
# 【上游入口与下游输出】原生产 build 直接读取临时目录；对比未启用流式预热的旧行为和显式启用后的缓存图。
# 【线程模型与不变量】不读取商业资产；真实游戏加载、原生效果和渲染成本不能从该夹具推出。
# 【安全修改指南（供人类与轻量 AI 阅读）】改动须保留空列表、恶意路径、畸形矩阵、负坐标和循环引用的反例。

from collections import Counter
import hashlib
import os
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import itertools

from p9_map_water_unlocker import Map
from p9_sb4 import Entry, Node, chunk_name_hash
from p9_turbo_v5_mapload_compiler import build, build_dependency_graph, dependencies
import zenith_effect_map as fx
from zenith_effect_plan import heat_sites, waterfall_edges
from zenith_effect_sampler import SampleCloud, Support, eco_subset
import math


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


def scan_descriptor(path):
    graph = {}
    errors = {}
    build_dependency_graph({"fixture.materialinfo": path}, None, {}, graph, errors, Counter(), "stored")
    return graph, errors


class EnvironmentCase(unittest.TestCase):
    def test_utf16_effect_autofill_uses_declared_full_paths(self):
        from zenith_effect_autofill import scan_missing_effects

        root = Path(self.enterContext(TemporaryDirectory()))
        stage = root / "Common/Database/Stage"
        stage.mkdir(parents=True)
        good = root / "AppleMain/Effect/Script/Present"
        good.mkdir(parents=True)
        (good / "Same.effectInfo").write_bytes(b"owned descriptor")
        sample = ('<?xml version="1.0" encoding="utf-16"?>'
                  '<allm><!-- /Effect/Comment.effectInfo -->'
                  '<R type="resource" value="/Effect/Script/Present/Same.effectInfo"/>'
                  '<R type="resource" value="/Effect/Script/Missing/Same.effectInfo"/>'
                  '<R type="resource" value="/Effect/Script/../Other.effectInfo"/>'
                  '<R type="wstring" value="/Effect/NotAResource.effectInfo"/></allm>')
        (stage / "First.xml").write_bytes(sample.encode("utf-16"))
        (stage / "Second.xml").write_text('<allm><R type="resource" value="/Effect/Other.effectInfo"/></allm>',
                                         encoding="utf-8")
        report = scan_missing_effects(root)
        found = {row["missing_ref"]: row["reason"] for row in report["bindings"]}
        self.assertEqual(found, {
            "/Effect/Script/Missing/Same.effectInfo": "not_in_loose_effect_index",
            "/Effect/Script/../Other.effectInfo": "unrecognized_effect_path",
            "/Effect/Other.effectInfo": "not_in_loose_effect_index",
        })
        self.assertEqual(report["scanned_stages"], 2)
        self.assertEqual(report["indexed_effects"], 1)
        self.assertFalse(report["fallback_available"])

    def test_effect_audit_path_order_is_platform_independent(self):
        import zenith_effect_audit as audit

        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        buff = root / "Buff"
        buff.mkdir()
        for name in ("Zulu.xml", "apple.xml", "middle.xml"):
            (buff / name).touch()
        (root / "StatusDeltaInfo.xml").touch()
        actual = [p.relative_to(root).as_posix() for p in audit.source_paths(root)]
        self.assertEqual(actual, ["Buff/Zulu.xml", "Buff/apple.xml", "Buff/middle.xml",
                                  "StatusDeltaInfo.xml"])

    def test_effect_audit_hashes_the_xml_it_parses(self):
        import zenith_effect_audit as audit

        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        path = root / "effect.xml"
        original = b"<root><Id value='one'/></root>"
        replacement = b"<root><Id value='two'/></root>"
        path.write_bytes(original)
        parse = audit.ET.fromstring

        def replaced_as_xml_is_parsed(data):
            path.write_bytes(replacement)
            return parse(data)

        with patch.object(audit.ET, "fromstring", side_effect=replaced_as_xml_is_parsed):
            tree, digest = audit.source_xml(path)
        self.assertEqual(tree.find("Id").get("value"), "one")
        self.assertEqual(digest, hashlib.sha256(original).digest())
        self.assertEqual(path.read_bytes(), replacement)
        with patch.object(audit, "XML_LIMIT", len(original) - 1):
            with self.assertRaisesRegex(ValueError, "effect XML size"):
                audit.source_xml(path)

    def test_dependency_source_rewritten_during_scan(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "fixture.materialinfo"
        original = b'<allm><r type="resource" value="/fx/a.dds"/></allm>'
        replacement = b'<allm><r type="resource" value="/fx/longer.dds"/></allm>'
        path.write_bytes(original)
        self.assertEqual(scan_descriptor(path), ({"fixture.materialinfo": {"fx/a.dds"}}, {}))
        path_stat = Path.stat
        file_stat = os.fstat
        rewritten = False

        def replace_once():
            nonlocal rewritten
            if not rewritten:
                rewritten = True
                path.write_bytes(replacement)

        def changing_path_stat(target, *args, **kwargs):
            result = path_stat(target, *args, **kwargs)
            if target == path:
                replace_once()
            return result

        def changing_file_stat(fd):
            result = file_stat(fd)
            replace_once()
            return result

        with patch.object(Path, "stat", changing_path_stat), patch.object(os, "fstat", changing_file_stat):
            graph, errors = scan_descriptor(path)
        self.assertTrue(rewritten)
        self.assertEqual(path.read_bytes(), replacement)
        self.assertEqual(graph, {})
        self.assertIn("source changed during dependency scan", errors["fixture.materialinfo"])

    def test_dependency_source_disappeared_after_index(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "fixture.materialinfo"
        path.write_bytes(b'<allm/>')
        path.unlink()
        graph, errors = scan_descriptor(path)
        self.assertEqual(graph, {})
        self.assertIn("fixture.materialinfo", errors)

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

    def test_physical_xml_encodings(self):
        text = '<allm><a type="wstring" value="ignore.dds"/><r type="resource" value="d.DDS"/></allm>'
        encodings = [
            ("utf-8", b"", "UTF-8"),
            ("utf-8", b"\xef\xbb\xbf", "UTF-8"),
            ("utf-16le", b"\xff\xfe", "UTF-16LE"),
            ("utf-16be", b"\xfe\xff", "UTF-16BE"),
            ("utf-16le", b"", "UTF-16LE"),
            ("utf-16be", b"", "UTF-16BE"),
            ("utf-32le", b"\xff\xfe\x00\x00", "UTF-32LE"),
            ("utf-32be", b"\x00\x00\xfe\xff", "UTF-32BE"),
            ("utf-32le", b"", "UTF-32LE"),
            ("utf-32be", b"", "UTF-32BE"),
        ]
        for encoding, bom, declared in encodings:
            with self.subTest(encoding=encoding, bom=bom):
                raw = bom + ('<?xml version="1.0" encoding="' + declared + '"?>' + text).encode(encoding)
                self.assertEqual(dependencies(raw, "fx/start.effectinfo"), {"fx/d.dds"})
        unknown = b'<?xml version="1.0" encoding="no-such-descriptor-codec"?><allm/>'
        with self.assertRaises(UnicodeError):
            dependencies(unknown, "fx/start.effectinfo")
        wrong = ('<?xml version="1.0" encoding="UTF-32BE"?>' + text).encode("utf-32le")
        with self.assertRaisesRegex(ValueError, "matching byte order"):
            dependencies(wrong, "fx/start.effectinfo")
        with self.assertRaisesRegex(ValueError, "matching byte order"):
            dependencies(text.encode("utf-32be"), "fx/start.effectinfo")

    def test_preflight_all_report_destinations(self):
        with TemporaryDirectory() as work:
            root = Path(work) / "input"
            root.mkdir()
            (root / "map.exportedmap").write_bytes(fixture([]))
            output = Path(work) / "output"
            output.mkdir()
            old = output / "p9_map_load_index.json"
            old.write_bytes(b"previous evidence")
            blocked = output / "p9_shared_assets.json"
            blocked.mkdir()
            with self.assertRaisesRegex(ValueError, "invalid map report output"):
                build(root, output)
            self.assertEqual(old.read_bytes(), b"previous evidence")
            self.assertFalse((output / "p9_warmup_paths.txt").exists())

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


def supports(points, size=0.1):
    return [Support(i, point, size, "heat", 0) for i, point in enumerate(points)]


class PlacementCase(unittest.TestCase):
    def test_pairwise_and_original(self):
        lattice = itertools.product(range(0, 45, 8), (0, 9), range(0, 35, 8))
        sites = supports(lattice, 4)
        start = [(0, 0, 0), (20, 13, 7)]
        cloud = SampleCloud(sites, start, 449)
        selected = cloud.sample()
        self.assertGreater(cloud.from_shell, 0)
        self.assertEqual(selected, SampleCloud(sites[::-1], start, 449).sample())
        seen = start.copy()
        for item in selected:
            self.assertLessEqual(math.dist(item.xyz, item.support.center), 4.0)
            self.assertGreaterEqual(min(math.dist(x, item.xyz) for x in seen), 6.0)
            self.assertNotIn(fx.cell(item.xyz), {fx.cell(x) for x in seen})
            seen.append(item.xyz)

    def test_spacing_guards(self):
        with self.assertRaises(ValueError):
            SampleCloud([], [], 1, minimum=5.999)
        with self.assertRaises(ValueError):
            SampleCloud(supports([(0, 1, 2)], 6.1), [], 1)
        self.assertEqual(SampleCloud(supports([(7.5, 0, 0)]), [(0, 0, 0)], 1).sample(), [])
        with self.assertRaises(ValueError):
            SampleCloud([], [], 1).sample(129)

    def test_per_view_overdraw(self):
        items = SampleCloud(supports([(9 * i, 0, 0) for i in range(8)]), [], 5).sample()
        counts = {row.support.slot: [120, 400] for row in items}
        self.assertEqual(eco_subset(items, [10000, 10000], counts)[0], [])
        counts = {row.support.slot: [40, 100] for row in items}
        out, cost = eco_subset(items, [10000, 10000], counts)
        self.assertEqual((len(out), cost), (2, [80, 200]))
        with self.assertRaises(ValueError):
            eco_subset(items, [10000], counts)

    def test_heat_requires_separate_training_anchors(self):
        identity = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0)
        objects = [(i, "/lamp01.modelinfo", identity + (10 * i, 0, 1, 1)) for i in range(3)]
        effects = [dict(index=i, xyz=(10 * i, 3, 1), path="fx/fire_red.effectinfo") for i in range(2)]
        self.assertEqual(heat_sites(objects, effects[:1])[0], [])
        self.assertEqual(heat_sites(objects, effects)[0][0].center, (20, 3, 1))
        effects[1]["path"] = "fx/a.effectinfo"
        self.assertEqual(heat_sites(objects, effects)[0], [])

    def test_waterfall_needs_two_adjacent_surfaces(self):
        def patch(x, y):
            return dict(pool=0, y=y, polygon=[[x, 0], [x + 1, 0], [x + 1, 1], [x, 1]])
        self.assertEqual(list(waterfall_edges([patch(1, 0), patch(2, 0.35)])), [])
        self.assertEqual(list(waterfall_edges([patch(1, 0), patch(3, 2)])), [])
        self.assertEqual(list(waterfall_edges([patch(1, 0), patch(2, 2)])), [(2, 0, 0.5)])


if __name__ == "__main__":
    unittest.main()
