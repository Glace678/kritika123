# 【模块职责】检验传送门来源核验拒绝误绑定。
# 【上游入口与下游输出】用合成文档和冻结审计变异驱动独立 CLI 的函数。
# 【线程模型与不变量】只在独立临时目录内生成测试 XML 和 SQLite，无真实素材。
# 【安全修改指南（供人类与轻量 AI 阅读）】覆盖原因交换与扇区计数变异。

from pathlib import Path
from types import SimpleNamespace
from copy import deepcopy
import unittest
from unittest.mock import patch
from contextlib import closing
from hashlib import sha256
import sqlite3
import tempfile

from zenith_portal_provenance import check_audit, describe_mesh, find_records, index_records
from zenith_portal_provenance import path_boundary, xml_index, pending, direction_reports
from zenith_preload_schedule import token
from zenith_preload_sdb import stage_hash


def field(value):
    encoded = (value + "\0").encode("utf-16le")
    return (len(encoded) // 2).to_bytes(4, "little") + encoded


def npc_record(name, model):
    return stage_hash(name), b"".join(map(field, (name, "one", "two", "three", model)))


def write_records(path, entries, *, primary=True):
    identity = "Hash INTEGER"
    if primary:
        identity += " PRIMARY KEY"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE NpcList(" + identity + ",SerializedBinary BLOB)")
        db.executemany("INSERT INTO NpcList VALUES(?,?)", entries)
        db.commit()


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)

    def test_authored_selected_sectors_keep_actual_layer_bytes(self):
        from test_zenith_preload import StoreTests, example
        from zenith_preload import compile_layers
        from zenith_portal_provenance import authored_sets

        fixture = StoreTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        report = compile_layers(*fixture.args)
        stage = "教学区"
        graph = {stage: dict(key=fixture.key, start="spawn", sectors={"boss": {}, "spawn": {}})}
        pair = report["stages"] + [{"id": "unrequested"}]
        originals = {sector.name: {path for path in sector.resources() if path} for sector in example()}
        wanted = {stage: {(stage, "boss")}}
        self.assertEqual(authored_sets(pair, graph, wanted, fixture.out),
                         {(stage, "boss"): originals["boss"]})
        wanted[stage].add((stage, "spawn"))
        self.assertEqual(authored_sets(pair, graph, wanted, fixture.out),
                         {(stage, sector): paths for sector, paths in originals.items()})
        bad = deepcopy(report["stages"])
        bad[0]["entry"] = "boss"
        with self.assertRaisesRegex(ValueError, "different starting sector"):
            authored_sets(bad, graph, wanted, fixture.out)

    def test_consumed_xml_snapshot_and_canonical_path_order(self):
        import zenith_portal_provenance as provenance

        folder = self.root / "Stage"
        folder.mkdir()
        source = folder / "Zulu.xml"
        other = folder / "apple.xml"
        original = b'<allm><Id value="first"/></allm>'
        temporary = b'<allm><Id value="other"/></allm>'
        source.write_bytes(original)
        other.write_bytes(b'<allm/>')
        files = provenance.scope_files(self.root, "Stage")
        self.assertEqual([file.name for file in files], ["Zulu.xml", "apple.xml"])
        before = provenance.inventory_fingerprint(self.root, files)
        read = provenance.read_xml

        def temporarily_changed(path, consumed=None):
            if path != source:
                return read(path, consumed)
            path.write_bytes(temporary)
            try:
                return read(path, consumed)
            finally:
                path.write_bytes(original)

        consumed = {}
        with patch.object(provenance, "read_xml", side_effect=temporarily_changed):
            matches, unreadable = provenance.xml_index(files, "Id", {token("other")}, consumed)
        self.assertFalse(unreadable)
        self.assertEqual(matches, {token("other"): {source: "other"}})
        self.assertNotEqual(provenance.inventory_fingerprint(self.root, files, consumed), before)
        self.assertEqual(provenance.inventory_fingerprint(self.root, files), before)
        with self.assertRaisesRegex(ValueError, "XML snapshot incomplete"):
            provenance.inventory_fingerprint(self.root, files, {source: sha256(original).hexdigest()})

    def test_double_separator_candidate_never_binds(self):
        assets = {"model/foo.modelinfo": 1}
        self.assertEqual(path_boundary("/Model//Foo.modelinfo", assets),
                         ("duplicate_separator_archive_candidate", "model/foo.modelinfo"))
        for raw in ("/Model/Foo.modelinfo", "//Model/Foo.modelinfo",
                    "/Model//../Foo.modelinfo", "/Model//Unknown.modelinfo"):
            self.assertEqual(path_boundary(raw, assets), ("unproven_path", None))
        self.assertEqual(path_boundary("/Model//Foo.modelinfo", {"model/foo.modelinfo": None}),
                         ("unproven_path", None))

    def test_empty_default_is_not_missing_file_or_mesh_alias(self):
        def document(default):
            return ('<allm><ModelInfo><SkeletonFilename type="resource" value="X.bone"/>'
                    + default + '</ModelInfo></allm>').encode()
        self.assertEqual(describe_mesh(document('<DefaultMesh type="array"/>')),
                         "declared_empty_default_mesh")
        for markup in ("", '<DefaultMesh type="array">unknown</DefaultMesh>',
                       '<DefaultMesh type="array"><item type="resource" value="x.meshinfo"/></DefaultMesh>'):
            self.assertEqual(describe_mesh(document(markup)), "unproven_default_mesh")

    def test_pending_routes_preserve_order_and_single_mesh_snapshot(self):
        model = self.root / "model.xml"
        original = (b'<allm><ModelInfo><SkeletonFilename type="resource" value="X.bone"/>'
                    b'<DefaultMesh type="array"/></ModelInfo></allm>')
        modified = original.replace(
            b'<DefaultMesh type="array"/>', b'<DefaultMesh type="array">unknown</DefaultMesh>'
        )
        model.write_bytes(original)
        door = SimpleNamespace(target="B", gate="Gate", arrival="Spawn")
        book = SimpleNamespace(routes={"Map": {"A": [door], "B": []}},
                               requirements={("Map", "B"): SimpleNamespace(unbound=1, causes=(("mesh", 1),))},
                               unbound_models={("Map", "B"): ["model"]})
        graph = {"Map": {"sectors": {"B": {"absent_initial": {}}}}}
        tally, rows, places, tokens = pending(book, graph)
        self.assertEqual((dict(tally), rows, dict(places), tokens),
                         ({"mesh": 1}, [("Map", "A", door, (("mesh", 1),))], {}, set()))
        actors = SimpleNamespace(files={"model": model})
        def mutate(raw):
            answer = describe_mesh(raw)
            model.write_bytes(modified)
            return answer
        with patch("zenith_portal_provenance.describe_mesh", side_effect=mutate):
            report = direction_reports(book, rows, actors, graph, ())
        self.assertEqual(report[0]["evidence"], [{
            "source": "declared_empty_default_mesh", "model": "model", "sha256": sha256(original).hexdigest()
        }])
        self.assertEqual(model.read_bytes(), modified)

    def test_nearby_names_and_unparsed_xml_never_grant_exact_definition(self):
        path = self.root / "fixture.xml"
        bad = self.root / "foreign.xml"
        declared = self.root / "declared.xml"
        path.write_text('<allm><Id value="spawn_01"/><BaseNpcId value="spawn_02"/></allm>', encoding="utf-8")
        bad.write_text('<allm><Id value="spawn_02"/>', encoding="utf-8")
        declared.write_text('<!DOCTYPE allm><allm><Id value="spawn_02"/></allm>', encoding="utf-16")
        expected = sha256(b"spawn_02").hexdigest()
        positive = sha256(b"spawn_01").hexdigest()
        matches, unreadable = xml_index([path, bad, declared], "Id", {expected, positive})
        self.assertEqual(matches, {positive: {path: "spawn_01"}})
        self.assertEqual(unreadable, [declared, bad])

    def test_missing_target_and_missing_rows_are_different(self):
        path = self.root / "valid.db"
        other = self.root / "empty.db"
        write_records(path, [npc_record("spawn_01", "example")])
        write_records(other, [])
        expected = {token("spawn_02")}
        self.assertEqual(find_records(path, expected), {})
        with self.assertRaisesRegex(ValueError, "missing rows"):
            find_records(other, expected)
        self.assertEqual(index_records((), expected), {})

    def test_target_name_from_real_columns(self):
        model = "/Model//Ghost.modelinfo"
        key, blob = npc_record("NPC_X", model)
        digest = token("NPC_X")
        path = self.root / "fixture.db"
        write_records(path, [(key, blob)])
        before = sha256(path.read_bytes()).digest()
        self.assertEqual(find_records(path, {digest}), {digest: (key, model)})
        self.assertEqual(sha256(path.read_bytes()).digest(), before)
        for idx, row in enumerate([(key, blob[:-2]), (key + 1, blob)]):
            damaged = self.root / f"broken-{idx}.db"
            write_records(damaged, [row])
            with self.assertRaises(ValueError):
                find_records(damaged, {digest})

    def test_duplicate_identity_rejected_by_schema_and_row_index(self):
        entry = npc_record("NPC_X", "/Model//Ghost.modelinfo")
        wanted = {token("NPC_X")}
        path = self.root / "fixture.db"
        write_records(path, [entry])
        with closing(sqlite3.connect(path)) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO NpcList VALUES(?,?)", entry)
            db.rollback()
            select = "SELECT Hash, SerializedBinary FROM NpcList"
            with self.assertRaisesRegex(ValueError, "ambiguous NPC"):
                index_records(db.execute(select + " UNION ALL " + select), wanted)
        no_key = self.root / "duplicate.db"
        write_records(no_key, [entry, entry], primary=False)
        with self.assertRaisesRegex(ValueError, "row key"):
            find_records(no_key, wanted)

    def test_equal_totals_with_mutated_stage_or_reason_are_rejected(self):
        door = SimpleNamespace(target="B")
        book = SimpleNamespace(routes={"Map": {"A": [door], "B": []}},
                               requirements={("Map", "B"): SimpleNamespace(
                                   unbound=1, causes=(("missing_initial", 1),))},
                               summary=lambda: {"directed": 1})
        row = ("Map", "A", door, (("missing_initial", 1),))
        sample = {"formal_acceptance": False, "topology": {"directed": 1},
                  "stages": {"Map": {"directed": 1, "unresolved": 1}},
                  "totals": {"unresolved": 1},
                  "binding_failure_reasons": {"unresolved_directions": 1,
                      "affected_destinations": 1,
                      "directions_by_reason": {"missing_initial": 1},
                      "references_per_direction_summed": {"missing_initial": 1}}}
        check_audit(book, sample, [row])
        clone = deepcopy(sample)
        clone["stages"]["Map"]["unresolved"] = 0
        with self.assertRaisesRegex(ValueError, "stage directional"):
            check_audit(book, clone, [row])
        clone = deepcopy(sample)
        clone["binding_failure_reasons"]["directions_by_reason"] = {"entry_no_default_mesh": 1}
        with self.assertRaisesRegex(ValueError, "classification"):
            check_audit(book, clone, [row])


if __name__ == "__main__":
    unittest.main()
