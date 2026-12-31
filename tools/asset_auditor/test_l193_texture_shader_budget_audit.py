#!/usr/bin/env python3
# 【模块职责】双档纹理显存与着色器变体预算裁决引擎的 20 类合成样本 + 全仓 25 份真实着色器端到端回归测试套件。
# 【上下游】导入 tools/asset_auditor/texture_shader_budget_audit.py，只读校验仓库 P9/P18 配置与真实着色器，临时目录生成合成夹具。
# 【不变量】纯 Python 3 unittest 标准库实现，绝不修改仓库存量文件；全部临时夹具在 TemporaryDirectory 退出后自动清理。
# 【验证方法】执行 python3 -m unittest tools/asset_auditor/test_l193_texture_shader_budget_audit.py -v，全部用例须 100% 通过。

from __future__ import annotations

import io
import json
import math
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

AUDITOR_DIR = Path(__file__).resolve().parent
REPO_ROOT = AUDITOR_DIR.parent.parent
if str(AUDITOR_DIR) not in sys.path:
    sys.path.insert(0, str(AUDITOR_DIR))

import texture_shader_budget_audit as audit  # noqa: E402


def _full_mips(width: int, height: int, depth: int = 1) -> int:
    return int(math.floor(math.log2(max(width, height, depth)))) + 1


def _build_dds_bytes(
    width: int,
    height: int,
    mip_count: int,
    fourcc: bytes | None = None,
    numeric_fourcc: int | None = None,
    rgb_bits: int = 32,
    dxgi_format: int | None = None,
    cubemap: bool = False,
    array_size: int = 1,
    extra_payload: int = 0,
) -> bytes:
    header = bytearray(128)
    header[0:4] = b"DDS "
    struct.pack_into("<7I", header, 4, 124, 0x1007, height, width, 0, 1, mip_count)
    if dxgi_format is not None:
        ddpf_flags, fcc, bits = audit.DDPF_FOURCC, b"DX10", 0
    elif numeric_fourcc is not None:
        ddpf_flags, fcc, bits = audit.DDPF_FOURCC, struct.pack("<I", numeric_fourcc), 0
    elif fourcc is not None:
        ddpf_flags, fcc, bits = audit.DDPF_FOURCC, fourcc, 0
    else:
        ddpf_flags, fcc, bits = audit.DDPF_RGB, b"\x00\x00\x00\x00", rgb_bits
    struct.pack_into("<II4s5I", header, 76, 32, ddpf_flags, fcc, bits, 0, 0, 0, 0)
    caps2 = audit.DDSCAPS2_CUBEMAP | 0xFC00 if cubemap else 0
    struct.pack_into("<2I", header, 108, 0x1000, caps2)
    if dxgi_format is not None:
        misc = 0x4 if cubemap else 0
        header.extend(struct.pack("<5I", dxgi_format, 3, misc, array_size, 0))
    if extra_payload > 0:
        header.extend(b"\x00" * extra_payload)
    return bytes(header)


def _write_file(root: Path, rel: str, content: bytes | str) -> Path:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content, encoding="utf-8")
    return target


def _make_macro_shader(count: int, branch_depth: int = 1, samplers: int = 2) -> str:
    lines = [f"sampler2D Tex{i} : register(s{i});" for i in range(samplers)]
    for i in range(count):
        lines.extend([f"#ifdef FEATURE_{i}", f"static const float kF{i} = {i}.0;", "#endif"])
    lines.append("float4 MainPS(float2 uv : TEXCOORD0) : COLOR0 {")
    lines.append("  float4 c = float4(1, 1, 1, 1);")
    for d in range(branch_depth):
        lines.append(f"{'  ' * (d + 1)}if (uv.x > 0.{d + 1}) {{")
    lines.append(f"{'  ' * (branch_depth + 1)}c.rgb *= 0.5;")
    for d in range(branch_depth - 1, -1, -1):
        lines.append(f"{'  ' * (d + 1)}}}")
    lines.append("  return c;")
    lines.append("}")
    return "\n".join(lines) + "\n"


