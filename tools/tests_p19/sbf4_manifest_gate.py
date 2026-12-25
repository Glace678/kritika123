# 【职责】用玩家实际调用的批处理入口核验明文索引和空目录拒收。
# 【输入输出】临时合成的 XML → 编译器与独立回读器的退出码和报告。
# 【不变量】原 XML 不修改，失败不发布目录，合法索引保留为明文。
# 【运行】python tools/tests_p19/sbf4_manifest_gate.py；不依赖商业资源。
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[2] / "kritika_test/tools"
sys.path.insert(0, str(TOOLS))


class FullXmlGate(unittest.TestCase):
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

    def test_same_size_source_edits_reject_mixed_generation(self):
        import compile_sbf4 as compiler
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

    def test_new_plain_source_is_not_an_implicit_member_of_the_staged_batch(self):
        import compile_sbf4 as compiler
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
