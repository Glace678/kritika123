# 【模块职责】检验传送门来源核验拒绝误绑定。
# 【上游入口与下游输出】用合成文档和冻结审计变异驱动独立 CLI 的函数。
# 【线程模型与不变量】无 I/O 写入，无真实素材。
# 【安全修改指南（供人类与轻量 AI 阅读）】覆盖原因交换与扇区计数变异。

from pathlib import Path
from types import SimpleNamespace
from copy import deepcopy
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from zenith_portal_provenance import check_audit, describe_mesh, find_records, path_boundary, xml_index


class DiagnosticTests(unittest.TestCase):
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
        from hashlib import sha256
        path, bad = Path("fixture.xml"), Path("foreign.xml")
        expected = sha256(b"spawn_02").hexdigest()
        xml = ET.fromstring('<allm><Id value="spawn_01"/><BaseNpcId value="spawn_02"/></allm>')
        with patch("zenith_portal_provenance.read_xml", side_effect=[xml, ValueError()]):
            matches, unreadable = xml_index([path, bad], "Id", {expected})
        self.assertFalse(matches)
        self.assertEqual(unreadable, [bad])
        with patch("zenith_portal_provenance.offline_rows", return_value=[]):
            self.assertEqual(find_records(path, {expected}), {})

    def test_target_name_from_real_columns(self):
        from zenith_preload_sdb import stage_hash
        from zenith_preload_schedule import token

        def column(value):
            encoded = (value + "\0").encode("utf-16le")
            return (len(encoded) // 2).to_bytes(4, "little") + encoded

        name = "NPC_X"
        model = "/Model//Ghost.modelinfo"
        key = stage_hash(name)
        blob = b"".join(map(column, [name, "one", "two", "three", model]))
        digest = token(name)
        with patch("zenith_portal_provenance.offline_rows", return_value=[(key, blob)]):
            self.assertEqual(find_records(Path("fixture.db"), {digest}), {digest: (key, model)})
        for damaged in [[(key, blob[:-2])], [(key + 1, blob)], [(key, blob), (key, blob)]]:
            with patch("zenith_portal_provenance.offline_rows", return_value=damaged):
                with self.assertRaises(ValueError):
                    find_records(Path("fixture.db"), {digest})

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
