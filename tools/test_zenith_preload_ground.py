# 【模块职责】锁定 FE126 到私有 CHD 到相机的字节、版本、坐标与损坏拒绝契约。
# 【上游入口与下游输出】构造非等距、正负零、反向元数据和缓存篡改样本，直接调用正式编解码与命令分派。
# 【线程模型与不变量】临时目录仅装合成样点；检查缓存关闭后原生缓冲仍可访问。
# 【安全修改指南（供人类与轻量 AI 阅读）】不可把这些样本称为真图。另需授权原图逐字节复跑并由实际相机进行扫掠。

from hashlib import sha256
import gc
import math
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest

from zenith_build_ground import compile_sources
from zenith_physics import camera_source
from zenith_physics_camera import height_data, surface
from zenith_preload_ground import HEADER, MAGIC, GroundKey, decode, encode, extract


def digest(raw):
    return sha256(raw).hexdigest()


def model():
    body = bytearray(16)
    for y in [-0., 7., 3.125, -11., .5, 0.]:
        body.extend(bytes([77]) * 32)
        body.extend(struct.pack("<f", y))
    return SimpleNamespace(terrain=lambda: (3, 2, .5, 2., 12), body=body, sha=digest(body))


class GroundTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name) / "cache"
        self.model = model()
        self.src = self.model.sha
        self.payload = extract(self.model)
        self.key = self.src + ":" + digest(self.payload)
        self.first = "first.exportedmap", self.src, self.payload

    def test_nonsquare_and_signed_zero(self):
        result = decode(self.payload, self.src, digest(self.payload))
        reference = height_data(self.model)
        self.assertEqual(bytes(reference[0]), bytes(result[0]))
        self.assertEqual(math.copysign(1, result[0][0]), -1)
        self.assertEqual(result[1:], (3, 2, .5, 2.))

    def test_map_or_packet_not_interchangeable(self):
        checksum = digest(self.payload)
        other = digest(b"unrelated")
        for source, expected in [(other, checksum), (self.src, other)]:
            with self.assertRaises(ValueError):
                decode(self.payload, source, expected)

    def test_invalid_shape_even_with_new_hash(self):
        samples = self.payload[HEADER.size:]
        for grid in [(0, 6, 1, 1), (6, 1, 1, 1), (2, 2, 1, 1), (4096, 4096, 1, 1),
                     (2, 3, math.inf, 1), (2, 3, 0, 2), (2, 3, 1, math.nan)]:
            data = HEADER.pack(MAGIC, bytes.fromhex(self.src), *grid) + samples
            with self.assertRaises(ValueError):
                decode(data, self.src, digest(data))

    def test_invalid_stream(self):
        data = self.payload
        for blob in [data[:-1], data[:6], data + b"x", b"X" + data[1:], data[:-4] + struct.pack("<f", math.nan)]:
            with self.assertRaises(ValueError):
                decode(blob, self.src, digest(blob))

    def test_content_deduplication_and_disjoint_ownership(self):
        alias = "alias.exportedmap", self.src, self.payload
        result = compile_sources(self.cache, "stored", [self.first, alias])
        self.assertEqual(result["verified"], 1)
        self.assertEqual(set(result["keys"].values()), {self.key})
        source = GroundKey(self.cache, self.key)
        copy, identity = surface(source)
        gc.collect()
        self.assertEqual(identity, self.src)
        self.assertEqual(copy[0][3], -11)
        copy[0][3] = 23
        self.assertEqual(surface(source)[0][0][3], -11)
        with self.assertRaises(ValueError):
            compile_sources(self.cache, "stored", [self.first])

    def test_conflicts_not_installed(self):
        bad = encode(self.src, (3, 2, .5, 3.), self.payload[HEADER.size:])
        alias = "alias.exportedmap", self.src, bad
        for pair in [[self.first, self.first], [self.first, alias]]:
            with self.assertRaises(ValueError):
                compile_sources(self.cache, "stored", pair)
            self.assertFalse(self.cache.exists())

    def test_corrupt_pack_crc(self):
        compile_sources(self.cache, "stored", [self.first])
        path = self.cache / "warmup.blk"
        block = path.read_bytes()
        path.write_bytes(block[:-1] + bytes([block[-1] ^ 1]))
        with self.assertRaises(ValueError):
            surface(GroundKey(self.cache, self.key))

    def test_cli_contract(self):
        args = SimpleNamespace(operator="camera", map=None, ground_key=self.key, ground_cache=self.cache)
        for command in ["camera", "shot", "duel"]:
            args.operator = command
            self.assertEqual(camera_source(args), GroundKey(self.cache, self.key))
        args.operator = "map-water"
        with self.assertRaises(ValueError):
            camera_source(args)
        args.operator = "camera"
        args.map = Path("source")
        with self.assertRaises(ValueError):
            camera_source(args)
        args.map = None
        args.ground_key = None
        with self.assertRaises(ValueError):
            camera_source(args)


if __name__ == "__main__":
    unittest.main()
