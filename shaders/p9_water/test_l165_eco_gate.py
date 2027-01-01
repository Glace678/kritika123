"""
职责：验证 tools/audit-client-shaders.py 的 intel-eco 核显红线门禁与旧参数向后兼容。
上下游：上游读取 shaders/p9_water/*.fx 与 docs/P4_SHADER_AUDIT.json，下游调用 tools/audit-client-shaders.py CLI。
线程不变量：仅在独立临时目录写入篡改夹具，绝不修改仓库原始 .fx 着色器源码。
验证方法：在仓库根目录运行 python3 -m unittest -v shaders/p9_water/test_l165_eco_gate.py 或 pytest -v shaders/p9_water/test_l165_eco_gate.py。
"""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
AUDIT_SCRIPT = REPO_ROOT / "tools" / "audit-client-shaders.py"
P9_WATER_DIR = REPO_ROOT / "shaders" / "p9_water"
AUDIT_REPORT = REPO_ROOT / "docs" / "P4_SHADER_AUDIT.json"

WATER_ALPHA_LINE = "float alpha=smoothstep(0.0,0.04,depth)*sqrt(max(depth,1e-6));"
WATER_PS_SIG = "float4 PixelNormal(WaterPSIn i) : COLOR0 {"
WAVE_PS_STRUCT = "struct WavePSIn { float4 color:COLOR0; float2 uv:TEXCOORD0; };"

LEGACY_FX_TEMPLATE = """\
#include "../Shaders/include/common.fx"
sampler2D s0;
float4 Normal_PS20(float2 uv : TEXCOORD0) : COLOR0 {
    float4 c = tex2D(s0, uv);
    return c * 1.0;
}
technique T0 {
    pass P0 {
        PixelShader = compile ps_2_0 Normal_PS20();
    }
}
"""


def run_audit(*extra_args):
    cmd = [sys.executable, str(AUDIT_SCRIPT), *map(str, extra_args)]
    return subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=30)


def copy_p9_water(tmp_path):
    dest = tmp_path / "p9_water"
    shutil.copytree(P9_WATER_DIR, dest)
    return dest


def _replace_once(text, old, new):
    if old not in text:
        raise AssertionError(f"expected target snippet not found: {old!r}")
    return text.replace(old, new, 1)


def _tamper_file(path, replacements):
    text = path.read_text(encoding="latin1")
    for old, new in replacements:
        text = _replace_once(text, old, new)
    path.write_text(text, encoding="latin1")


