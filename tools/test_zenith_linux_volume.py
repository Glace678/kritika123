# 【模块职责】验证大小写与分隔符查询、歧义拒绝，以及真实 CHD 缓存的逐项摘要。
# 【上游入口与下游输出】只用临时生成的目录和文件；运行测试无需实际游戏资源与账号。
# 【线程模型与不变量】每项测试私有临时目录。链接指向同一临时目录也必须拒绝。
# 【安全修改指南（供人类与轻量 AI 阅读）】保留名称冲突、摘要变化和不合法多级目录的反例。

from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from zenith_linux_volume import CachedNames, folded, loose_bytes, names
from zenith_linux_fold import cache_keys, measure, SPELLINGS, variant

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kritika_client_toolkit.fast_streaming.chd_pack import ResourceCache, stage_pack


class Names(unittest.TestCase):
    def test_fold(self):
        self.assertEqual(folded("界面\\Aa/Bb.DATA"), "界面/aa/bb.data")
        self.assertEqual(folded("Straße/Filter"), "strasse/filter")
        for path in ["", ".", "/", "/v", "v//a", "..", "A/./B", "v/./", "a:\x00", "a/\x7f", "b/c.", "v/ .."]:
            with self.assertRaises(ValueError):
                folded(path)

    def test_no_ambiguous_keys(self):
        for twin in ("Straße/B", "STRASSE/b", "strasse\\B"):
            with self.assertRaisesRegex(ValueError, "collision"):
                names(["Straße/B", twin])

    def test_spelling(self):
        self.assertEqual(variant("a/1bc", "alternating"), "A/1bC")
        self.assertEqual(variant("a/1bc", "backslash"), "a\\1Bc")
        self.assertEqual(variant("a/1bc", "upper"), "A/1BC")


@unittest.skipUnless(sys.platform.startswith("linux"), "directory-fd tests need Linux")
class Loose(unittest.TestCase):
    def setUp(self):
        area = TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name).resolve()
        self.folder = self.root / "Common"
        self.folder.mkdir()
        self.file = self.folder / "Data.XML"
        self.file.write_bytes(b"sample")

    def test_independent_descriptor(self):
        for key in ("common/DATA.xml", "cOmMON\\dAtA.XML", "Common/Data.XML"):
            self.assertEqual(loose_bytes(self.root, key, 6), b"sample")
            with self.assertRaises(ValueError):
                loose_bytes(self.root, key, 5)

    def test_ambiguity(self):
        (self.folder / "data.xml").write_bytes(b"other")
        with self.assertRaises(ValueError):
            loose_bytes(self.root, "Common/Data.XML", 6)
        (self.root / "common").mkdir()
        with self.assertRaises(ValueError):
            loose_bytes(self.root, "COMMON/Data.XML", 6)

    def test_links_and_fifo(self):
        (self.root / "a").symlink_to(self.folder, target_is_directory=True)
        (self.root / "b").symlink_to(self.file)
        os.mkfifo(self.root / "pipe")
        for key in ("a/Data.Xml", "b", "PIPE", "common"):
            with self.assertRaises((ValueError, OSError)):
                loose_bytes(self.root, key, 6)


class Pack(unittest.TestCase):
    def test_real_cached_sources(self):
        with TemporaryDirectory() as folder:
            target = Path(folder)
            original = {"menus/font.xml": b"sheet", "bars/guard.mesh": b"texture" * 70, "地图/a.bin": bytes(100)}
            files = {}
            for index, (key, value) in enumerate(original.items()):
                files[key] = target / str(index)
                files[key].write_bytes(value)
            location = target / "pack"
            stage_pack(files, {}, location, "stored")
            digest = sha256((location / "keys.txt").read_bytes()).hexdigest()
            with self.assertRaisesRegex(ValueError, "digest"):
                cache_keys(location, "wrong")
            real = cache_keys(location, digest)
            self.verify(original, real, location)

    def verify(self, original, real, location):
        rows = []
        for key, value in sorted(original.items()):
            rows.append([key, len(value), sha256(value).hexdigest()])
        raw = json.dumps(rows, ensure_ascii=True, separators=(",", ":")).encode()
        expected = sha256(raw).hexdigest()
        with ResourceCache(location) as cache:
            volume = CachedNames(cache, real)
            self.assertEqual(volume.read("BARS\\GUARD.mesh"), original["bars/guard.mesh"])
            with self.assertRaises(KeyError):
                volume.read("bars/other.mesh")
            for mode in SPELLINGS:
                self.assertEqual(measure(cache, real, mode, expected)["records"], 3)
            with self.assertRaisesRegex(ValueError, "payloads"):
                measure(cache, real, "upper", "wrong")


if __name__ == "__main__":
    unittest.main()