class TestDualTierProfileLoader(unittest.TestCase):
    def test_loads_repo_p9_and_p18_profiles(self) -> None:
        budgets = audit.load_tier_budgets(REPO_ROOT)
        eco = budgets["intel-eco"]
        high = budgets["gpu-max"]
        self.assertEqual(eco["source"], "repo_profiles")
        self.assertEqual(high["source"], "repo_profiles")
        self.assertEqual(eco["max_total_vram_mib"], 156)
        self.assertEqual(high["max_total_vram_mib"], 512)
        self.assertEqual(eco["p9_metadata"]["profile_count"], 7)
        self.assertEqual(high["p9_metadata"]["profile_count"], 5)
        self.assertEqual(eco["p9_metadata"]["mip_drop_values"], [1, 2])
        self.assertEqual(high["p9_metadata"]["mip_drop_values"], [0])
        self.assertEqual(len(eco["p18_profiles"]) + len(high["p18_profiles"]), 16)

    def test_isolated_fallback_thresholds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            budgets = audit.load_tier_budgets(Path(tmp))
            self.assertEqual(budgets["intel-eco"]["source"], "builtin_fallback")
            self.assertEqual(budgets["intel-eco"]["max_total_vram_mib"], 156)
            self.assertEqual(budgets["gpu-max"]["max_total_vram_mib"], 512)
            self.assertEqual(budgets["intel-eco"]["max_shader_variants"], 16)
            self.assertEqual(budgets["gpu-max"]["max_shader_variants"], 64)


