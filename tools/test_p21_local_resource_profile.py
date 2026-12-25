# 职责：用自有隔离目录验证资源挂载重定位，以及安装和回滚是否保留玩家之后的修改。
# 入口：本文件或 unittest；呼叫启动器的 PrepareResourceProfile，不启动游戏。
# 不变量：保留已有相邻资源和原 XML，仅重定位实际存在的松散目录或成对资源包。
# 验证：在 Windows PowerShell 上运行，断言缺包、已有布局、原文保护及多次建档隔离。
from pathlib import Path
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from common import p18_files
import xml.etree.ElementTree as ET

LAUNCHER = Path(__file__).resolve().parents[1] / "kritika_test/start-local-game.ps1"
SOURCE = b"""<?xml version="1.0" encoding="utf-8"?>
<config><resource><path_1 value="../Resource/AppleMain"/>
<path_2 value="../Resource/Common/Script"/><path_3 value="../Resource/DummyRdb"/>
<path_4 value="fast_overlay"/></resource><window><title value="Untouched"/></window></config>"""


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
