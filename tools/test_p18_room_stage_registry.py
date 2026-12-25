"""【模块职责】验证普通目录与旧压缩包的注册表、文件身份和输出保护。
【上游入口与下游输出】直接调用用户入口，检查报告、ID 文件与错误退出码。
【线程模型与不变量】每个例子使用独立临时目录，不读用户档案。
【安全修改指南】增加用例时保持归档与散装内容一致，不用模拟值替代实际字节。
"""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parent
DB = "Common/Database/DBList.xml"
REG = "Common/Database/StageList.xml"
ENTRY = "Common/Database/Stage/Entry.xml"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RegistryInputs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.resource = self.folder / "Resource"
        for name, xml in {
            DB: "<allm><DatabaseList><ref value='/Database/StageList.xml'/></DatabaseList></allm>",
            REG: "<allm><StageList><item type='resource' value='/Database/Stage/Entry.xml'/></StageList></allm>",
            ENTRY: "<allm><Stage><item><Id value='Ep01Stage01'/><Sectors><item><Id value='One'/>"
                   "</item></Sectors></item></Stage></allm>",
        }.items():
            path = self.resource / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(xml, encoding="utf-8")

    def directory(self):
        return ["--resource-dir", str(self.resource), "--registry-sha256", digest(self.resource / REG)]

    def run_cli(self, label, args, *, direct=False):
        entry = [TOOLS / "p18_room_stage_registry.py"] if direct else [TOOLS / "kritika_ctl.py", "stage-registry"]
        ids, out = self.folder / (label + ".txt"), self.folder / (label + ".json")
        result = subprocess.run([sys.executable, "-B", *entry, *args, "--ids", ids, "--out", out],
                                capture_output=True, text=True, encoding="utf-8")
        return result, ids, out

    def test_both_real_entrypoints_preserve_archive_results(self):
        import zstandard

        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as bundle:
            for source in (DB, REG, ENTRY):
                name = "Resource/" + source
                data = (self.resource / source).read_bytes()
                member = tarfile.TarInfo(name)
                member.size = len(data)
                bundle.addfile(member, io.BytesIO(data))
        archive = self.folder / "stock.tar.zst"
        archive.write_bytes(zstandard.ZstdCompressor().compress(buffer.getvalue()))
        first, ids, report = self.run_cli("directory", [*self.directory(), "--require-complete"])
        second, older_ids, older = self.run_cli("archive", [str(archive), digest(archive)], direct=True)
        self.assertEqual((first.returncode, second.returncode), (0, 0), first.stderr + second.stderr)
        self.assertEqual(ids.read_bytes(), older_ids.read_bytes())
        self.assertEqual(report.read_bytes(), older.read_bytes())
        values = json.loads(report.read_bytes())
        self.assertEqual((values["selected_stage"], values["enumerated_sector_fields"]), ("Ep01Stage01", 1))

    def test_incomplete_changed_or_missing_table_never_claims_completion(self):
        reg = self.resource / REG
        reg.write_text(reg.read_text().replace("</StageList>", "<item type='resource' "
                       "value='/Database/Stage/Absent.xml'/></StageList>"), encoding="utf-8")
        listed, _, out = self.run_cli("partial", self.directory())
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(json.loads(out.read_bytes())["missing_files"], 1)
        wanted = self.directory()
        for tag, args, message in (("strict", [*wanted, "--require-complete"], "incomplete"),
                                   ("changed", [*wanted, "--expected-source-set", "0" * 64], "source set SHA-256"),
                                   ("registry", [*wanted[:-1], "0" * 64], "StageList.xml SHA-256")):
            result, ids, report = self.run_cli(tag, args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
            self.assertFalse(ids.exists() or report.exists())
        (self.resource / DB).unlink()
        result, ids, report = self.run_cli("missing", wanted)
        self.assertIn("DBList.xml", result.stderr)
        self.assertFalse(ids.exists() or report.exists())

    def test_never_overwrites_an_existing_receipt(self):
        first, ids, out = self.run_cli("repeat", self.directory())
        self.assertEqual(first.returncode, 0, first.stderr)
        before = ids.read_bytes(), out.read_bytes()
        second, _, _ = self.run_cli("repeat", self.directory())
        self.assertNotEqual(second.returncode, 0)
        self.assertEqual(before, (ids.read_bytes(), out.read_bytes()))


if __name__ == "__main__":
    unittest.main()
