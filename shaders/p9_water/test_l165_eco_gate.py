"""
职责：验证 tools/audit-client-shaders.py 的 intel-eco 核显红线门禁与旧参数向后兼容。
上下游：上游读取 shaders/p9_water/*.fx 与 docs/P4_SHADER_AUDIT.json，下游调用 tools/audit-client-shaders.py CLI。
线程不变量：仅在 pytest 临时目录写入篡改夹具，绝不修改仓库原始 .fx 着色器源码。
验证方法：在仓库根目录运行 pytest shaders/p9_water/test_l165_eco_gate.py -v。
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
AUDIT_SCRIPT = REPO_ROOT / "tools" / "audit-client-shaders.py"
P9_WATER_DIR = REPO_ROOT / "shaders" / "p9_water"
AUDIT_REPORT = REPO_ROOT / "docs" / "P4_SHADER_AUDIT.json"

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


def test_real_p9_water_passes_and_matches_synced_report():
    proc = run_audit("--p9-water-dir", P9_WATER_DIR)
    assert proc.returncode == 0, f"expected pass, stderr={proc.stderr}"
    payload = json.loads(proc.stdout)
    audit = payload["p9_water_audit"]
    assert audit["all_passed"] is True
    assert audit["enforced"] is True
    expected_keys = {
        "gpu-max/Water.fx",
        "gpu-max/Wave.fx",
        "intel-eco/Water.fx",
        "intel-eco/Wave.fx",
    }
    assert set(audit["files"].keys()) == expected_keys
    for key in expected_keys:
        entry = audit["files"][key]
        assert entry["gate_passed"] is True
        assert entry["native_instruction_slots"] is None
        assert entry["alu_slot_basis"] == "static_source_estimate_not_fxc"
    assert audit["files"]["intel-eco/Water.fx"]["tex2d_sites"] <= 2
    assert audit["files"]["intel-eco/Wave.fx"]["tex2d_sites"] <= 1
    assert audit["files"]["intel-eco/Water.fx"]["estimated_alu_slots"] <= 48
    assert audit["files"]["intel-eco/Wave.fx"]["estimated_alu_slots"] <= 48

    report = json.loads(AUDIT_REPORT.read_text(encoding="utf-8"))
    assert set(report["shader_files"].keys()) == {"DamageFont.fx", "Silhouette.fx", "Texture.fx"}
    assert report["p9_water_audit"] == audit


def test_rejects_third_tex2d_in_intel_eco_water(tmp_path):
    p9_dir = copy_p9_water(tmp_path)
    water = p9_dir / "intel-eco" / "Water.fx"
    text = water.read_text(encoding="latin1")
    tampered = text.replace(
        "float4 b=tex2D(WaterSampler2,i.uv.zw);",
        "float4 b=tex2D(WaterSampler2,i.uv.zw);\n    float4 extra=tex2D(WaterSampler1,i.uv.zw);",
        1,
    )
    water.write_text(tampered, encoding="latin1")
    proc = run_audit("--p9-water-dir", p9_dir)
    assert proc.returncode != 0
    assert "intel-eco/Water.fx" in proc.stderr
    assert "tex2d_sites=3" in proc.stderr


def test_rejects_second_tex2d_in_intel_eco_wave(tmp_path):
    p9_dir = copy_p9_water(tmp_path)
    wave = p9_dir / "intel-eco" / "Wave.fx"
    text = wave.read_text(encoding="latin1")
    tampered = text.replace(
        "float4 tint=tex2D(Sampler,o.uv)*o.color;",
        "float4 tint=tex2D(Sampler,o.uv)*tex2D(Sampler,o.uv*0.5)*o.color;",
        1,
    )
    wave.write_text(tampered, encoding="latin1")
    proc = run_audit("--p9-water-dir", p9_dir)
    assert proc.returncode != 0
    assert "intel-eco/Wave.fx" in proc.stderr
    assert "tex2d_sites=2" in proc.stderr


def test_rejects_for_loop_in_intel_eco(tmp_path):
    p9_dir = copy_p9_water(tmp_path)
    water = p9_dir / "intel-eco" / "Water.fx"
    text = water.read_text(encoding="latin1")
    tampered = text.replace(
        "float alpha=sqrt(depth);",
        "float alpha=sqrt(depth);\n    for (int k = 0; k < 2; k++) { alpha += 0.01; }",
        1,
    )
    water.write_text(tampered, encoding="latin1")
    proc = run_audit("--p9-water-dir", p9_dir)
    assert proc.returncode != 0
    assert "intel-eco/Water.fx" in proc.stderr
    assert "loop_sites=1" in proc.stderr


def test_rejects_ps_position_semantic_variants(tmp_path):
    # 1. Direct POSITION parameter on PixelNormal
    p9_direct = copy_p9_water(tmp_path / "direct")
    water = p9_direct / "intel-eco" / "Water.fx"
    water_src = water.read_text(encoding="latin1")
    water_direct = water_src.replace(
        "float4 PixelNormal(WaterPSIn i) : COLOR0 {",
        "float4 PixelNormal(WaterPSIn i, float4 badPos : POSITION) : COLOR0 {",
        1,
    )
    assert water_direct != water_src
    water.write_text(water_direct, encoding="latin1")
    proc_direct = run_audit("--p9-water-dir", p9_direct)
    assert proc_direct.returncode != 0
    assert "POSITION" in proc_direct.stderr

    # 2. Dedicated PS-only input struct carrying POSITION
    p9_struct = copy_p9_water(tmp_path / "struct")
    wave = p9_struct / "gpu-max" / "Wave.fx"
    wave_src = wave.read_text(encoding="latin1")
    wave_struct = wave_src.replace(
        "struct WavePSIn { float4 color:COLOR0; float2 uv:TEXCOORD0; };",
        "struct WavePSIn { float4 clip : POSITION; float4 color:COLOR0; float2 uv:TEXCOORD0; };",
        1,
    )
    assert wave_struct != wave_src
    wave.write_text(wave_struct, encoding="latin1")
    proc_struct = run_audit("--p9-water-dir", p9_struct)
    assert proc_struct.returncode != 0
    assert "gpu-max/Wave.fx" in proc_struct.stderr
    assert "POSITION" in proc_struct.stderr

    # 3. Reading POSITION field from shared VS output struct inside PS body
    p9_read = copy_p9_water(tmp_path / "read")
    water_read = p9_read / "intel-eco" / "Water.fx"
    water_read_src = water_read.read_text(encoding="latin1")
    water_read_tampered = water_read_src.replace(
        "float4 PixelNormal(WaterPSIn i) : COLOR0 {",
        "float4 PixelNormal(WaterVSOut i) : COLOR0 {",
        1,
    ).replace(
        "float alpha=smoothstep(0.0,0.04,depth)*sqrt(max(depth,1e-6));",
        "float alpha=smoothstep(0.0,0.04,depth)*sqrt(max(depth,1e-6)) + i.clip.x;",
        1,
    )
    assert water_read_tampered != water_read_src
    water_read.write_text(water_read_tampered, encoding="latin1")
    proc_read = run_audit("--p9-water-dir", p9_read)
    assert proc_read.returncode != 0
    assert "POSITION" in proc_read.stderr

    # 4. Shared VS output struct carrying POSITION in ps_3_0 without reading i.clip in PS body
    p9_shared = copy_p9_water(tmp_path / "shared_ps30")
    gpu_water = p9_shared / "gpu-max" / "Water.fx"
    gpu_water_src = gpu_water.read_text(encoding="latin1")
    gpu_water_shared = gpu_water_src.replace(
        "float4 PixelNormal(WaterPSIn i) : COLOR0 {",
        "float4 PixelNormal(WaterVSOut i) : COLOR0 {",
        1,
    )
    assert gpu_water_shared != gpu_water_src
    assert "i.clip" not in gpu_water_shared
    gpu_water.write_text(gpu_water_shared, encoding="latin1")
    proc_shared = run_audit("--p9-water-dir", p9_shared)
    assert proc_shared.returncode != 0
    assert "gpu-max/Water.fx" in proc_shared.stderr
    assert "POSITION" in proc_shared.stderr


def test_rejects_pow_trig_profile_alu_and_missing_sampler_register(tmp_path):
    # pow + sin + ps_3_0 in intel-eco
    p9_math = copy_p9_water(tmp_path / "math")
    water = p9_math / "intel-eco" / "Water.fx"
    text = water.read_text(encoding="latin1")
    text = text.replace("compile ps_2_0 PixelNormal()", "compile ps_3_0 PixelNormal()", 1)
    text = text.replace("float alpha=sqrt(depth);", "float alpha=pow(depth, 2.0) + sin(depth);", 1)
    water.write_text(text, encoding="latin1")
    proc_math = run_audit("--p9-water-dir", p9_math)
    assert proc_math.returncode != 0
    assert "profile=ps_3_0" in proc_math.stderr
    assert "pow_sites=1" in proc_math.stderr
    assert "trig_sites=1" in proc_math.stderr

    # Missing explicit register(sN) on sampler2D in gpu-max
    p9_reg = copy_p9_water(tmp_path / "reg")
    wave = p9_reg / "gpu-max" / "Wave.fx"
    wave.write_text(
        wave.read_text(encoding="latin1").replace("sampler2D Sampler : register(s0)", "sampler2D Sampler", 1),
        encoding="latin1",
    )
    proc_reg = run_audit("--p9-water-dir", p9_reg)
    assert proc_reg.returncode != 0
    assert "register(sN)" in proc_reg.stderr

    # Exceed static ALU budget (> 48 slots) without pow/trig/loops
    p9_alu = copy_p9_water(tmp_path / "alu")
    water_alu = p9_alu / "intel-eco" / "Water.fx"
    heavy_expr = " + ".join(["gloss * depth"] * 20)
    water_alu.write_text(
        water_alu.read_text(encoding="latin1").replace(
            "float alpha=sqrt(depth);",
            f"float alpha=sqrt(depth) + ({heavy_expr});",
            1,
        ),
        encoding="latin1",
    )
    proc_alu = run_audit("--p9-water-dir", p9_alu)
    assert proc_alu.returncode != 0
    assert "estimated_alu_slots=" in proc_alu.stderr


def test_legacy_resource_root_backward_compatible(tmp_path):
    shaders_dir = tmp_path / "Resource" / "AppleMain" / "ClientShaders"
    shaders_dir.mkdir(parents=True)
    for name in ("DamageFont.fx", "Silhouette.fx", "Texture.fx"):
        (shaders_dir / name).write_text(LEGACY_FX_TEMPLATE, encoding="latin1")
    proc = run_audit("--resource-root", tmp_path / "Resource")
    assert proc.returncode == 0, f"legacy mode failed: {proc.stderr}"
    payload = json.loads(proc.stdout)
    assert payload["schema"] == 1
    assert "p9_water_audit" not in payload
    assert set(payload["shader_files"].keys()) == {"DamageFont.fx", "Silhouette.fx", "Texture.fx"}
    for name in ("DamageFont.fx", "Silhouette.fx", "Texture.fx"):
        row = payload["shader_files"][name]
        assert row["profile"] == "ps_2_0"
        assert row["tex2d_sites"] == 1
        assert row["native_instruction_slots"] is None