class TestTwelveSyntheticDdsCategories(unittest.TestCase):
    def _audit_single_dds(self, name: str, data: bytes) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_file(root, name, data)
            return audit.run_audit(root, tier="both", dds_dir=root, shader_dir=root)

    def test_01_bc1_dxt1_1024_compliant(self) -> None:
        rep = self._audit_single_dds("bc1.dds", _build_dds_bytes(1024, 1024, _full_mips(1024, 1024), fourcc=b"DXT1"))
        self.assertTrue(rep["summary"]["all_passed"])
        self.assertEqual(rep["dds_audit"]["files"][0]["format"], "BC1_DXT1")
        self.assertEqual(rep["dds_audit"]["total_vram_bytes"], 699064)

    def test_02_bc3_dxt5_1024_compliant(self) -> None:
        rep = self._audit_single_dds("bc3.dds", _build_dds_bytes(1024, 1024, _full_mips(1024, 1024), fourcc=b"DXT5"))
        self.assertTrue(rep["summary"]["all_passed"])
        self.assertEqual(rep["dds_audit"]["files"][0]["format"], "BC3_DXT5")
        self.assertEqual(rep["dds_audit"]["total_vram_bytes"], 1398128)

    def test_03_bc7_dx10_2048_compliant(self) -> None:
        rep = self._audit_single_dds("bc7.dds", _build_dds_bytes(2048, 2048, _full_mips(2048, 2048), dxgi_format=98))
        self.assertTrue(rep["summary"]["all_passed"])
        self.assertEqual(rep["dds_audit"]["files"][0]["format"], "BC7")
        self.assertEqual(rep["dds_audit"]["total_vram_bytes"], 5592432)

    def test_04_bc5_normal_512_compliant(self) -> None:
        rep = self._audit_single_dds("bc5.dds", _build_dds_bytes(512, 512, _full_mips(512, 512), fourcc=b"ATI2"))
        self.assertTrue(rep["summary"]["all_passed"])
        self.assertEqual(rep["dds_audit"]["files"][0]["format"], "BC5")

    def test_05_rgba8_256_uncompressed_compliant(self) -> None:
        rep = self._audit_single_dds("ui_256.dds", _build_dds_bytes(256, 256, _full_mips(256, 256), rgb_bits=32))
        self.assertTrue(rep["summary"]["all_passed"])
        self.assertFalse(rep["dds_audit"]["files"][0]["compressed"])

    def test_06_rgba8_512_dual_tier_boundary(self) -> None:
        rep = self._audit_single_dds("rgba_512.dds", _build_dds_bytes(512, 512, _full_mips(512, 512), rgb_bits=32))
        self.assertFalse(rep["tier_verdicts"]["intel-eco"]["passed"])
        self.assertTrue(rep["tier_verdicts"]["gpu-max"]["passed"])
        self.assertFalse(rep["summary"]["all_passed"])
        codes = [v["code"] for v in rep["tier_verdicts"]["intel-eco"]["violations"]]
        self.assertIn("DDS_UNCOMPRESSED_OVER_BUDGET", codes)

    def test_07_rgba8_4k_64mib_fails_both_tiers(self) -> None:
        rep = self._audit_single_dds("rgba_4k.dds", _build_dds_bytes(4096, 4096, _full_mips(4096, 4096), rgb_bits=32))
        self.assertFalse(rep["tier_verdicts"]["intel-eco"]["passed"])
        self.assertFalse(rep["tier_verdicts"]["gpu-max"]["passed"])
        self.assertGreaterEqual(rep["dds_audit"]["total_vram_bytes"], 64 * audit.MIB)

    def test_08_rgba16f_hdr_cubemap_six_faces(self) -> None:
        rep = self._audit_single_dds("sky_hdr.dds", _build_dds_bytes(256, 256, _full_mips(256, 256), numeric_fourcc=113, cubemap=True))
        item = rep["dds_audit"]["files"][0]
        self.assertTrue(item["is_cubemap"])
        self.assertEqual(item["format"], "RGBA16F")
        self.assertFalse(rep["tier_verdicts"]["intel-eco"]["passed"])
        self.assertTrue(rep["tier_verdicts"]["gpu-max"]["passed"])

    def test_09_missing_mipmap_chain(self) -> None:
        rep = self._audit_single_dds("nomips.dds", _build_dds_bytes(1024, 1024, 1, fourcc=b"DXT5"))
        codes = {v["code"] for v in rep["violations"]}
        self.assertIn("DDS_MISSING_MIPMAP_CHAIN", codes)
        self.assertFalse(rep["summary"]["all_passed"])

    def test_10_broken_partial_mipmap_chain(self) -> None:
        rep = self._audit_single_dds("broken_mips.dds", _build_dds_bytes(1024, 1024, 4, fourcc=b"DXT1"))
        codes = {v["code"] for v in rep["violations"]}
        self.assertIn("DDS_BROKEN_MIPMAP_CHAIN", codes)
        self.assertFalse(rep["summary"]["all_passed"])

    def test_11_non_multiple_of_4_block_compressed(self) -> None:
        rep = self._audit_single_dds("npot_bc.dds", _build_dds_bytes(510, 510, _full_mips(510, 510), fourcc=b"DXT5"))
        codes = {v["code"] for v in rep["violations"]}
        self.assertIn("DDS_NON_POWER_OF_TWO_BC", codes)
        self.assertFalse(rep["summary"]["all_passed"])

    def test_12_corrupted_invalid_dds_header(self) -> None:
        rep = self._audit_single_dds("corrupt.dds", b"BAD!" + b"\x00" * 32)
        self.assertFalse(rep["dds_audit"]["files"][0]["valid"])
        codes = {v["code"] for v in rep["violations"]}
        self.assertIn("DDS_INVALID_HEADER", codes)
        self.assertFalse(rep["summary"]["all_passed"])

    def test_total_vram_dual_tier_boundary_and_top_n(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 10 x 4096x4096 BC7 textures ~= 213.3 MiB (> 156 MiB intel-eco, <= 512 MiB gpu-max)
            dds_4k_bc7 = _build_dds_bytes(4096, 4096, _full_mips(4096, 4096), dxgi_format=98)
            for i in range(10):
                _write_file(root, f"tex_{i:02d}.dds", dds_4k_bc7)
            rep = audit.run_audit(root, tier="both", top_n=3, dds_dir=root, shader_dir=root)
            self.assertFalse(rep["tier_verdicts"]["intel-eco"]["passed"])
            self.assertTrue(rep["tier_verdicts"]["gpu-max"]["passed"])
            self.assertEqual(len(rep["top_vram_culprits"]), 3)
            eco_codes = {v["code"] for v in rep["tier_verdicts"]["intel-eco"]["violations"]}
            self.assertIn("DDS_TOTAL_VRAM_OVER_BUDGET", eco_codes)


class TestEightSyntheticHlslCategories(unittest.TestCase):
    def _audit_single_shader(self, name: str, source: str) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_file(root, name, source)
            return audit.run_audit(root, tier="both", dds_dir=root, shader_dir=root)

    def test_13_clean_baseline_shader_passes_both(self) -> None:
        rep = self._audit_single_shader("clean.hlsl", _make_macro_shader(0, branch_depth=1, samplers=2))
        self.assertTrue(rep["summary"]["all_passed"])
        self.assertEqual(rep["shader_audit"]["files"][0]["variant_count"], 1)

    def test_14_four_macro_boundary_passes_both(self) -> None:
        rep = self._audit_single_shader("m4.hlsl", _make_macro_shader(4, branch_depth=3, samplers=4))
        self.assertTrue(rep["summary"]["all_passed"])
        self.assertEqual(rep["shader_audit"]["files"][0]["variant_count"], 16)

    def test_15_five_macro_dual_tier_boundary(self) -> None:
        rep = self._audit_single_shader("m5.hlsl", _make_macro_shader(5, branch_depth=2, samplers=2))
        self.assertEqual(rep["shader_audit"]["files"][0]["variant_count"], 32)
        self.assertFalse(rep["tier_verdicts"]["intel-eco"]["passed"])
        self.assertTrue(rep["tier_verdicts"]["gpu-max"]["passed"])

    def test_16_twenty_macro_variant_explosion_fails_both(self) -> None:
        rep = self._audit_single_shader("uber20.hlsl", _make_macro_shader(20, branch_depth=1, samplers=2))
        self.assertEqual(rep["shader_audit"]["files"][0]["variant_count"], 1 << 20)
        self.assertFalse(rep["tier_verdicts"]["intel-eco"]["passed"])
        self.assertFalse(rep["tier_verdicts"]["gpu-max"]["passed"])

    def test_17_branch_depth_4_dual_tier_boundary(self) -> None:
        rep = self._audit_single_shader("branch4.hlsl", _make_macro_shader(0, branch_depth=4, samplers=1))
        self.assertEqual(rep["shader_audit"]["files"][0]["max_branch_depth"], 4)
        self.assertFalse(rep["tier_verdicts"]["intel-eco"]["passed"])
        self.assertTrue(rep["tier_verdicts"]["gpu-max"]["passed"])

    def test_18_branch_depth_5_fails_both(self) -> None:
        rep = self._audit_single_shader("branch5.hlsl", _make_macro_shader(0, branch_depth=5, samplers=1))
        self.assertEqual(rep["shader_audit"]["files"][0]["max_branch_depth"], 5)
        self.assertFalse(rep["tier_verdicts"]["intel-eco"]["passed"])
        self.assertFalse(rep["tier_verdicts"]["gpu-max"]["passed"])

    def test_19_sampler_slot_overflow_fails_both(self) -> None:
        rep = self._audit_single_shader("samplers16.fx", _make_macro_shader(0, branch_depth=1, samplers=16))
        self.assertEqual(rep["shader_audit"]["files"][0]["sampler_slots"], 16)
        self.assertFalse(rep["tier_verdicts"]["intel-eco"]["passed"])
        self.assertFalse(rep["tier_verdicts"]["gpu-max"]["passed"])
        codes = {v["code"] for v in rep["violations"]}
        self.assertIn("SHADER_SAMPLER_SLOTS_OVER_BUDGET", codes)

    def test_20_unbounded_loop_and_comment_stripping(self) -> None:
        src = (
            "// #ifdef COMMENTED_OUT_1\n"
            "/* #ifdef COMMENTED_OUT_2 */\n"
            "float4 MainPS() : COLOR0 {\n"
            "  while (true) { break; }\n"
            "  return float4(1, 1, 1, 1);\n"
            "}\n"
        )
        rep = self._audit_single_shader("loop.hlsl", src)
        info = rep["shader_audit"]["files"][0]
        self.assertEqual(info["macro_count"], 0)
        self.assertEqual(info["unbounded_loops"], 1)
        self.assertFalse(rep["summary"]["all_passed"])
        self.assertIn("SHADER_UNBOUNDED_LOOP", {v["code"] for v in rep["violations"]})


class TestCliAndRealRepoRegression(unittest.TestCase):
    def test_cli_exit_codes_and_json_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_file(root, "m5.hlsl", _make_macro_shader(5))
            out_eco = root / "eco.json"
            out_max = root / "max.json"
            with redirect_stdout(io.StringIO()):
                rc_eco = audit.main(["--repo-root", str(root), "--tier", "intel-eco", "--json-out", str(out_eco)])
                rc_max = audit.main(["--repo-root", str(root), "--tier", "gpu-max", "--json-out", str(out_max)])
                rc_both = audit.main(["--repo-root", str(root), "--tier", "both"])
            self.assertEqual(rc_eco, 1)
            self.assertEqual(rc_max, 0)
            self.assertEqual(rc_both, 1)
            eco_json = json.loads(out_eco.read_text(encoding="utf-8"))
            max_json = json.loads(out_max.read_text(encoding="utf-8"))
            self.assertFalse(eco_json["summary"]["all_passed"])
            self.assertTrue(max_json["summary"]["all_passed"])

    def test_real_repo_25_shaders_full_deterministic_pass(self) -> None:
        buf1, buf2 = io.StringIO(), io.StringIO()
        with redirect_stdout(buf1):
            rc1 = audit.main(["--repo-root", str(REPO_ROOT), "--tier", "both", "--top-n", "10"])
        with redirect_stdout(buf2):
            rc2 = audit.main(["--repo-root", str(REPO_ROOT), "--tier", "both", "--top-n", "10"])
        self.assertEqual(rc1, 0)
        self.assertEqual(rc2, 0)
        self.assertEqual(buf1.getvalue(), buf2.getvalue())
        data = json.loads(buf1.getvalue())
        self.assertEqual(data["summary"]["total_shader_files"], 25)
        self.assertTrue(data["summary"]["all_passed"])
        self.assertEqual(data["tier_verdicts"]["intel-eco"]["budgets"]["max_total_vram_mib"], 156)
        self.assertEqual(data["tier_verdicts"]["gpu-max"]["budgets"]["max_total_vram_mib"], 512)
        self.assertEqual(len(data["top_variant_culprits"]), 10)


if __name__ == "__main__":
    unittest.main()