class TestL165EcoGate(unittest.TestCase):
    def test_real_p9_water_passes_and_matches_synced_report(self):
        proc = run_audit("--p9-water-dir", P9_WATER_DIR)
        self.assertEqual(proc.returncode, 0, f"expected pass, stderr={proc.stderr}")
        payload = json.loads(proc.stdout)
        audit = payload["p9_water_audit"]
        self.assertTrue(audit["all_passed"])
        self.assertTrue(audit["enforced"])
        expected_keys = {
            "gpu-max/Water.fx",
            "gpu-max/Wave.fx",
            "intel-eco/Water.fx",
            "intel-eco/Wave.fx",
        }
        self.assertEqual(set(audit["files"].keys()), expected_keys)
        for key in expected_keys:
            entry = audit["files"][key]
            self.assertTrue(entry["gate_passed"])
            self.assertIsNone(entry["native_instruction_slots"])
            self.assertEqual(entry["alu_slot_basis"], "static_source_estimate_not_fxc")
        self.assertLessEqual(audit["files"]["intel-eco/Water.fx"]["tex2d_sites"], 2)
        self.assertLessEqual(audit["files"]["intel-eco/Wave.fx"]["tex2d_sites"], 1)
        self.assertLessEqual(audit["files"]["intel-eco/Water.fx"]["estimated_alu_slots"], 48)
        self.assertLessEqual(audit["files"]["intel-eco/Wave.fx"]["estimated_alu_slots"], 48)

        report = json.loads(AUDIT_REPORT.read_text(encoding="utf-8"))
        self.assertEqual(set(report["shader_files"].keys()), {"DamageFont.fx", "Silhouette.fx", "Texture.fx"})
        self.assertEqual(report["p9_water_audit"], audit)

    def test_rejects_third_tex2d_in_intel_eco_water(self):
        with tempfile.TemporaryDirectory(prefix="l165-eco-water-tex-") as tmp:
            p9_dir = copy_p9_water(Path(tmp))
            _tamper_file(
                p9_dir / "intel-eco" / "Water.fx",
                [(
                    "float4 b=tex2D(WaterSampler2,i.uv.zw);",
                    "float4 b=tex2D(WaterSampler2,i.uv.zw);\n    float4 extra=tex2D(WaterSampler1,i.uv.zw);",
                )],
            )
            proc = run_audit("--p9-water-dir", p9_dir)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("intel-eco/Water.fx", proc.stderr)
        self.assertIn("tex2d_sites=3", proc.stderr)

    def test_rejects_second_tex2d_in_intel_eco_wave(self):
        with tempfile.TemporaryDirectory(prefix="l165-eco-wave-tex-") as tmp:
            p9_dir = copy_p9_water(Path(tmp))
            _tamper_file(
                p9_dir / "intel-eco" / "Wave.fx",
                [(
                    "float4 tint=tex2D(Sampler,o.uv)*o.color;",
                    "float4 tint=tex2D(Sampler,o.uv)*tex2D(Sampler,o.uv*0.5)*o.color;",
                )],
            )
            proc = run_audit("--p9-water-dir", p9_dir)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("intel-eco/Wave.fx", proc.stderr)
        self.assertIn("tex2d_sites=2", proc.stderr)

    def test_rejects_for_loop_in_intel_eco(self):
        with tempfile.TemporaryDirectory(prefix="l165-eco-loop-") as tmp:
            p9_dir = copy_p9_water(Path(tmp))
            _tamper_file(
                p9_dir / "intel-eco" / "Water.fx",
                [(
                    WATER_ALPHA_LINE,
                    f"{WATER_ALPHA_LINE}\n    for (int k = 0; k < 2; k++) {{ alpha += 0.01; }}",
                )],
            )
            proc = run_audit("--p9-water-dir", p9_dir)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("intel-eco/Water.fx", proc.stderr)
        self.assertIn("loop_sites=1", proc.stderr)

    def test_rejects_ps_position_semantic_variants(self):
        with tempfile.TemporaryDirectory(prefix="l165-eco-pos-") as tmp:
            root = Path(tmp)
            # 1. Direct POSITION parameter on PixelNormal
            p9_direct = copy_p9_water(root / "direct")
            _tamper_file(
                p9_direct / "intel-eco" / "Water.fx",
                [(WATER_PS_SIG, "float4 PixelNormal(WaterPSIn i, float4 badPos : POSITION) : COLOR0 {")],
            )
            proc_direct = run_audit("--p9-water-dir", p9_direct)

            # 2. Dedicated PS-only input struct carrying POSITION
            p9_struct = copy_p9_water(root / "struct")
            _tamper_file(
                p9_struct / "gpu-max" / "Wave.fx",
                [(
                    WAVE_PS_STRUCT,
                    "struct WavePSIn { float4 clip:POSITION; float4 color:COLOR0; float2 uv:TEXCOORD0; };",
                )],
            )
            proc_struct = run_audit("--p9-water-dir", p9_struct)

            # 3. Reading POSITION field from shared VS output struct inside PS body
            p9_read = copy_p9_water(root / "read")
            _tamper_file(
                p9_read / "intel-eco" / "Water.fx",
                [
                    (WATER_PS_SIG, "float4 PixelNormal(WaterVSOut i) : COLOR0 {"),
                    (WATER_ALPHA_LINE, f"{WATER_ALPHA_LINE[:-1]} + i.clip.x;"),
                ],
            )
            proc_read = run_audit("--p9-water-dir", p9_read)

        self.assertNotEqual(proc_direct.returncode, 0)
        self.assertIn("POSITION", proc_direct.stderr)
        self.assertNotEqual(proc_struct.returncode, 0)
        self.assertIn("gpu-max/Wave.fx", proc_struct.stderr)
        self.assertIn("POSITION", proc_struct.stderr)
        self.assertNotEqual(proc_read.returncode, 0)
        self.assertIn("reads forbidden POSITION field", proc_read.stderr)

    def test_rejects_pow_trig_profile_alu_and_missing_sampler_register(self):
        with tempfile.TemporaryDirectory(prefix="l165-eco-math-") as tmp:
            root = Path(tmp)
            # pow + sin + ps_3_0 in intel-eco
            p9_math = copy_p9_water(root / "math")
            _tamper_file(
                p9_math / "intel-eco" / "Water.fx",
                [
                    ("compile ps_2_0 PixelNormal()", "compile ps_3_0 PixelNormal()"),
                    (WATER_ALPHA_LINE, "float alpha=pow(depth, 2.0) + sin(depth);"),
                ],
            )
            proc_math = run_audit("--p9-water-dir", p9_math)

            # Missing explicit register(sN) on sampler2D in gpu-max
            p9_reg = copy_p9_water(root / "reg")
            _tamper_file(
                p9_reg / "gpu-max" / "Wave.fx",
                [("sampler2D Sampler : register(s0)", "sampler2D Sampler")],
            )
            proc_reg = run_audit("--p9-water-dir", p9_reg)

            # Exceed static ALU budget (> 48 slots) without pow/trig/loops
            p9_alu = copy_p9_water(root / "alu")
            heavy_expr = " + ".join(["gloss * depth"] * 20)
            _tamper_file(
                p9_alu / "intel-eco" / "Water.fx",
                [(WATER_ALPHA_LINE, f"{WATER_ALPHA_LINE[:-1]} + ({heavy_expr});")],
            )
            proc_alu = run_audit("--p9-water-dir", p9_alu)

        self.assertNotEqual(proc_math.returncode, 0)
        self.assertIn("profile=ps_3_0", proc_math.stderr)
        self.assertIn("pow_sites=1", proc_math.stderr)
        self.assertIn("trig_sites=1", proc_math.stderr)
        self.assertNotEqual(proc_reg.returncode, 0)
        self.assertIn("register(sN)", proc_reg.stderr)
        self.assertNotEqual(proc_alu.returncode, 0)
        self.assertIn("estimated_alu_slots=", proc_alu.stderr)

    def test_legacy_resource_root_backward_compatible(self):
        with tempfile.TemporaryDirectory(prefix="l165-eco-legacy-") as tmp:
            root = Path(tmp)
            shaders_dir = root / "Resource" / "AppleMain" / "ClientShaders"
            shaders_dir.mkdir(parents=True)
            for name in ("DamageFont.fx", "Silhouette.fx", "Texture.fx"):
                (shaders_dir / name).write_text(LEGACY_FX_TEMPLATE, encoding="latin1")
            proc = run_audit("--resource-root", root / "Resource")
        self.assertEqual(proc.returncode, 0, f"legacy mode failed: {proc.stderr}")
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["schema"], 1)
        self.assertNotIn("p9_water_audit", payload)
        self.assertEqual(set(payload["shader_files"].keys()), {"DamageFont.fx", "Silhouette.fx", "Texture.fx"})
        for name in ("DamageFont.fx", "Silhouette.fx", "Texture.fx"):
            row = payload["shader_files"][name]
            self.assertEqual(row["profile"], "ps_2_0")
            self.assertEqual(row["tex2d_sites"], 1)
            self.assertIsNone(row["native_instruction_slots"])


if __name__ == "__main__":
    unittest.main()
