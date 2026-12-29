# 【职责】用独立手写夹具区分同文档确证与不可推断的缺省标量类型。
# 【输入输出】同一编译入口接收规范/缺标声明，核对二进制与独立回读；不依赖真实原件。
# 【不变量】不同父型或版本不能补空，同名容器、冲突类型与单个目击均不够。
# 【修改指南】真实原生语义仍由 W07/W10 复验，不因本测试通过宣称全部原包兼容。
from pathlib import Path
import sys
from xml.etree import ElementTree as XML
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kritika_test/tools"))
from compile_sbf4 import compile_xml_bytes
from sbf4_roundtrip_verify import verify_bytes
from sbf4_source_types import restore_declared_peers


def row(declared="", value="4", version="", container=False):
    flag = ' type="' + declared + '"' if declared else ''
    attr = f' version="{version}"' if version else ''
    cell = f'<Count{flag} value="{value}"/>'
    if container:
        cell = '<Count type="array"><item type="uint32" value="1"/></Count>'
    return f'<item type="Game::Data"{attr}>{cell}</item>'


def document(*rows):
    return ('<allm><Rows type="array">' + ''.join(rows) + '</Rows></allm>').encode()


def test():
    raw = document(row("uint32", "7"), row(), row("uint32", "8"))
    explicit = document(row("uint32", "7"), row("uint32"), row("uint32", "8"))
    binary = compile_xml_bytes(raw)
    assert binary == compile_xml_bytes(explicit)
    verify_bytes(raw, binary, is_action=False)
    negative = [(row("float"),), (row("float"), row("uint32")), (row("float"), row("float", version="(2,0)")),
                (row("float"), row("float"), row(container=True))]
    for records in negative:
        sample = document(row(), *records)
        assert restore_declared_peers(XML.fromstring(sample)) == 0
        try:
            compile_xml_bytes(sample)
        except ValueError as error:
            assert "Untyped leaf" in str(error)
        else:
            raise AssertionError("accepted ambiguous type")
    print("SBF4: same-file typed siblings match byte-for-byte; ambiguous and mixed shapes refused")


from collections import Counter
from hashlib import sha256
import json
import subprocess
import tempfile
import unittest
from xml.etree import ElementTree as ET
from compile_sbf4 import persisted_bytes
from sbf4_schema import parse_xml
TOOLS = Path(__file__).resolve().parents[2] / "kritika_test/tools"


