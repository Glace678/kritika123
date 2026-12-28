# 职责：用自有隔离目录验证资源挂载重定位，以及安装和回滚是否保留玩家之后的修改。
# 入口：本文件或 unittest；呼叫启动器的 PrepareResourceProfile，不启动游戏。
# 不变量：保留已有相邻资源和原 XML，仅重定位实际存在的松散目录或成对资源包。
# 验证：在 Windows PowerShell 上运行，断言缺包、已有布局、原文保护及多次建档隔离。
from pathlib import Path
from types import SimpleNamespace
import sys
import json
import hashlib
import zipfile
import sqlite3
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from common import p18_files, p18_language, p18_shaders
import xml.etree.ElementTree as ET

LAUNCHER = Path(__file__).resolve().parents[1] / "kritika_test/start-local-game.ps1"
SOURCE = b"""<?xml version="1.0" encoding="utf-8"?>
<config><resource><path_1 value="../Resource/AppleMain"/>
<path_2 value="../Resource/Common/Script"/><path_3 value="../Resource/DummyRdb"/>
<path_4 value="fast_overlay"/></resource><window><title value="Untouched"/></window></config>"""


@unittest.skipUnless(os.name == "nt", "Windows verification paths")
class VerificationScratchTest(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.base = Path(area.name)
        self.workspace = self.base / "workspace"
        self.client = self.workspace / "kritika123"
        self.client.mkdir(parents=True)
        self.catalog = self.base / "catalog"
        self.catalog.mkdir()
        self.parent = self.base / "scratch with spaces"
        self.parent.mkdir()
        self.args = SimpleNamespace(workspace=self.workspace, catalog=self.catalog,
                                    output=self.workspace / "p22-validation/verify-fixture", quick=True)

    def run_cli(self, *extra):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        from kritika_ctl import main
        from common import p18_qa

        words = ["verify-all", "--win11-workspace", str(self.workspace), "--catalog", str(self.catalog), *extra]
        buffer = StringIO()
        pair = ({"server": self.workspace / "kritika_zero", "client": self.client}, p18_qa.WINCLOUD_LINT_BASES)
        with patch.object(p18_qa, "CLIENT", self.client), patch.object(p18_qa, "lint_pair", return_value=pair):
            with redirect_stdout(buffer), redirect_stderr(buffer):
                code = main(words)
        return code, buffer.getvalue()

    def test_operator_plan_and_native_switches(self):
        scratch = str(self.parent)
        code, printed = self.run_cli("--plan", "--scratch-root", scratch, "--current-python")
        self.assertEqual(code, 0, printed)
        plan = json.loads(printed)
        self.assertEqual(plan["status"], "plan_only_not_run")
        self.assertEqual(plan["child_scratch_parent"], scratch)
        self.assertEqual(Path(plan["python_path"]).resolve(), Path(sys.executable).resolve())
        self.assertEqual(list(self.parent.iterdir()), [])

        with patch("common.p18_qa.subprocess.run", return_value=SimpleNamespace(returncode=2)) as native:
            code, printed = self.run_cli("--scratch-root", scratch, "--current-python")
        self.assertEqual(code, 2, printed)
        command = native.call_args.args[0]
        self.assertTrue(command[command.index("-File") + 1].endswith("WIN11_ONECLICK_VERIFY.ps1"))
        self.assertEqual(command[command.index("-ScratchRoot") + 1], scratch)
        self.assertEqual(command[command.index("-PythonPath") + 1], sys.executable)
        self.assertNotIn("-Quick", command)
        for invalid in (self.workspace, self.client, self.catalog):
            code, printed = self.run_cli("--plan", "--scratch-root", str(invalid))
            self.assertNotEqual(code, 0, printed)
        code, printed = self.run_cli("--plan")
        self.assertEqual(code, 0, printed)
        self.assertNotIn("child_scratch_parent", json.loads(printed))

    def test_private_child_temp_and_durable_receipt(self):
        from win22_verify import Run, selected_process_scratch

        sentinel = self.parent / "operator-note.txt"
        sentinel.write_text("leave untouched", encoding="utf8")
        with selected_process_scratch(self.parent, self.workspace, self.catalog) as scratch:
            run = Run(self.args, scratch)
            child = "import sys,tempfile; sys.stdout.buffer.write(tempfile.gettempdir().encode('utf8'))"
            self.assertTrue(run.step("W01", "scope", [sys.executable, "-B", "-c", child]))
            actual = (run.out / "scope.out").read_text(encoding="utf8").strip()
            self.assertEqual(Path(actual).resolve(), scratch)
            self.assertEqual(Path(run.child_env["KRITIKA_VERIFY_BROWSER_SCRATCH"]), scratch)
            self.assertEqual(scratch.parent, self.parent)
            (scratch / "owned-child-temp").touch()
        self.assertFalse(scratch.exists())
        self.assertEqual(sentinel.read_text(encoding="utf8"), "leave untouched")
        self.assertTrue((run.out / "verification.json").is_file())

    def test_default_and_invalid_new_targets(self):
        from win22_verify import Run, selected_process_scratch

        with selected_process_scratch(None, self.workspace, self.catalog) as scratch:
            run = Run(self.args, scratch)
        self.assertEqual(run.process_temp, run.out / ".owned-process-temp")
        for path in (self.workspace, self.client, self.catalog):
            with self.subTest(path=path), self.assertRaises(ValueError):
                with selected_process_scratch(path, self.workspace, self.catalog):
                    self.fail("verification workspace or source selected as temporary parent")
        with self.assertRaises(FileNotFoundError):
            with selected_process_scratch(self.base / "missing", self.workspace, self.catalog):
                self.fail("missing directory accepted")

    def test_exception_removes_only_the_new_private_directory(self):
        from win22_verify import selected_process_scratch

        sibling = self.parent / "existing"
        sibling.mkdir()
        with self.assertRaisesRegex(RuntimeError, "fixture failure"):
            with selected_process_scratch(self.parent, self.workspace, self.catalog) as scratch:
                (scratch / "owned-partial-output").touch()
                raise RuntimeError("fixture failure")
        self.assertFalse(scratch.exists())
        self.assertEqual(list(self.parent.iterdir()), [sibling])


@unittest.skipUnless(os.name == "nt", "Windows launcher")
class LocalResourceProfileTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "client"
        self.root.mkdir()
        shutil.copyfile(LAUNCHER, self.root / LAUNCHER.name)
        (self.root / "systemconfig.xml").write_bytes(SOURCE)

    def profile(self):
        p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                            str(self.root / LAUNCHER.name), "-PrepareResourceProfile"],
                           cwd=self.root, capture_output=True, text=True, check=True, timeout=40)
        return self.root / p.stdout.strip()

    def test_standalone_archive_and_loose_mounts(self):
        (self.root / "resource/AppleMain").mkdir(parents=True)
        common = self.root / "resource/Common"
        common.mkdir()
        (common / "Script.alp").touch()
        (common / "Script.alph").touch()
        profile = self.profile()
        self.assertNotEqual(profile.name, "systemconfig.xml")
        root = ET.parse(profile).getroot()
        self.assertEqual([e.get("value") for e in root.find("resource")],
                         ["resource/AppleMain", "resource/Common/Script",
                          "../Resource/DummyRdb", "fast_overlay"])
        self.assertEqual(root.find("window/title").get("value"), "Untouched")
        self.assertNotEqual(profile, self.profile())
        self.assertEqual((self.root / "systemconfig.xml").read_bytes(), SOURCE)

    def test_keep_existing_sibling_and_reject_partial_archive(self):
        (self.root.parent / "Resource/AppleMain").mkdir(parents=True)
        (self.root / "resource/AppleMain").mkdir(parents=True)
        common = self.root / "resource/Common"
        common.mkdir()
        (common / "Script.alp").touch()
        self.assertEqual(self.profile().name, "systemconfig.xml")
        self.assertEqual((self.root / "systemconfig.xml").read_bytes(), SOURCE)


