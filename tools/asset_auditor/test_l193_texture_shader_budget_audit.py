#!/usr/bin/env python3
# 【模块职责】构建 12 类合成 DDS 样本并验证零依赖 DDS 显存审计器的解析精度、字节预算与红线判定。
# 【上游入口与下游输出】由 unittest 命令行执行；全部夹具在内存或临时目录生成，不修改仓库存量资产。
# 【线程模型与不变量】单进程确定性回归门禁；12 类样本准确率与 VRAM 误差均为严格精确断言。
# 【安全修改指南】新增 DDS 格式或红线规则时同步补充对应合成样本与精确字节计算断言。

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest

AUDITOR_DIR = Path(__file__).resolve().parent
if str(AUDITOR_DIR) not in sys.path:
    sys.path.insert(0, str(AUDITOR_DIR))

import texture_shader_budget_audit as auditor


def make_dds_header(
    width: int,
    height: int,
    mip_count: int,
    pf_flags: int,
    fourcc: bytes = b"\x00\x00\x00\x00",
    rgb_bits: int = 0,
    masks: tuple[int, int, int, int] = (0, 0, 0, 0),
    caps2: int = 0,
    dx10: tuple[int, int, int, int, int] | None = None,
) -> bytes:
    buf = bytearray(128)
    buf[0:4] = b"DDS "
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | (0x20000 if mip_count > 1 else 0)
    struct.pack_into("<7I", buf, 4, 124, flags, height, width, 0, 1, mip_count)
    struct.pack_into("<2I", buf, 76, 32, pf_flags)
    buf[84:88] = fourcc
    struct.pack_into("<5I", buf, 88, rgb_bits, masks[0], masks[1], masks[2], masks[3])
    caps = 0x1000 | (0x400008 if mip_count > 1 else 0)
    struct.pack_into("<2I", buf, 108, caps, caps2)
    if dx10 is not None:
        buf.extend(struct.pack("<5I", *dx10))
    return bytes(buf)