class CatalogEvidence(unittest.TestCase):
    def test_independent_scalar_check_uses_whole_actual_value(self):
        from sbf4_numeric_source import numeric_issue

        for kind, value, actual in (("uint32", "9", 9), ("float", "9", 9.0),
                                    ("double", "9", 9.0), ("bool", "true", 1)):
            self.assertIsNone(numeric_issue(kind, value, (actual,)))
            self.assertEqual(numeric_issue(kind, value, ()), "scalar_readback_component_count")
            self.assertEqual(numeric_issue(kind, value, (actual, 0)), "scalar_with_multiple_components")
        self.assertEqual(numeric_issue("bool", "true", (0,)), "boolean_readback_value")
        self.assertEqual(numeric_issue("bool", "false", (1,)), "boolean_readback_value")
        self.assertEqual(numeric_issue("bool", "yes", (1,)), "implicit_boolean")

    def test_review_path_does_not_depend_on_python_recursion_limit(self):
        from sbf4_numeric_source import SourceReview

        root = ET.Element("allm")
        parent = root
        for _ in range(sys.getrecursionlimit() + 8):
            ET.SubElement(parent, "ordinary-sibling")
            parent = ET.SubElement(parent, "nested")
        leaf = ET.SubElement(parent, "unresolved-scalar")
        review = SourceReview()
        sample = {"issue": "unresolved"}
        review.pending_nodes[leaf] = sample
        review.trace_refused_leaves(root)
        path = sample["source_path"]
        self.assertEqual(path["root"], "allm")
        expected = [{"element": "nested", "child_index": 2}] * (sys.getrecursionlimit() + 8)
        self.assertEqual(path["steps"], expected + [{"element": "unresolved-scalar", "child_index": 1}])
        self.assertFalse(review.pending_nodes)

    def test_readback_vector_count_must_match_declared_arity(self):
        from sbf4_numeric_source import numeric_issue

        for kind, value, components in (("float3", "(1,2,3)", (1, 2, 3)),
                                        ("int2", "(7,9)", (7, 9))):
            self.assertIsNone(numeric_issue(kind, value, components))
            for actual in ((), components[:-1], components + (0,)):
                self.assertEqual(numeric_issue(kind, value, actual), "vector_readback_component_count")

    def test_declared_utf16_without_bom_matches_canonical_unicode(self):
        from compile_sbf4 import compile_job

        body = '<allm><Label type="wstring" value="春雪 🌿"/><Level type="int" value="7"/></allm>'
        plain = body.encode("utf-8")
        reference = compile_xml_bytes(plain)
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "ordinary.xml"
            target = Path(folder) / "ordinary.bin"
            for codec in ("utf-16-le", "utf-16-be"):
                declared = "UTF-16LE" if codec.endswith("le") else "UTF-16BE"
                raw = ('<?xml version="1.0" encoding="' + declared + '"?>' + body).encode(codec)
                self.assertEqual(ET.fromstring(raw)[0].get("value"), "春雪 🌿")
                source.write_bytes(raw)
                self.assertEqual(compile_job((source, target))["status"], "persisted_readback")
                self.assertEqual(target.read_bytes(), reference)
                verify_bytes(raw, reference, is_action=False)

    def test_four_byte_xml_roundtrips_only_with_consistent_physical_order(self):
        import codecs
        from compile_sbf4 import compile_job

        body = '<allm><Label type="wstring" value="春雪 🌿"/><Level type="int" value="7"/></allm>'
        expected = compile_xml_bytes(body.encode("utf-8"))
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "ordinary.xml"
            output = Path(directory) / "ordinary.bin"
            for byte_order, bom in (("le", codecs.BOM_UTF32_LE), ("be", codecs.BOM_UTF32_BE)):
                codec = "utf-32-" + byte_order
                explicit = "UTF-32" + byte_order.upper()
                for prefix, label in ((bom, None), (bom, "UTF-32"), (bom, explicit), (b"", explicit)):
                    prolog = f'<?xml version="1.0" encoding="{label}"?>' if label else ""
                    raw = prefix + (prolog + body).encode(codec)
                    source.write_bytes(raw)
                    self.assertEqual(compile_job((source, output))["status"], "persisted_readback")
                    self.assertEqual(output.read_bytes(), expected)
                    verify_bytes(raw, expected, is_action=False)
                wrong = "UTF-32BE" if byte_order == "le" else "UTF-32LE"
                for rejected in (bom + (f'<?xml version="1.0" encoding="{wrong}"?>' + body).encode(codec),
                                 bom + body.encode(codec)[:-1], body.encode(codec), bom + b"\\xff"):
                    source.write_bytes(rejected)
                    self.assertEqual(compile_job((source, output))["status"], "failed")
                    self.assertEqual(output.read_bytes(), expected)

    def test_invalid_xml_declaration_does_not_overwrite_accepted_output(self):
        from compile_sbf4 import compile_job

        body = '<allm><Value type="uint32" value="7"/></allm>'
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "declared.xml"
            target = Path(folder) / "prior.bin"
            accepted = compile_xml_bytes(body.encode("utf-8"))
            target.write_bytes(accepted)
            for decl in ('<?xml broken="yes"?>', '<?xml version="1.0" nonsense="yes"?>'):
                raw = (decl + body.replace('"7"', '"19"')).encode("utf-8")
                with self.assertRaises(ET.ParseError):
                    ET.fromstring(raw)
                source.write_bytes(raw)
                self.assertEqual(compile_job((source, target))["status"], "failed")
                self.assertEqual(target.read_bytes(), accepted)
            pi = '<?xml-stylesheet href="local.xsl" type="text/xsl"?>'
            self.assertEqual(compile_xml_bytes((pi + body).encode("utf-8")), accepted)

    def test_peer_kind_uses_the_explicit_reader_outer_whitespace_rule(self):
        from compile_sbf4 import compile_job
        from tempfile import TemporaryDirectory

        def padded(kind, value, parent=" Game::Data "):
            return f'<item type="{parent}"><Count type="{kind}" value="{value}"/></item>'

        samples = [padded("  uint32  ", 7), padded("  ", 4294967295), padded("uint32", 11, "Game::Data")]
        reference = document(row("uint32", "7"), row("uint32", "4294967295"), row("uint32", "11"))
        with TemporaryDirectory() as temp:
            root = Path(temp)
            raw = document(*samples)
            source = root / "padded.xml"
            source.write_bytes(raw)
            result = compile_job((source, root / "accepted.bin"))
            self.assertEqual(result["status"], "persisted_readback", result)
            persisted = (root / "accepted.bin").read_bytes()
            self.assertEqual(persisted, compile_xml_bytes(reference))
            verify_bytes(raw, persisted, is_action=False)
            self.assertEqual(source.read_bytes(), raw)

        for wrong in (padded("int32", 8), padded("uint 32", 8), row("uint32", version="(2,0)")):
            ambiguous = document(samples[0], samples[1], wrong)
            self.assertEqual(restore_declared_peers(XML.fromstring(ambiguous)), 0)
            with self.assertRaisesRegex(ValueError, "Untyped leaf"):
                compile_xml_bytes(ambiguous)

    def test_nonzero_authored_float_cannot_turn_into_an_accepted_zero(self):
        from compile_sbf4 import compile_job
        cases = [("float", "1e-48", False), ("double", "-1e-350", False),
                 ("float3", "(0, -1e-48, 3)", False), ("double", "4.9406564584124654e-324", True),
                 ("float", "1.401298464324817e-45", True), ("float2", "(-0.0F, 0e+800)", True),
                 ("float", "1.1", True)]
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "ordinary.xml"
            for number, (kind, value, accepted) in enumerate(cases):
                target = Path(folder) / ("issued-" + str(number))
                source.write_text(f'<allm><Scalar type="{kind}" value="{value}"/></allm>', encoding="utf8")
                record = compile_job((source, target))
                self.assertEqual(record["status"] == "persisted_readback", accepted, (kind, value, record))
                self.assertEqual(target.exists(), accepted)
                if not accepted:
                    self.assertEqual(record["source_contract"], {"nonzero_float_rounded_to_zero": 1})
                    path = record["source_field_examples"][0]["source_path"]
                    self.assertEqual(path["steps"][0]["element"], "Scalar")

    def test_float32_midpoint_uses_the_source_decimal_not_a_rounded_double(self):
        from decimal import Decimal, localcontext
        import struct

        def document(kind, value):
            return f'<allm><Weight type="{kind}" value="{value}"/></allm>'.encode()

        with localcontext() as context:
            context.prec = 220
            step = Decimal(2) ** -24
            tie = Decimal(1) + step
            next_tie = Decimal(1) + 3 * step
            nudge = Decimal("1e-40")
            subnormal = Decimal(2) ** -150
            cases = [(tie + nudge, 0x3f800001), (tie, 0x3f800000), (tie - nudge, 0x3f800000),
                     (next_tie - nudge, 0x3f800001), (next_tie, 0x3f800002),
                     (-tie - nudge, 0xbf800001), (-tie + nudge, 0xbf800000),
                     (subnormal + Decimal("1e-180"), 1), (subnormal, 0)]
            for value, word in cases:
                raw = document("float", format(value, "f"))
                binary = compile_xml_bytes(raw)
                self.assertEqual(struct.unpack_from("<I", binary, 8)[0], word)
                verify_bytes(raw, binary, is_action=False)
            raw = document("float2", f"({tie + nudge}F, {next_tie - nudge})")
            self.assertEqual(struct.unpack_from("<II", compile_xml_bytes(raw), 8), (0x3f800001, 0x3f800001))
            wide = document("double", format(tie + nudge, "f"))
            self.assertEqual(struct.unpack_from("<d", compile_xml_bytes(wide), 8)[0], float(tie))

    def test_gold_drop_scalar_matches_only_its_declared_owner_and_checked_binary(self):
        import struct
        from compile_sbf4 import compile_job
        def xml(value, tag="Probability", kind="double", owner="Apple::Sdb::ItemDropRuleInfo::GoldDropInfo"):
            return (f'<root><Gold type="{owner}"><{tag} type="{kind}" value="{value}"/>'
                    '</Gold></root>').encode()
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder) / "owned.xml", Path(folder) / "compiled.sbf4"
            for grouped, plain in [("(0.00)", "0.00"), ("( -0.0 )", "-0.0"), ("(1.25e-2)", "1.25e-2")]:
                source.write_bytes(xml(grouped))
                self.assertEqual(compile_job((source, target))["status"], "persisted_readback")
                actual = target.read_bytes()
                self.assertEqual(actual, compile_xml_bytes(xml(plain)))
                self.assertEqual(actual[20:28], struct.pack("<d", float(plain)))
                target.unlink()
            for sample in (xml("(0.5)", "Rate"), xml("(0.5)", owner="Game::Other"),
                           xml("(0, 1)"), xml("((0))"), xml("(1.2)lost"), xml("(nan)")):
                source.write_bytes(sample)
                self.assertEqual(compile_job((source, target))["status"], "failed")
                self.assertFalse(target.exists())

    def test_only_reserved_scalars_or_untyped_containers_do_not_start_a_peer_scan(self):
        from unittest.mock import patch
        reserved = XML.fromstring('<root><item type="Game::Item"><Id value="stay"/>'
            '<Rows value="metadata"><nested type="uint32" value="3"/></Rows></item></root>')
        with patch("sbf4_source_types.elements", side_effect=AssertionError("unexpected peer scan")):
            self.assertEqual(restore_declared_peers(reserved, {"Id"}), 0)
        self.assertEqual(reserved[0][0].attrib, {"value": "stay"})
        unnamed = XML.fromstring('<root><Rows><Count value="4"/></Rows></root>')
        self.assertEqual(restore_declared_peers(unnamed), 0)
        self.assertNotIn("type", unnamed[0][0].attrib)

    def test_decimal_integer_spelling_preserves_mismatch_and_non_ascii_refusals(self):
        from sbf4_numeric_source import integer_issue
        for spelling, stored in [("00012", 12), ("18446744073709551615", 2**64 - 1),
                                 ("+17", 17), ("-2", -2), ("2.0f", 2), ("0xFF", 255)]:
            self.assertIsNone(integer_issue(spelling, stored))
            self.assertEqual(integer_issue(spelling, stored + 1), "integer_truncated_or_wrapped")
        for spelling in ("１２", "²", "1_2", "", "++1"):
            self.assertEqual(integer_issue(spelling, 12), "numeric_text_not_fully_consumed")

    def test_rejected_numeric_leaf_path_distinguishes_repeated_siblings(self):
        from compile_sbf4 import compile_job
        header = '<root><Rows type="array">'
        good = '<item type="Game::Stage"><Count type="uint32" value="4"/></item>'
        bad = ('<item type="Game::Stage"><Name type="wstring" value="unchanged"/>'
               '<Count type="uint32" value=""/></item>')
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "owned.xml"
            target = Path(folder) / "compiled.sbf4"
            source.write_bytes((header + good + bad + good + '</Rows></root>').encode())
            receipt = compile_job((source, target))
            self.assertEqual(receipt["status"], "failed")
            self.assertFalse(target.exists())
            example, = receipt["source_field_examples"]
            self.assertEqual(example["source_path"], {"root": "root", "steps": [
                {"element": "Rows", "child_index": 1}, {"element": "item", "child_index": 2},
                {"element": "Count", "child_index": 2}]})
            self.assertNotIn("unchanged", repr(example))
            element = XML.parse(source).getroot()
            for step in example["source_path"]["steps"]:
                element = element[step["child_index"] - 1]
                self.assertEqual(element.tag, step["element"])
            self.assertEqual(element.get("value"), "")

    def test_late_conflicting_peer_survives_long_agreeing_runs(self):
        repeated = [row("uint32")] * 512
        declared = document(*repeated, row("uint32"), *repeated)
        missing = document(*repeated, row(), *repeated)
        self.assertEqual(compile_xml_bytes(missing), compile_xml_bytes(declared))
        for conflicting in (row("float"), row(container=True)):
            for records in ((*repeated, conflicting, *repeated), (conflicting, *repeated)):
                raw = document(row(), *records)
                with self.subTest(kind=conflicting), self.assertRaisesRegex(ValueError, "Untyped leaf"):
                    compile_xml_bytes(raw)

    def test_lexical_forms_match_independent_canonical_documents(self):
        expected = b'<root><Caution type="wstring" value="a&lt;br /&gt;b"/></root>'
        authored = [
            (b'<!-- setup -->\n<?xml version="1.0" encoding="utf-8"?>' + expected,
             "declaration_after_comments"),
            (expected.replace(b"<root>", b"<root><!--------- note ------->"), "decorative_comment"),
            (expected.replace(b"<root>", b"<root><!-- <!-- note -->"), "decorative_comment"),
            (expected.replace(b"&lt;br /&gt;", b"<br />"), "literal_text_break"),
        ]
        for source, reason in authored:
            with self.subTest(reason=reason):
                counts = Counter()
                tree = parse_xml(source, counts)
                self.assertEqual(tree[0].get("value"), "a<br />b")
                self.assertEqual(counts, {reason: 1})
                self.assertEqual(compile_xml_bytes(source), compile_xml_bytes(expected))
        # A superficially similar malformed comment without the witnessed source is not repaired.
        other = expected.replace(b"<root>", b"<root><<!-- note -->")
        with self.assertRaises(XML.ParseError):
            parse_xml(other, Counter())

    def test_catalog_contract_is_scoped_by_field_class_version_and_local_evidence(self):
        value = b'<TimeToLive value="40"/>'
        known = b'<root><item type="Apple::Sdb::Projectile">' + value + b'</item></root>'
        explicit = known.replace(value, b'<TimeToLive type="uint32" value="40"/>')
        self.assertEqual(compile_xml_bytes(known), compile_xml_bytes(explicit))
        for bad in (known.replace(b'Projectile"', b'Projectile" version="(1,0)"'),
                    known.replace(b'Projectile', b'Other'), known.replace(b'TimeToLive', b'OtherField'),
                    known.replace(b'</root>', b'<item type="Apple::Sdb::Projectile">'
                                  b'<TimeToLive type="wstring" value="40"/></item></root>')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                compile_xml_bytes(bad)

    def test_repeated_local_guesses_cannot_override_a_known_class_contract(self):
        from compile_sbf4 import compile_job

        known = b'<item type="Apple::Sdb::Projectile"><TimeToLive VALUE/></item>'
        missing = known.replace(b"VALUE", b'value="40"')
        right = known.replace(b"VALUE", b'type="uint32" value="14"')
        wrong = known.replace(b"VALUE", b'type="wstring" value="14"')
        # One path disagrees internally, or another path disproves two apparently good local peers.
        examples = [missing + wrong * 2, missing + right * 2 + b"<Other>" + wrong + b"</Other>"]
        with tempfile.TemporaryDirectory() as folder:
            source, output = Path(folder) / "source.xml", Path(folder) / "current.xml"
            for records in examples:
                source.write_bytes(b"<root>" + records + b"</root>")
                output.write_bytes(b"previous-good-generation")
                result = compile_job((source, output))
                self.assertEqual(result["status"], "failed")
                self.assertIn("Untyped leaf", result["reason"])
                self.assertEqual(output.read_bytes(), b"previous-good-generation")
        explicit = b"<root>" + wrong * 2 + b"</root>"
        self.assertTrue(compile_xml_bytes(explicit))  # Never rewrite an explicitly authored type.

    def test_never_repairs_data_markup_or_ambiguous_element_boundaries(self):
        for sample in (
            b'<root><Desc type="wstring" value="a<other>b"/></root>',
            b'<root><Desc type="uint" value="a<br>b"/></root>',
            b'<root><Id type="wstring" value="<br>"/></root>',
            b'<root><x/> <<!--comment--></root>',
            b'<root/> <another/>',
            b'<root><!-- <element> -- bad --></root>',
            b'<!DOCTYPE root><root><Desc type="wstring" value="x<br>y"/></root>',
        ):
            with self.subTest(sample=sample):
                with self.assertRaises(ET.ParseError):
                    parse_xml(sample)

    def test_integer_suffix_preserves_exact_authoritative_value(self):
        from sbf4_numeric_source import integer_issue

        for text, number in (("5f", 5), ("+0F", 0), ("-12F", -12),
                             ("9007199254740993f", 9007199254740993)):
            with self.subTest(text=text):
                raw = f'<root><Count type="int64" value="{text}"/></root>'.encode()
                canonical = raw.replace(text.encode(), str(number).encode())
                payload = compile_xml_bytes(raw)
                self.assertEqual(payload, compile_xml_bytes(canonical))
                checked = Counter()
                verify_bytes(raw, payload, is_action=False, source_review=checked)
                self.assertFalse(checked)
                self.assertIsNone(integer_issue(text, number))
        for text in ("5ff", "5f1", "f"):
            raw = f'<root><Count type="int64" value="{text}"/></root>'.encode()
            with self.subTest(text=text), self.assertRaises(ValueError):
                compile_xml_bytes(raw)
        self.assertEqual(integer_issue("5.25f", 5), "integer_truncated_or_wrapped")

    def test_single_and_selected_batch_preserve_unrepresentable_sources(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            source = root / "source" / "Action"
            source.mkdir(parents=True)
            bad = source / "ordinary.xml"
            bad.write_bytes(b'<root><Cost type="uint" value="0.5"/></root>')
            single = root / "single.bin"
            overlay = root / "overlay"
            (overlay / "Action").mkdir(parents=True)
            selected = overlay / "Action/ordinary.xml"
            command = [sys.executable, TOOLS / "compile_sbf4.py"]
            for args, target in (([bad, single], single),
                                 (["--batch", "--jobs", "1", source.parent, overlay], selected)):
                with self.subTest(args=args):
                    target.write_bytes(b"last good asset")
                    proc = subprocess.run([*command, *args], capture_output=True)
                    self.assertEqual(proc.returncode, 1)
                    self.assertIn(b"integer_truncated_or_wrapped", proc.stderr)
                    self.assertEqual(target.read_bytes(), b"last good asset")
            bad.write_bytes(b'<root><Range type="int2" value="(1200,99999999999)"/></root>')
            result = subprocess.run([*command, bad, single], capture_output=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"Range: source number outside int2 range", result.stderr)
            self.assertEqual(single.read_bytes(), b"last good asset")

    def test_rejected_field_uses_absolute_sibling_indices_and_never_discloses_values(self):
        from compile_sbf4 import compile_job
        from sbf4_audit import inspect_one
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            src, dst = root / "data.xml", root / "output"
            raw = (b'<Root><Other/><Group type="Owned"><Empty/><Field type="float" value="1"/>'
                   b'<Field type="float" value="private-not-a-number"/></Group></Root>')
            src.write_bytes(raw)
            dst.write_bytes(b"previous verified output")
            failed = compile_job((src, dst))
            audited = inspect_one((root, Path("data.xml")))
            expected = {"root": "Root", "steps": [{"element": "Group", "child_index": 2},
                        {"element": "Field", "child_index": 3}], "parent_type": "Owned",
                        "declared_type": "float"}
            self.assertEqual(failed["source_field_location"], expected)
            self.assertEqual(audited["source_field_location"], expected)
            self.assertNotIn("private-not-a-number", json.dumps([failed, audited]))
            self.assertEqual(dst.read_bytes(), b"previous verified output")
            src.write_bytes(b"<Root>\n<Bad></Root>")
            syntax = compile_job((src, dst))
            position = syntax["xml_parser_location"]
            self.assertEqual((position["line_1based"], position["column_0based"]), (2, 7))
            self.assertEqual(dst.read_bytes(), b"previous verified output")

    def test_full_batch_records_real_file_and_preserves_failures(self):
        with tempfile.TemporaryDirectory() as name:
            base = Path(name)
            src = base / "src"
            src.mkdir()
            good = (b'<root><Gold type="int64" value="9007199254740993.0"/>'
                    b'<Rate type="float" value="0.5 f"/></root>')
            bad = b'<root><Cost type="uint" value="0.5"/></root>'
            (src / "good.xml").write_bytes(good)
            (src / "bad.xml").write_bytes(bad)
            (src / "DBList.xml").write_bytes(b'<root/>')
            # A directly read manifest must never rely on a repair available only to compiled SBF4.
            broken = Path("QuestList.xml")
            retained = b'<root><Caution type="wstring" value="a<br />b"/></root>'
            (src / broken).write_bytes(retained)
            unknown = Path("StageList.xml")
            (src / unknown).write_bytes(b'<?xml version="1.0" encoding="Unknown-Owned-Codec"?><root/>')
            dest, receipt = base / "overlay", base / "proof.json"
            cmd = [sys.executable, TOOLS / "compile_sbf4.py", "--batch",
                   "--all-xml", "--jobs", "1", "--receipt", receipt, src, dest]
            result = subprocess.run(cmd, capture_output=True)
            self.assertEqual(result.returncode, 1)
            self.assertFalse(dest.exists())
            report = json.loads(receipt.read_text(encoding="utf8"))
            self.assertFalse(report["published_complete_overlay"])
            self.assertEqual(report["counts"], {"failed": 3, "keep_plain_xml": 1, "persisted_readback": 1})
            from sbf4_audit import inspect_one
            audited = inspect_one((src, broken))
            self.assertEqual(audited["status"], "invalid_xml")
            self.assertEqual(inspect_one((src, unknown))["status"], "invalid_encoding")
            self.assertEqual(audited["source_sha256"], sha256(retained).hexdigest())
            row = next(r for r in report["entries"] if r["path"] == "good.xml")
            canonical = good.replace(b"9007199254740993.0", b"9007199254740993").replace(b"0.5 f", b"0.5")
            self.assertEqual(row["source_sha256"], sha256(good).hexdigest())
            self.assertEqual(row["binary_sha256"], sha256(compile_xml_bytes(canonical)).hexdigest())
            self.assertEqual((src / "bad.xml").read_bytes(), bad)
            with self.assertRaises(OSError):
                persisted_bytes(src / "bad.xml", good)

if __name__ == "__main__":
    test()
    unittest.main()
