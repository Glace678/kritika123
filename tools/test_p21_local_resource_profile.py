# 职责：用独立目录验证客户端资源挂载路径重定位。
# 入口：本文件或 unittest；呼叫启动器的 PrepareResourceProfile，不启动游戏。
# 不变量：保留已有相邻资源和原 XML，仅重定位实际存在的松散目录或成对资源包。
# 验证：在 Windows PowerShell 上运行，断言缺包、已有布局、原文保护及多次建档隔离。
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()