def exact_bc_vram(width: int, height: int, mips: int, block_bytes: int, slices: int = 1) -> int:
    total = 0
    for level in range(mips):
        mw = max(1, width >> level)
        mh = max(1, height >> level)
        total += ((mw + 3) // 4) * ((mh + 3) // 4) * block_bytes
    return total * slices


def exact_rgb_vram(width: int, height: int, mips: int, bpp: int, slices: int = 1) -> int:
    total = 0
    for level in range(mips):
        mw = max(1, width >> level)
        mh = max(1, height >> level)
        total += mw * mh * bpp
    return total * slices


class TestDdsBudgetAuditor(unittest.TestCase):
    def test_01_valid_bc7_full_mip(self) -> None:
        raw = make_dds_header(
            1024, 1024, 11, auditor.DDPF_FOURCC, fourcc=b"DX10", dx10=(98, 3, 0, 1, 0)
        )
        entry = auditor.parse_dds_bytes(raw, "01_bc7_full.dds")
        self.assertTrue(entry.valid)
        self.assertEqual(entry.format_name, "DXGI_BC7_UNORM")
        self.assertTrue(entry.is_compressed)
        self.assertEqual(entry.block_bytes, 16)
        self.assertEqual(entry.expected_mip_count, 11)
        self.assertEqual(entry.actual_vram_bytes, exact_bc_vram(1024, 1024, 11, 16))
        self.assertEqual(entry.actual_vram_bytes, entry.full_mip_vram_bytes)
        self.assertEqual(entry.violations, [])

    def test_02_valid_dxt5_full_mip(self) -> None:
        raw = make_dds_header(512, 512, 10, auditor.DDPF_FOURCC, fourcc=b"DXT5")
        entry = auditor.parse_dds_bytes(raw, "02_dxt5_full.dds")
        self.assertTrue(entry.valid)
        self.assertEqual(entry.format_name, "DXT5")
        self.assertEqual(entry.actual_vram_bytes, exact_bc_vram(512, 512, 10, 16))
        self.assertEqual(entry.violations, [])

    def test_03_valid_dxt1_full_mip(self) -> None:
        raw = make_dds_header(512, 256, 10, auditor.DDPF_FOURCC, fourcc=b"DXT1")
        entry = auditor.parse_dds_bytes(raw, "03_dxt1_full.dds")
        self.assertTrue(entry.valid)
        self.assertEqual(entry.format_name, "DXT1")
        self.assertEqual(entry.block_bytes, 8)
        self.assertEqual(entry.actual_vram_bytes, exact_bc_vram(512, 256, 10, 8))
        self.assertEqual(entry.violations, [])

    def test_04_valid_bc4_and_bc5_full_mip(self) -> None:
        bc4_raw = make_dds_header(256, 256, 9, auditor.DDPF_FOURCC, fourcc=b"BC4U")
        bc5_raw = make_dds_header(256, 256, 9, auditor.DDPF_FOURCC, fourcc=b"BC5U")
        bc4 = auditor.parse_dds_bytes(bc4_raw, "04_bc4_full.dds")
        bc5 = auditor.parse_dds_bytes(bc5_raw, "04_bc5_full.dds")
        self.assertEqual((bc4.valid, bc4.block_bytes, bc4.violations), (True, 8, []))
        self.assertEqual((bc5.valid, bc5.block_bytes, bc5.violations), (True, 16, []))
        self.assertEqual(bc4.actual_vram_bytes, exact_bc_vram(256, 256, 9, 8))
        self.assertEqual(bc5.actual_vram_bytes, exact_bc_vram(256, 256, 9, 16))

    def test_05_missing_mip_single_layer_dxt5(self) -> None:
        raw = make_dds_header(1024, 1024, 1, auditor.DDPF_FOURCC, fourcc=b"DXT5")
        entry = auditor.parse_dds_bytes(raw, "05_dxt5_single_mip.dds")
        self.assertTrue(entry.valid)
        self.assertEqual(entry.mip_count, 1)
        self.assertEqual(entry.expected_mip_count, 11)
        self.assertEqual(entry.actual_vram_bytes, 1048576)
        self.assertEqual(entry.full_mip_vram_bytes, exact_bc_vram(1024, 1024, 11, 16))
        self.assertEqual(entry.violations, [auditor.ALERT_MISSING_MIPMAP_CHAIN])

    def test_06_partial_mip_chain_bc7(self) -> None:
        raw = make_dds_header(
            2048, 2048, 6, auditor.DDPF_FOURCC, fourcc=b"DX10", dx10=(98, 3, 0, 1, 0)
        )
        entry = auditor.parse_dds_bytes(raw, "06_bc7_partial_mip.dds")
        self.assertTrue(entry.valid)
        self.assertEqual(entry.mip_count, 6)
        self.assertEqual(entry.expected_mip_count, 12)
        self.assertEqual(entry.actual_vram_bytes, exact_bc_vram(2048, 2048, 6, 16))
        self.assertEqual(entry.violations, [auditor.ALERT_MISSING_MIPMAP_CHAIN])

    def test_07_4k_uncompressed_rgba8_dx10(self) -> None:
        raw = make_dds_header(
            4096, 4096, 13, auditor.DDPF_FOURCC, fourcc=b"DX10", dx10=(28, 3, 0, 1, 0)
        )
        entry = auditor.parse_dds_bytes(raw, "07_4k_rgba8.dds")
        self.assertTrue(entry.valid)
        self.assertFalse(entry.is_compressed)
        self.assertEqual(entry.bytes_per_pixel, 4)
        self.assertEqual(entry.actual_vram_bytes, exact_rgb_vram(4096, 4096, 13, 4))
        self.assertEqual(entry.violations, [auditor.ALERT_UNCOMPRESSED_OVER_BUDGET])

    def test_08_uncompressed_a8r8g8b8_over_budget(self) -> None:
        masks = (0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
        raw = make_dds_header(
            1024, 1024, 11, auditor.DDPF_RGB | auditor.DDPF_ALPHAPIXELS, rgb_bits=32, masks=masks
        )
        entry = auditor.parse_dds_bytes(raw, "08_a8r8g8b8_1k.dds")
        self.assertTrue(entry.valid)
        self.assertEqual(entry.format_name, "A8R8G8B8")
        self.assertEqual(entry.actual_vram_bytes, exact_rgb_vram(1024, 1024, 11, 4))
        self.assertEqual(entry.violations, [auditor.ALERT_UNCOMPRESSED_OVER_BUDGET])

    def test_09_npot_dimensions_dxt5(self) -> None:
        raw = make_dds_header(300, 200, 9, auditor.DDPF_FOURCC, fourcc=b"DXT5")
        entry = auditor.parse_dds_bytes(raw, "09_npot_dxt5.dds")
        self.assertTrue(entry.valid)
        self.assertEqual(entry.actual_vram_bytes, exact_bc_vram(300, 200, 9, 16))
        self.assertEqual(entry.violations, [auditor.ALERT_NON_POWER_OF_TWO])

    def test_10_truncated_under_128_bytes(self) -> None:
        entry = auditor.parse_dds_bytes(b"DDS " + b"\x00" * 60, "10_trunc_64b.dds")
        self.assertFalse(entry.valid)
        self.assertEqual(entry.actual_vram_bytes, 0)
        self.assertEqual(entry.violations, [auditor.ALERT_CORRUPT_HEADER])

    def test_11_invalid_magic_header(self) -> None:
        raw = bytearray(make_dds_header(256, 256, 9, auditor.DDPF_FOURCC, fourcc=b"DXT5"))
        raw[0:4] = b"BAD!"
        entry = auditor.parse_dds_bytes(bytes(raw), "11_bad_magic.dds")
        self.assertFalse(entry.valid)
        self.assertEqual(entry.violations, [auditor.ALERT_CORRUPT_HEADER])

    def test_12_dx10_truncated_under_148_bytes(self) -> None:
        raw = make_dds_header(256, 256, 9, auditor.DDPF_FOURCC, fourcc=b"DX10")
        self.assertEqual(len(raw), 128)
        entry = auditor.parse_dds_bytes(raw, "12_dx10_trunc_128b.dds")
        self.assertFalse(entry.valid)
        self.assertEqual(entry.violations, [auditor.ALERT_CORRUPT_HEADER])

    def test_cubemap_array_and_zero_dim_guards(self) -> None:
        cube_raw = make_dds_header(
            256,
            256,
            9,
            auditor.DDPF_FOURCC,
            fourcc=b"DX10",
            dx10=(98, 3, auditor.DX10_MISC_TEXTURECUBE, 2, 0),
        )
        cube = auditor.parse_dds_bytes(cube_raw, "cube_array.dds")
        self.assertTrue(cube.valid)
        self.assertEqual((cube.array_size, cube.face_count), (2, 6))
        self.assertEqual(cube.actual_vram_bytes, exact_bc_vram(256, 256, 9, 16, slices=12))

        zero_raw = make_dds_header(0, 256, 1, auditor.DDPF_FOURCC, fourcc=b"DXT5")
        zero_entry = auditor.parse_dds_bytes(zero_raw, "zero_w.dds")
        self.assertFalse(zero_entry.valid)
        self.assertEqual(zero_entry.violations, [auditor.ALERT_CORRUPT_HEADER])

    def test_directory_scan_top_n_and_cli_exit_codes(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            samples = {
                "a_valid_dxt1.dds": make_dds_header(512, 512, 10, auditor.DDPF_FOURCC, fourcc=b"DXT1"),
                "b_4k_rgba8.dds": make_dds_header(
                    4096, 4096, 13, auditor.DDPF_FOURCC, fourcc=b"DX10", dx10=(28, 3, 0, 1, 0)
                ),
                "c_corrupt.dds": b"DDS " + b"\x00" * 16,
            }
            for name, payload in samples.items():
                (root / name).write_bytes(payload)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = auditor.main([str(root), "--top-n", "2"])
            self.assertEqual(rc, 1)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["total_files"], 3)
            self.assertEqual(report["valid_files"], 2)
            self.assertEqual(report["violation_files"], 2)
            self.assertFalse(report["passed"])
            self.assertEqual(len(report["top_offenders"]), 2)
            self.assertTrue(report["top_offenders"][0]["path"].endswith("b_4k_rgba8.dds"))

    def test_empty_directory_returns_deterministic_json(self) -> None:
        with TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = auditor.main([tmp])
            self.assertEqual(rc, 0)
            report = json.loads(buf.getvalue())
            self.assertTrue(report["passed"])
            self.assertEqual(report["total_files"], 0)
            self.assertEqual(report["total_vram_bytes"], 0)
            self.assertEqual(report["top_offenders"], [])
            self.assertEqual(report["entries"], [])


if __name__ == "__main__":
    unittest.main()
