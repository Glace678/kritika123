# 【职责】用玩家实际调用的批处理入口核验明文索引和空目录拒收。
# 【输入输出】临时合成的 XML → 编译器与独立回读器的退出码和报告。
# 【不变量】原 XML 不修改，失败不发布目录，合法索引保留为明文。
# 【运行】python tools/tests_p19/sbf4_manifest_gate.py；不依赖商业资源。
from pathlib import Path
from hashlib import sha256
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[2] / "kritika_test/tools"
sys.path.insert(0, str(TOOLS))
import compile_sbf4 as compiler
import sbf4_audit


class FullXmlGate(unittest.TestCase):
    def test_unknown_declared_utf16_codec_does_not_abort_sibling_files(self):
        from compile_sbf4 import run_batch

        body = '<root><v type="int" value="7"/></root>'
        for endian, declaration in (("le", "UTF-16LE"), ("be", "UTF-16BE")):
            for label, codec in (("good", declaration), ("bad", "UNREGISTERED-KRI")):
                source = self.source / f"{label}-{endian}.xml"
                prolog = f'<?xml version="1.0" encoding="{codec}"?>'
                source.write_bytes((prolog + body).encode("utf-16-" + endian))
        (self.source / "DBList.xml").write_bytes(b"<manifest/>")
        receipt = self.root / "codec.json"
        self.assertEqual(run_batch(self.source, self.output, 2, True, receipt), 1)
        result = json.loads(receipt.read_bytes())
        self.assertEqual(result["counts"], {"failed": 2, "persisted_readback": 2, "keep_plain_xml": 1})
        self.assertEqual(result["consumed_source_tree"]["unreadable"], 0)
        self.assertFalse(result["published_complete_overlay"])
        self.assertFalse(self.output.exists())
        rows = {row["path"]: row for row in result["entries"]}
        self.assertEqual(rows["good-le.xml"]["binary_sha256"], rows["good-be.xml"]["binary_sha256"])
        for endian in ("le", "be"):
            name = f"bad-{endian}.xml"
            self.assertIn("UNREGISTERED-KRI", rows[name]["reason"])
            self.assertEqual(sbf4_audit.inspect_one((self.source, Path(name)))["status"], "invalid_encoding")

    def test_rejected_vector_number_reports_its_tuple_component_not_a_scalar(self):
        from compile_sbf4 import compile_job

        source, output = self.source / "tuple.xml", self.root / "previous.bin"
        output.write_bytes(b"prior accepted generation")
        for kind, token, ordinal in (("int2", "(0, .)", 2), ("float3", "(bad, 0, 1)", 1)):
            source.write_text(f'<root><v type="{kind}" value="{token}"/></root>', "utf8")
            row = compile_job((source, output))
            self.assertEqual(row["status"], "failed")
            field = row["source_field_location"]
            self.assertEqual(field["declared_type"], kind)
            self.assertEqual(field["vector_shape"], {
                "expected_components": int(kind[-1]), "observed_components": int(kind[-1]),
                "problem": "invalid_component_spelling", "component_ordinal_1based": ordinal,
            })
            self.assertEqual(output.read_bytes(), b"prior accepted generation")

    def test_vector_rejection_reports_the_original_shape_without_repair(self):
        from compile_sbf4 import compile_job

        cases = [
            ("int2", "(,)", "empty_component", 2),
            ("float2", "(0.0.0)", "wrong_component_count", 1),
            ("float3", "(8.2,3.2,8.2", "missing_close_parenthesis", 3),
            ("float3", "x,2,3)", "missing_open_parenthesis", 3),
            ("float3", "(2,3,4))", "extra_parenthesis", 3),
        ]
        source, output = self.source / "owned.xml", self.root / "owned.bin"
        output.write_bytes(b"previous accepted output")
        for kind, token, problem, count in cases:
            source.write_text(f'<allm><Vector type="{kind}" value="{token}"/></allm>', encoding="utf8")
            row = compile_job((source, output))
            self.assertEqual(row["status"], "failed")
            field = row["source_field_location"]
            self.assertEqual(field["declared_type"], kind)
            self.assertEqual(field["steps"], [{"element": "Vector", "child_index": 1}])
            self.assertEqual(field["vector_shape"], {
                "problem": problem, "expected_components": int(kind[-1]), "observed_components": count,
            })
            self.assertEqual(output.read_bytes(), b"previous accepted output")


    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.output = self.root / "overlay"

    def compile(self):
        return subprocess.run(
            [sys.executable, TOOLS / "compile_sbf4.py", "--batch", "--all-xml",
             "--jobs", "1", self.source, self.output], capture_output=True
        )

    def verify(self):
        return subprocess.run(
            [sys.executable, TOOLS / "sbf4_roundtrip_verify.py", self.source, self.output],
            capture_output=True, text=True, encoding="utf-8"
        )

    def test_negative_batch_still_identifies_every_consumed_source(self):

        sources = {"DBList.xml": b"<root/>", "波.xml": b"<root><v type='uint32' value='-1'/></root>"}
        for name, contents in sources.items():
            (self.source / name).write_bytes(contents)
        receipt = self.root / "negative.json"
        self.assertNotEqual(compiler.run_batch(self.source, self.output, 1, True, receipt), 0)
        fields = sorted((name, len(raw), sha256(raw).hexdigest()) for name, raw in sources.items())
        canonical = json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode("utf8")
        proof = json.loads(receipt.read_bytes())
        self.assertFalse(proof["published_complete_overlay"])
        tree = proof["consumed_source_tree"]
        expected = sha256(canonical).hexdigest()
        self.assertEqual((tree["files"], tree["unreadable"], tree["sha256"]), (2, 0, expected))
        self.assertFalse(self.output.exists())

    def test_whole_exact_decimal_points_match_typed_integer_bytes(self):

        kinds = ["int16", "uint32", "int64", "uint64", "int", "int2"]
        decimal = ["-7.", "+42.f", "-9223372036854775808.", "18446744073709551615.", "-.000F", "(4.,-.0)"]
        standard = ["-7", "42", "-9223372036854775808", "18446744073709551615", "0", "(4,0)"]
        for name, values in [("decimal", decimal), ("standard", standard)]:
            fields = [f"<n{index} type='{kind}' value='{value}'/>"
                      for index, (kind, value) in enumerate(zip(kinds, values))]
            (self.source / (name + ".xml")).write_text("<root>" + "".join(fields) + "</root>", "utf8")
        receipt = self.root / "exact-integer.json"
        self.assertEqual(compiler.run_batch(self.source, self.output, 1, True, receipt), 0)
        actual = json.loads(receipt.read_bytes())
        self.assertTrue(actual["published_complete_overlay"])
        rows = actual["entries"]
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0]["source_sha256"], rows[1]["source_sha256"])
        self.assertEqual(rows[0]["binary_sha256"], rows[1]["binary_sha256"])
        self.assertEqual(self.verify().returncode, 0)

    def test_decimal_point_does_not_excuse_a_fraction_or_overflow(self):

        bad = ["<v type='int' value='.05'/>", "<v type='uint16' value='65536.'/>",
               "<v type='int64' value='-9223372036854775809.'/>", "<v type='int2' value='(1.,)'/>"]
        for index, field in enumerate(bad):
            (self.source / f"bad{index}.xml").write_text("<root>" + field + "</root>", "utf8")
        receipt = self.root / "rejected-point.json"
        self.assertNotEqual(compiler.run_batch(self.source, self.output, 1, True, receipt), 0)
        actual = json.loads(receipt.read_bytes())
        self.assertFalse(actual["published_complete_overlay"])
        self.assertEqual(sum(row["status"] == "failed" for row in actual["entries"]), len(bad))
        self.assertFalse(self.output.exists())

    def test_native_class_rgb_allows_only_the_exact_opaque_fourth_token(self):
        from compile_sbf4 import compile_job
        from sbf4_roundtrip_verify import proof

        def palette(value):
            item = f'<item type="float3" value="{value}"/>'
            return (f'<allm><Class type="array"><item type="Apple::Sdb::ClassInfo">'
                    f'<Customizing type="Apple::Sdb::ClassInfo::CustomizingInfo">'
                    f'<CustomizingPartInfos type="array"><item type="CustomizingPartInfo">'
                    f'<SelectablePart1Colors type="array">{item}</SelectablePart1Colors>'
                    f'<SelectablePart2Colors type="array">{item}</SelectablePart2Colors>'
                    f'</item></CustomizingPartInfos>'
                    f'<SelectableSkinColors type="array">{item}</SelectableSkinColors>'
                    f'</Customizing></item></Class></allm>').encode()

        source = self.source / "class.xml"
        rgb, opaque = self.root / "rgb.bin", self.root / "opaque.bin"
        source.write_bytes(palette("(0.1, -0, 0.75)"))
        self.assertEqual(compile_job((source, rgb))["status"], "persisted_readback")
        source.write_bytes(palette("(0.1, -0, 0.75, 1)"))
        expected = {"native_opaque_class_palette_alpha": 3}
        self.assertEqual(compile_job((source, opaque))["numeric_normalizations"], expected)
        self.assertEqual(proof(source, opaque)["numeric_normalizations"], expected)
        self.assertEqual(sbf4_audit.inspect_one((self.source, Path(source.name)))["numeric_normalizations"], expected)
        self.assertEqual(rgb.read_bytes(), opaque.read_bytes())
        previous = opaque.read_bytes()
        bad = [palette("(0.1,0,0.75,0)"), palette("(0.1,0,0.75,1.0)"),
               palette("(0.1,0,0.75,1.00000000000000001)"), palette("(0.1,0,0.75,1,1)"),
               palette("(0.1,0,0.75,1)").replace(b"Apple::Sdb::ClassInfo", b"OtherClass"),
               palette("(0.1,0,0.75,1)").replace(b"SelectableSkinColors", b"OtherColors"),
               b'<root><Vector type="float3" value="(0.1,0,0.75,1)"/></root>']
        for raw in bad:
            source.write_bytes(raw)
            with self.subTest(raw=raw[:65]):
                self.assertEqual(compile_job((source, opaque))["status"], "failed")
                self.assertEqual(opaque.read_bytes(), previous)

    def test_deep_document_reports_failure_without_aborting_sibling_receipts(self):
        from compile_sbf4 import run_batch

        depth = sys.getrecursionlimit() + 50
        raw = b"<root>" + b'<r type="array">' * depth + b"</r>" * depth + b"</root>"
        (self.source / "deep.xml").write_bytes(raw)
        (self.source / "ordinary.xml").write_bytes(b"<r><v type='int' value='7'/></r>")
        (self.source / "DBList.xml").write_bytes(b"<manifest/>")
        proof = self.root / "depth.json"
        self.assertEqual(run_batch(self.source, self.output, 2, True, proof), 1)
        record = json.loads(proof.read_bytes())
        self.assertEqual(record["counts"], {"keep_plain_xml": 1, "failed": 1, "persisted_readback": 1})
        rows = {row["path"]: row for row in record["entries"]}
        self.assertEqual(rows["deep.xml"]["source_sha256"], sha256(raw).hexdigest())
        self.assertIn("recursion", rows["deep.xml"]["reason"].lower())
        audited = sbf4_audit.inspect_one((self.source, Path("deep.xml")))
        self.assertEqual(audited["status"], "not_compiled")
        self.assertEqual(audited["source_sha256"], sha256(raw).hexdigest())
        self.assertIn("recursion", audited["reason"].lower())
        self.assertFalse(record["published_complete_overlay"])
        self.assertFalse(self.output.exists())

    def test_unreadable_source_has_no_full_tree_fingerprint(self):

        manifest = self.source / "DBList.xml"
        manifest.write_bytes(b"<root/>")
        (self.source / "ordinary.xml").write_bytes(b"<root><v type='int' value='1'/></root>")
        receipt = self.root / "unreadable.json"
        original = Path.read_bytes

        def read(path):
            if path == manifest:
                raise OSError("isolated unavailable source")
            return original(path)

        with patch.object(Path, "read_bytes", read):
            self.assertNotEqual(compiler.run_batch(self.source, self.output, 1, True, receipt), 0)
        proof = json.loads(receipt.read_bytes())
        failed = [row["path"] for row in proof["entries"] if row["status"] == "failed"]
        self.assertEqual(failed, [manifest.name])
        tree = proof["consumed_source_tree"]
        self.assertEqual((tree["files"], tree["unreadable"], tree["sha256"]), (2, 1, None))
        self.assertFalse(self.output.exists())

    def test_failed_audit_write_keeps_name_free_for_retry(self):
        target = self.root / "interrupted-audit.json"

        def no_space(_report, out, **_options):
            out.write("{")
            raise OSError("simulated full volume")

        argv = ["audit", str(self.source), "--report", str(target)]
        with patch.object(sys, "argv", argv), patch.object(sbf4_audit, "audit", return_value={}):
            with patch.object(json, "dump", no_space), self.assertRaisesRegex(OSError, "simulated full volume"):
                sbf4_audit.main()
        self.assertFalse(target.exists())
        self.assertEqual(list(self.root.glob(".proof-*")), [])

    def test_empty_input_never_publishes_or_verifies(self):
        self.assertNotEqual(self.compile().returncode, 0)
        self.assertFalse(self.output.exists())
        self.output.mkdir()
        checked = self.verify()
        self.assertNotEqual(checked.returncode, 0)
        self.assertTrue(json.loads(checked.stdout)["errors"])

    def test_independent_directory_proof_rejects_wrapped_integer(self):
        xml = self.source / "wrapped.xml"
        # Build the exact bytes for zero, then pair them with the incompatible historical source.
        # This preserves the independent verifier's negative control without an unsafe publish mode.
        xml.write_bytes(b"<root><v type='uint32' value='0'/></root>")
        self.output.mkdir()
        compiled_zero = subprocess.run(
            [sys.executable, TOOLS / "compile_sbf4.py", xml, self.output / xml.name],
            capture_output=True
        )
        self.assertEqual(compiled_zero.returncode, 0)
        xml.write_bytes(b"<root><v type='uint32' value='4294967296'/></root>")
        proof = self.verify()
        self.assertNotEqual(proof.returncode, 0)
        self.assertIn("integer_truncated_or_wrapped", json.loads(proof.stdout)["errors"][0])

    def test_no_source_manifest_can_never_be_present_in_an_active_overlay(self):
        (self.source / "normal.xml").write_bytes(b"<root><v type='int' value='2'/></root>")
        self.assertEqual(self.compile().returncode, 0)
        (self.output / "DBList.xml").write_bytes(b"<old-catalog/>")
        checked = self.verify()
        self.assertNotEqual(checked.returncode, 0, "accepted an extra catalog index in the overlay")
        self.assertEqual(json.loads(checked.stdout)["errors"], ["unexpected overlay XML: DBList.xml"])
        (self.source / "DBList.xml").write_bytes(b"<actual-catalog/>")
        checked = self.verify()
        self.assertNotEqual(checked.returncode, 0)
        self.assertEqual(json.loads(checked.stdout)["errors"], ["plain XML must remain active: DBList.xml"])
        (self.output / "DBList.xml").unlink()
        self.assertEqual(self.verify().returncode, 0)

    def test_container_versions_never_default_or_discard_explicit_components(self):
        import struct
        from compile_sbf4 import compile_job, compile_xml_bytes
        from sbf4_roundtrip_verify import verify_bytes

        def xml(version):
            attr = "" if version is None else f' version="{version}"'
            return f'<r><group type="Game::Row"{attr}><v type="uint32" value="8"/></group></r>'.encode()

        for spelling, words in [(None, (0, 0)), ("( +001 , 0002 )", (1, 2)), ("(4294967295,0)", (2**32 - 1, 0))]:
            raw = xml(spelling)
            binary = compile_xml_bytes(raw)
            self.assertEqual(struct.unpack_from("<II", binary, 12), words)
            canonical = xml("(%d,%d)" % words)
            self.assertEqual(binary, compile_xml_bytes(canonical))
            verify_bytes(raw, binary, is_action=False)
        source = self.source / "version.xml"
        rejected = ("", "2", "1.2", "(1,2,3)", "(1,2,)", "(,2)", "(1,num)", "(-1,2)", "(4294967296,2)")
        group = {"element": "group", "child_index": 1}
        for index, spelling in enumerate(rejected):
            output = self.root / f"issued-{index}.xml"
            with self.subTest(spelling=spelling):
                raw = xml(spelling)
                source.write_bytes(raw)
                record = compile_job((source, output))
                self.assertEqual(record["status"], "failed", "invalid explicit container version was published")
                self.assertEqual(record["source_field_location"]["steps"], [group])
                self.assertFalse(output.exists())
                with self.assertRaises(ValueError):
                    verify_bytes(raw, compile_xml_bytes(xml("(0,0)")), is_action=False)

    def test_bad_plain_manifest_cannot_count_as_checked(self):
        manifest = self.source / "DBList.xml"
        manifest.write_bytes(b"<Database>")
        (self.source / "sample.xml").write_bytes(b"<root><v type='int' value='2'/></root>")
        self.assertNotEqual(self.compile().returncode, 0)
        self.assertFalse(self.output.exists())
        manifest.write_text("<Database/>", encoding="utf-16")
        self.assertEqual(self.compile().returncode, 0)
        self.assertFalse((self.output / manifest.name).exists())
        self.assertEqual(self.verify().returncode, 0)
        manifest.write_bytes(b"<Database>")
        checked = self.verify()
        self.assertNotEqual(checked.returncode, 0)
        report = json.loads(checked.stdout)
        self.assertEqual((report["plain_xml"], report["verified"]), (0, 1))
        self.assertIn("DBList.xml", report["errors"][0])

    def test_four_byte_manifests_stay_raw_at_both_public_entries(self):
        from codecs import BOM_UTF32_BE, BOM_UTF32_LE
        from compile_sbf4 import plain_receipt

        items = [("DBList.xml", "utf-32-le", BOM_UTF32_LE, "UTF-32"),
                 ("StageList.xml", "utf-32-be", BOM_UTF32_BE, "UTF-32"),
                 ("ItemList.xml", "utf-32-le", b"", "UTF-32LE"),
                 ("QuestList.xml", "utf-32-be", b"", "UTF-32BE")]
        original = {}
        for name, codec, marker, declared in items:
            xml = f'<?xml version="1.0" encoding="{declared}"?><List value="目录"/>'
            data = marker + xml.encode(codec)
            (self.source / name).write_bytes(data)
            original[name] = data
        self.assertEqual(self.compile().returncode, 0)
        proof = self.verify()
        self.assertEqual(proof.returncode, 0)
        report = json.loads(proof.stdout)
        self.assertEqual((report["plain_xml"], report["verified"], report["errors"]), (4, 0, []))
        for name, data in original.items():
            src = self.source / name
            self.assertEqual(src.read_bytes(), data)
            self.assertFalse((self.output / name).exists())
            self.assertEqual(plain_receipt(src, self.source)["source_sha256"], sha256(data).hexdigest())

    def test_plain_receipts_never_borrow_a_compiled_xml_repair(self):
        from codecs import BOM_UTF32_LE
        from compile_sbf4 import plain_receipt

        manifest = self.source / "DBList.xml"
        self.output.mkdir()
        wrong = '<?xml version="1.0" encoding="UTF-32BE"?><root/>'.encode("utf-32-le")
        invalid = [BOM_UTF32_LE + wrong, b"<root><!--deco--dash--></root>",
                   b'<?xml version="1.0" encoding="NO_SUCH_CODEC"?><root/>']
        for raw in invalid:
            with self.subTest(byte_count=len(raw)):
                manifest.write_bytes(raw)
                row = plain_receipt(manifest, self.source)
                self.assertEqual((row["status"], row["source_sha256"]), ("failed", sha256(raw).hexdigest()))
                checked = self.verify()
                self.assertNotEqual(checked.returncode, 0)
                self.assertEqual(json.loads(checked.stdout)["plain_xml"], 0)
                self.assertFalse((self.output / manifest.name).exists())

    def test_same_size_source_edits_reject_mixed_generation(self):
        import sbf4_roundtrip_verify as verifier

        sample = self.source / "sample.xml"
        manifest = self.source / "DBList.xml"
        sample.write_bytes(b"<root><!--row A--><v type='int' value='2'/></root>")
        manifest.write_bytes(b"<root><!--row A--></root>")
        receipt = self.root / "staged.json"
        original_verify = verifier.verify_tree

        def edit_sources_then_verify(source, staged):
            for path in (sample, manifest):
                stamp = path.stat()
                prior = path.read_bytes()
                path.write_bytes(prior.replace(b"row A", b"row B"))
                os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                self.assertEqual((path.stat().st_size, path.stat().st_mtime_ns),
                                 (len(prior), stamp.st_mtime_ns))
            return original_verify(source, staged)

        with patch.object(verifier, "verify_tree", edit_sources_then_verify):
            code = compiler.run_batch(self.source, self.output, 1, complete=True, receipt=receipt)
        self.assertNotEqual(code, 0, "typed-equivalent source edits must not publish a stale receipt")
        self.assertFalse(self.output.exists())
        report = json.loads(receipt.read_bytes())
        self.assertFalse(report["published_complete_overlay"])
        self.assertEqual(sorted(report["final_readback_errors"]), [
            "source bytes changed after staging: DBList.xml", "source bytes changed after staging: sample.xml",
        ])
        self.assertEqual(self.compile().returncode, 0)
        self.assertEqual(self.verify().returncode, 0)

    def test_late_receipt_conflict_preserves_other_receipt_and_no_overlay(self):
        import sbf4_roundtrip_verify as verifier
        (self.source / "sample.xml").write_bytes(b"<root><v type='int' value='2'/></root>")
        receipt, original_verify = self.root / "conflict.json", verifier.verify_tree
        def verify(source, staged):
            report = original_verify(source, staged)
            receipt.write_bytes(b"existing external receipt")
            return report
        with patch.object(verifier, "verify_tree", verify), self.assertRaises(FileExistsError):
            compiler.run_batch(self.source, self.output, 1, True, receipt)
        self.assertFalse(self.output.exists(), "receipt failure left an unreceipted overlay")
        self.assertEqual(receipt.read_bytes(), b"existing external receipt")

    def test_new_plain_source_is_not_an_implicit_member_of_the_staged_batch(self):
        import sbf4_roundtrip_verify as verifier

        (self.source / "sample.xml").write_bytes(b"<root><v type='int' value='2'/></root>")
        receipt = self.root / "staged.json"
        readback = verifier.verify_tree

        def add_manifest(source, staged):
            (source / "DBList.xml").write_bytes(b"<root/>")
            return readback(source, staged)

        with patch.object(verifier, "verify_tree", add_manifest):
            code = compiler.run_batch(self.source, self.output, 1, complete=True, receipt=receipt)
        self.assertNotEqual(code, 0)
        self.assertFalse(self.output.exists())
        self.assertEqual(json.loads(receipt.read_bytes())["final_readback_errors"],
                         ["source appeared after staging: DBList.xml"])


if __name__ == "__main__":
    unittest.main()
