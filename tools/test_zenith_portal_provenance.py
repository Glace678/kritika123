# 【模块职责】检验传送门来源核验拒绝误绑定。
# 【上游入口与下游输出】用合成文档和冻结审计变异驱动独立 CLI 的函数。
# 【线程模型与不变量】只在独立临时目录内生成测试 XML 和 SQLite，无真实素材。
# 【安全修改指南（供人类与轻量 AI 阅读）】覆盖原因交换与扇区计数变异。

from pathlib import Path
from types import SimpleNamespace
from copy import deepcopy
import unittest
from contextlib import closing
from hashlib import sha256
import sqlite3
import tempfile

from zenith_portal_provenance import check_audit, describe_mesh, find_records, index_records
from zenith_portal_provenance import path_boundary, xml_index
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
