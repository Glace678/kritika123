# 【职责】用玩家实际调用的批处理入口核验明文索引和空目录拒收。
# 【输入输出】临时合成的 XML → 编译器与独立回读器的退出码和报告。
# 【不变量】原 XML 不修改，失败不发布目录，合法索引保留为明文。
# 【运行】python tools/tests_p19/sbf4_manifest_gate.py；不依赖商业资源。
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[2] / "kritika_test/tools"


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


if __name__ == "__main__":
    unittest.main()
