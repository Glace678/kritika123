"""【职责】对照发货档位、生成器与硬件矩阵的前后台限帧。
【上游】已有十二份 XML 和登记过的配置目录。
【不变量】原档案不改，仿真不等于实机设备跑分。
【复核】在客户端运行本文件。
"""

import codecs
import json
import os
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from xml.etree import ElementTree as ET

from p9_profile_builder import PROFILES, build, specify_eco, update_gpu

ROOT = Path(__file__).resolve().parents[1]
PROFILES_DIR = ROOT / "kritika_test" / "profiles"


def rates(root):
    tags = ("ForegroundMaxFrameRate", "BackgroundMaxFrameRate")
    return tuple(int(root.find("Option/" + tag).get("value")) for tag in tags)


class ShippedProfileRates(unittest.TestCase):
    def test_generated_and_advertised_rates_match_shipped_xml(self):
        template = (PROFILES_DIR / "p6/handheld-60hz-eco.xml").read_bytes()
        catalog = json.loads((ROOT / "docs/ENGINE_CONFIG_CATALOG.json").read_text("utf-8-sig"))
        plans = json.loads((PROFILES_DIR / "p9/hardware-matrix.json").read_text("utf8"))
        self.assertEqual(set(plans), set(PROFILES))
        for name, values in PROFILES.items():
            with self.subTest(profile=name):
                shipped = rates(ET.parse(PROFILES_DIR / "p9" / (name + ".xml")).getroot())
                generated = rates(ET.fromstring(specify_eco(template, catalog, name, values)))
                self.assertEqual(generated, shipped)
                self.assertEqual((plans[name]["foreground"], plans[name]["background"]), shipped)


class ProfilePublication(unittest.TestCase):
    def test_vendor_table_endianness_preserves_all_rows(self):
        raw = (ROOT / "kritika_test/fast_overlay/PerformanceStateReferenceTable.xml").read_bytes()
        expected = update_gpu(raw)
        for codec, mark in (("utf-16-le", codecs.BOM_UTF16_LE), ("utf-16-be", codecs.BOM_UTF16_BE)):
            with self.subTest(codec=codec):
                converted = mark + raw.decode("utf-8-sig").encode(codec)
                self.assertEqual(update_gpu(converted), expected)

    def test_comments_and_neighboring_tables_are_not_vendor_closures(self):
        note = b"<!-- archived </AMD> and <Etc/> -->"
        neighbor = b"<other><AMD></AMD><Etc/><Nvidia/></other>"
        raw = b"<allm><table>" + note + b"<AMD></AMD><Etc/><Nvidia/></table>" + neighbor + b"</allm>"
        updated, counts = update_gpu(raw)
        self.assertIn(note, updated)
        self.assertIn(neighbor, updated)
        table = ET.fromstring(updated)[0]
        for name, count in counts.items():
            self.assertGreater(count, 0)
            self.assertEqual(len(table.find(name)), count)
        self.assertEqual(update_gpu(updated)[0], updated)

    def test_empty_vendor_tag_preserves_quoted_delimiters(self):
        raw = b'<allm><table><AMD label="a>b" /><Etc/><Nvidia/></table></allm>'
        expected, stats = update_gpu(raw.replace(b'<AMD label="a>b" />', b'<AMD label="a>b" ></AMD>'))
        self.assertEqual(update_gpu(raw), (expected, stats))
        self.assertIn(b'<AMD label="a>b" >', expected)

    def test_duplicate_registered_vendor_is_rejected(self):
        raw = b"<allm><table><AMD/><AMD/><Etc/><Nvidia/></table></allm>"
        with self.assertRaisesRegex(ValueError, "ambiguous vendor AMD"):
            update_gpu(raw)

    @unittest.skipUnless(os.name == "nt", "requires real Windows file sharing")
    def test_unchanged_open_output_does_not_require_replacement(self):
        import ctypes
        from ctypes import wintypes
        from p9_profile_builder import publish_file

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                       wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        with TemporaryDirectory(prefix="p9-active-profile-") as directory:
            path = Path(directory) / "component.xml"
            publish_file(path, b"<profile/>")
            original = path.stat()
            # FILE_SHARE_READ lets the ordinary consumer read, but not replace, its live profile.
            handle = kernel.CreateFileW(str(path), 0x80000000, 1, None, 3, 0x80, None)
            self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
            try:
                publish_file(path, b"<profile/>")
                with self.assertRaises(PermissionError):
                    publish_file(path, b"<changed/>")
                self.assertEqual(path.read_bytes(), b"<profile/>")
                self.assertEqual(path.stat().st_mtime_ns, original.st_mtime_ns)
                self.assertEqual(list(path.parent.iterdir()), [path])
            finally:
                self.assertTrue(kernel.CloseHandle(handle))
            publish_file(path, b"<changed/>")
            self.assertEqual(path.read_bytes(), b"<changed/>")

    def test_bad_second_vendor_table_leaves_all_existing_outputs_unchanged(self):
        raw = b"<allm><table><Etc></Etc><AMD></AMD><Nvidia></Nvidia></table></allm>"
        catalog = json.loads((ROOT / "docs/ENGINE_CONFIG_CATALOG.json").read_text("utf-8-sig"))
        with TemporaryDirectory(prefix="p9-profile-") as directory:
            root = Path(directory)
            inputs = {
                "profiles/p6/handheld-60hz-eco.xml": (PROFILES_DIR / "p6/handheld-60hz-eco.xml").read_bytes(),
                "fast_overlay_turbo/PerformanceStateReferenceTable.xml": raw,
                "fast_overlay/PerformanceStateReferenceTable.xml": b"<allm><table><AMD></AMD></table></allm>",
                "profiles/p9/hardware-matrix.json": b"previous completed matrix",
            }
            for name, data in inputs.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "missing vendor"):
                build(root, catalog)
            saved = {path.relative_to(root).as_posix(): path.read_bytes()
                     for path in root.rglob("*") if path.is_file()}
            self.assertEqual(saved.keys(), inputs.keys())
            for name, data in inputs.items():
                self.assertEqual(saved[name], data, name)


if __name__ == "__main__":
    unittest.main()