class CorruptedLanguageSink:
    def __init__(self, stream, path, opener):
        self.stream = stream
        self.path = path
        self.opener = opener

    def __enter__(self):
        return self.stream

    def __exit__(self, *failure):
        self.close()

    def write(self, data):
        return self.stream.write(data)

    def close(self):
        self.stream.close()
        with self.opener(self.path, "wb") as target:
            target.write(b"wrong actual extracted bytes")


class ResourceInstallTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.root = self.work / "game"
        (self.root / "kritika_test").mkdir(parents=True)
        self.backups = self.work / "backups"
        self.names = ["kritika_test/ItemName_en-us", "kritika_test/PatchConfig.ini"]
        self.sources = {}
        for name in self.names:
            source = self.work / Path(name).name
            source.write_bytes(b"selected")
            (self.root / name).write_bytes(b"original")
            self.sources[name] = source

    def install(self):
        return p18_files.install(self.root, self.backups, self.sources, apply=True)

    def verify(self, first, last, status):
        actual = [(self.root / name).read_bytes() for name in self.names]
        self.assertEqual(actual, [first, last])
        receipt = next(self.backups.glob("*/P18_RESTORE.json"))
        state = json.loads(receipt.read_bytes())
        self.assertEqual(state["status"], status)
        return state

    def test_normal_apply_preview_restore(self):
        receipt = self.install()
        self.verify(b"selected", b"selected", "installed")
        self.assertEqual(p18_files.rollback(self.root, receipt["backup"])["mode"], "preview")
        p18_files.rollback(self.root, receipt["backup"], apply=True)
        self.verify(b"original", b"original", "restored")

    def test_wrong_staged_bytes_never_replace_selection(self):
        original_copy = p18_files.copy_planned

        def corrupt_selected(source, output, expected):
            original_copy(source, output, expected)
            if source == self.sources[self.names[1]]:
                output.seek(0)
                output.write(b"wrong actual staged bytes")
                output.truncate()
                output.flush()
                os.fsync(output.fileno())

        with patch.object(p18_files, "copy_planned", corrupt_selected):
            with self.assertRaises(OSError):
                self.install()
        self.verify(b"original", b"original", "restored")

    def test_language_member_checks_written_bytes(self):
        content = b"synthetic approved font bytes"
        member = "FontConfig_en-US.txt"
        archive_path = self.work / "synthetic-language.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr(member, content)
        expected = {"name": member, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
        good = self.work / "approved.txt"
        with zipfile.ZipFile(archive_path) as archive:
            self.assertEqual(p18_language.pack_entry(archive, expected, good), content)
        self.assertEqual(good.read_bytes(), content)

        target = self.work / "corrupt.txt"
        opener = Path.open

        def selected_open(path, *args, **kwargs):
            output = opener(path, *args, **kwargs)
            if path == target and args == ("xb",):
                return CorruptedLanguageSink(output, path, opener)
            return output

        with patch.object(Path, "open", selected_open), zipfile.ZipFile(archive_path) as archive:
            with self.assertRaisesRegex(ValueError, "staged language member checksum mismatch"):
                p18_language.pack_entry(archive, expected, target)
        self.assertEqual(target.read_bytes(), b"wrong actual extracted bytes")

    def test_approved_package_bytes_remain_bound(self):
        package = self.work / "shader-package"
        asset = package / "shaders/cel.dxil"
        asset.parent.mkdir(parents=True)
        asset.write_bytes(b"synthetic approved asset")
        row = {"path": "shaders/cel.dxil", "bytes": asset.stat().st_size,
               "sha256": p18_files.digest(asset)}
        manifest = package / p18_shaders.INDEX
        manifest.write_text(json.dumps({"format": "KRITIKA-P18-ASSETS-1",
                                        "kind": "authored-shader-outputs", "files": [row]}), "utf-8")
        expected = p18_files.digest(manifest)
        target = self.root / "kritika_test/p18_assets/shaders/cel.dxil"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"previous local asset")
        original = p18_shaders.validated_assets

        def changed(package, metadata):
            valid = original(package, metadata)
            asset.write_bytes(b"wrong package bytes")
            return valid

        with patch.object(p18_shaders, "validated_assets", changed):
            with self.assertRaisesRegex(ValueError, "approved resource bytes changed"):
                p18_shaders.install_package(self.root, package, expected, self.backups, True)
        self.assertEqual(target.read_bytes(), b"previous local asset")
        asset.write_bytes(b"synthetic approved asset")
        result = p18_shaders.install_package(self.root, package, expected, self.backups, True)
        self.assertEqual(target.read_bytes(), b"synthetic approved asset")
        p18_files.rollback(self.root, result["backup"], True)
        self.assertEqual(target.read_bytes(), b"previous local asset")

    def language_package(self):
        locale = "en-us"
        workspace = self.work / "language-fixture"
        workspace.mkdir()
        font = workspace / "FontConfig_en-us.txt"
        font.write_bytes(b'[FontConfig "en-us"]\ntr "fixture" = "approved"\n')
        items = workspace / "ItemName_en-us"
        with sqlite3.connect(items) as db:
            db.execute("CREATE TABLE names(id TEXT, name TEXT)")
        db.close()
        package = self.work / "language.zip"
        with zipfile.ZipFile(package, "w") as archive:
            archive.write(font, font.name)
            archive.write(items, items.name)
        entry = lambda path: {"name": path.name, "bytes": path.stat().st_size,
                              "sha256": p18_files.digest(path)}
        return package, {locale: {"archive": entry(package), "font": entry(font), "items": entry(items)}}

    def test_approved_language_bytes_remain_bound(self):
        package, catalog = self.language_package()
        selection = self.root / "kritika_test/PatchConfig.ini"
        selection.write_bytes(b"[Language]\nCurrent=zh-hans\n")
        before = selection.read_bytes()
        item_target = self.root / "kritika_test/ItemName_en-us"
        item_before = item_target.read_bytes()
        original = p18_language.validate

        def changed(package, locale, folder):
            valid = original(package, locale, folder)
            (folder / catalog[locale]["font"]["name"]).write_bytes(b"wrong extracted font")
            return valid

        with patch.object(p18_language, "manifest", return_value=catalog):
            with patch.object(p18_language, "validate", changed):
                with self.assertRaisesRegex(ValueError, "approved resource bytes changed"):
                    p18_language.switch(self.root, package, "en-us", self.backups, True)
            self.assertEqual(selection.read_bytes(), before)
            self.assertEqual(item_target.read_bytes(), item_before)
            result = p18_language.switch(self.root, package, "en-us", self.backups, True)
        self.assertIn(b"Current=en-us", selection.read_bytes())
        p18_files.rollback(self.root, result["backup"], True)
        self.assertEqual(selection.read_bytes(), before)
        self.assertEqual(item_target.read_bytes(), item_before)

    def change_after_plan(self, file):
        create_backup = p18_files.new_backup

        def finish_backup(*args):
            folder = create_backup(*args)
            file.write_bytes(b"player edit")
            return folder

        with patch.object(p18_files, "new_backup", finish_backup):
            with self.assertRaises((ValueError, OSError)):
                self.install()

    def test_changed_source_never_commits_and_first_resource_recovers(self):
        self.change_after_plan(self.sources[self.names[1]])
        self.verify(b"original", b"original", "restored")

    def test_changed_player_selection_survives_and_first_resource_recovers(self):
        self.change_after_plan(self.root / self.names[1])
        self.verify(b"original", b"player edit", "restored")

    def test_edit_to_first_installed_file_is_preserved_and_diagnosed(self):
        save = p18_files.journal

        def player_edits_before_completion(folder, state):
            if state["status"] == "installed":
                (self.root / self.names[0]).write_bytes(b"player edit")
                raise OSError("completion receipt unavailable")
            save(folder, state)

        with patch.object(p18_files, "journal", player_edits_before_completion):
            with self.assertRaisesRegex(OSError, "completion receipt unavailable"):
                self.install()
        state = self.verify(b"player edit", b"original", "needs_review")
        self.assertIn(self.names[0], state["restore_errors"][0])

    def test_failed_completion_receipt_compensates_both_real_files(self):
        save = p18_files.journal

        def fail_at_completion(folder, state):
            if state["status"] == "installed":
                raise OSError("completion receipt unavailable")
            save(folder, state)

        with patch.object(p18_files, "journal", fail_at_completion):
            with self.assertRaisesRegex(OSError, "completion receipt unavailable"):
                self.install()
        self.verify(b"original", b"original", "restored")


if __name__ == "__main__":
    unittest.main()
