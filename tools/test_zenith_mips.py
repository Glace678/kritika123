# 【模块职责】用双精度独立卷积和真实 DXT 解码器复验离线预烘工具。
# 【上游入口与下游输出】合成 RGBA8 和合法 DDS 走原生进程及正式 CLI；断言不改首层、定位缺损、拒绝未授权颜色。
# 【线程模型与不变量】输入只在隔离临时目录生成；保留未预乘 alpha 的负例与奇数相位误差报告。
# 【安全修改指南（供人类与轻量 AI 阅读）】提高优化等级后复跑此脚本；出现大于 1 LSB 的参考误差时不可放宽阈值。

import json
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from p10_assets_mipmap import mipmap_chain
from p9_texture_budget_auditor import inspect
import p9_texture_budget_auditor as budget
from zenith_dds_streaming import pending
from zenith_mips import MODE, bake, digest, inspect_top, invoke, level_bytes, levels, native


def fixture(width, height, codec):
    size = level_bytes(width, height, codec)
    header = bytearray(128)
    struct.pack_into("<4s7I", header, 0, b"DDS ", 124, 0x81007, height, width, size, 0, 0)
    struct.pack_into("<II4s", header, 76, 32, 4, codec)
    struct.pack_into("<I", header, 108, 0x1000)
    rng = np.random.default_rng(70508 + width)
    return bytes(header) + rng.bytes(size)


class StreamingDdsChecks(unittest.TestCase):
    def test_publish_does_not_replace_late_output(self):
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            first, second = root / "first.dds", root / "second.dds"
            with self.assertRaises(FileExistsError), pending((first, second)) as (a, b):
                a.write_bytes(b"own overlay")
                b.write_bytes(b"own prefix")
                second.write_bytes(b"late independent output")
            self.assertFalse(first.exists())
            self.assertEqual(second.read_bytes(), b"late independent output")
            self.assertEqual(list(root.iterdir()), [second])

    def test_publish_retires_first_when_second_cannot_publish(self):
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            first, second = root / "one.dds", root / "two.dds"
            with self.assertRaises(OSError), pending((first, second)) as (a, b):
                a.write_bytes(b"complete")
                b.write_bytes(b"complete")
                second.mkdir()
            self.assertFalse(first.exists())
            self.assertTrue(second.is_dir())
            self.assertEqual(list(root.iterdir()), [second])

    def test_slice_refuses_changed_consumed_header(self):
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            source = root / "source"
            source.mkdir()
            asset = source / "test.dds"
            original = budget.fixture(64, 64, b"DXT5")
            asset.write_bytes(original)
            output = root / "result"
            output.mkdir()
            real_emit = budget.emit

            def change_before_copy(stream, *args, **kwargs):
                # The fixture changes after the caller parsed its header, using real file I/O.
                with asset.open("r+b", buffering=0) as edit:
                    edit.seek(32)
                    edit.write(b"test")
                stream.seek(0, 2)
                stream.seek(0)
                return real_emit(stream, *args, **kwargs)

            with patch.object(budget, "emit", side_effect=change_before_copy), self.assertRaisesRegex(
                ValueError, "DDS header changed"
            ):
                budget.slice_one(source, output, asset.name, len(original), 1)
            self.assertEqual(asset.read_bytes()[32:36], b"test")
            self.assertFalse(any(p.is_file() for p in output.rglob("*")))


class MipChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.process = native()
        cls.encoder = cls.process.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.process.__exit__(None, None, None)

    def test_filter(self):
        for width, height in [(64, 32), (7, 9), (3, 1), (1, 101), (11, 4), (25, 19), (32, 37)]:
            rng = np.random.default_rng(width * 100 + height)
            rgba = rng.integers(0, 256, size=(height, width, 4), dtype=np.uint8)
            rgba[:, :width // 2, 3] = 0
            image = Image.fromarray(rgba)
            stream = invoke(self.encoder, image, b"DXT5")
            reference = mipmap_chain(rgba / 255.0, beta=6.5)
            next(reference)
            off = levels(stream, width, height, b"DXT5")
            for (_, color, _), expected in zip(off, reference, strict=True):
                original = np.rint(expected * 255).astype(np.int16)
                actual = np.asarray(color).astype(np.int16)
                self.assertLessEqual(np.abs(original - actual).max(), 1)

    def test_no_bleed(self):
        image = Image.new("RGBA", (8, 8), (255, 0, 0, 0))
        image.paste((0, 0, 255, 255), (4, 0, 8, 8))
        for codec in MODE:
            raw = invoke(self.encoder, image, codec)
            for _, pixels, decoded in levels(raw, 8, 8, codec):
                self.assertFalse(np.asarray(pixels)[:, :, 0].any())
                self.assertFalse(np.asarray(decoded)[:, :, 0].any())

    def test_alpha(self):
        for codec in MODE:
            for opacity in [0, 51, 255]:
                image = Image.new("RGBA", (16, 8), (255, 0, 255, opacity))
                raw = invoke(self.encoder, image, codec)
                for _, original, decoded in levels(raw, 16, 8, codec):
                    self.assertEqual(original.getpixel((0, 0))[3], opacity)
                    alpha = opacity
                    if codec == b"DXT1":
                        alpha = 255 * int(opacity >= 128)
                    self.assertEqual(decoded.getpixel((0, 0))[3], alpha)
                    if alpha:
                        self.assertEqual(decoded.getpixel((0, 0))[:3], (255, 0, 255))

    def test_integrity(self):
        for codec in MODE:
            data = fixture(29, 13, codec)
            result, stats = bake(data, self.encoder, inspect)
            self.assertEqual(data[128:], result[128:len(data)])
            self.assertEqual(inspect(result)[1][-1][:2], (1, 1))
            self.assertEqual(stats["result"], digest(result))
            self.assertRaises(ValueError, inspect_top, result)
            self.assertRaises(ValueError, inspect_top, data[:-1])

    def test_header_guards(self):
        for offset, value in [(4, 112), (12, 0), (16, 1 << 30), (24, 2), (28, 3), (80, 6), (112, 512)]:
            data = bytearray(fixture(64, 64, b"DXT1"))
            struct.pack_into("<I", data, offset, value)
            self.assertRaises(ValueError, inspect_top, data)

    def test_rejects_bad_stream(self):
        for args, data in [(["1", "2", "7"], b""), (["1", "3", "5"], bytes(11)), (["1", "2", "1"], bytes(9))]:
            result = subprocess.run([self.encoder, *args], input=data, capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b"")

    def test_production_cli(self):
        tool = Path(__file__).with_name("p9_texture_budget_auditor.py")
        with TemporaryDirectory() as scratch:
            base = Path(scratch)
            source = base / "colors"
            source.mkdir()
            data = fixture(63, 12, b"DXT5")
            path = source / "gradient.dds"
            path.write_bytes(data)
            row = dict(path=path.name, sha256=digest(data))
            manifest = base / "colors.json"
            command = [sys.executable, "-B", tool, "fill-mips", source, base / "cache", "--textures", manifest]
            manifest.write_text(json.dumps(dict(textures=[row])), encoding="utf-8")
            self.assertNotEqual(subprocess.run(command, capture_output=True, timeout=10).returncode, 0)
            self.assertFalse((base / "cache").exists())
            row["usage"] = "srgb-color-straight"
            manifest.write_text(json.dumps(dict(textures=[row])), encoding="utf-8")
            result = subprocess.run(command, capture_output=True, check=True, timeout=210)
            self.assertEqual(json.loads(result.stdout)["overlays"], 1)
            output = (base / "cache" / "overlays" / path.name).read_bytes()
            self.assertEqual(path.read_bytes(), data)
            self.assertEqual(data[:128] + output[128:len(data)], data)
            self.assertEqual(inspect(output)[1][-1][:2], (1, 1))


if __name__ == "__main__":
    unittest.main()
