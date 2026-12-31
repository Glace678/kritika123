#!/usr/bin/env python3
# 【模块职责】验证 shaders/p9_face_sdf.fx 的只读跨卡合规审计契约与修复后自动转 PASS 行为。
# 【上游入口与下游输出】通过标准 unittest 调用 tools/audit-client-shaders.py，校验 docs/P4_SHADER_AUDIT.json 与临时夹具。
# 【线程模型与不变量】所有合成夹具写入独立临时目录，严格只读访问 shaders/p9_face_sdf.fx，不修改任何锁外着色器。
# 【安全修改指南】保持对缺失 vs_3_0、缺失 register(s0/s1)、非阻断告警与修复后 PASS 转换的回归断言。
"""Read-only D3D9 cross-GPU compatibility contract tests for p9_face_sdf.fx and p9_water shaders."""

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
AUDIT_SCRIPT = REPO_ROOT / "tools" / "audit-client-shaders.py"
FACE_SDF_PATH = REPO_ROOT / "shaders" / "p9_face_sdf.fx"
AUDIT_JSON_PATH = REPO_ROOT / "docs" / "P4_SHADER_AUDIT.json"

FIXED_FACE_SDF_FX = """\
// Synthetic fixed p9_face_sdf.fx fixture (not written to repo).
texture LightA, LightB;
float4x4 WorldViewProjection : WORLDVIEWPROJECTION;
sampler2D leftSDF : register(s0) = sampler_state {
    Texture=<LightA>; AddressU=CLAMP; AddressV=CLAMP; MinFilter=LINEAR; MagFilter=LINEAR; MipFilter=LINEAR;
};
sampler2D rightSDF : register(s1) = sampler_state {
    Texture=<LightB>; AddressU=CLAMP; AddressV=CLAMP; MinFilter=LINEAR; MagFilter=LINEAR; MipFilter=LINEAR;
};
float DirectionFraction = 0;
float EdgeGain = 26.0;
float3 Shade = float3(.57, .255, .29);
float3 Key = float3(1, .753, .59);
struct FaceOut { float4 pos : POSITION; float2 uv : TEXCOORD0; };
FaceOut FaceVS(float3 pos : POSITION, float2 uv : TEXCOORD0) {
    FaceOut o;
    o.pos = mul(float4(pos, 1), WorldViewProjection);
    o.uv = uv;
    return o;
}
float4 FacePS(float2 uv : TEXCOORD0) : COLOR0 {
    float sdf = lerp(tex2D(leftSDF, uv).r, tex2D(rightSDF, uv).r, saturate(DirectionFraction));
    float gain = max(EdgeGain, 0.001);
    float band = saturate((sdf - .5) * gain + .5);
    return float4(lerp(Shade, Key, band * band * (3 - 2 * band)), 1);
}
technique HD {
    pass Face {
        VertexShader = compile vs_3_0 FaceVS();
        PixelShader = compile ps_3_0 FacePS();
    }
}
technique Eco {
    pass Face {
        PixelShader = compile ps_2_0 FacePS();
    }
}
"""

LEGACY_STUB_FX = """\
float4 Normal_PS20(float2 uv : TEXCOORD0) : COLOR0 {
    return tex2D(s0, uv) * 1.0;
}
technique T0 { pass P0 { PixelShader = compile ps_2_0 Normal_PS20(); } }
"""


def _load_audit_module():
    spec = importlib.util.spec_from_file_location("audit_client_shaders", AUDIT_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestL165ShaderCompat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.audit = _load_audit_module()

    def test_repo_face_sdf_triggers_non_blocking_warnings_and_stays_readonly(self):
        before_sha = _sha256(FACE_SDF_PATH)
        before_bytes = FACE_SDF_PATH.stat().st_size

        report = self.audit.inspect_face_sdf(FACE_SDF_PATH)

        self.assertEqual(_sha256(FACE_SDF_PATH), before_sha)
        self.assertEqual(FACE_SDF_PATH.stat().st_size, before_bytes)
        self.assertEqual(report["path"], "shaders/p9_face_sdf.fx")
        self.assertEqual(report["sha256"], before_sha)
        self.assertTrue(report["read_only"])
        self.assertTrue(report["source_preserved"])
        self.assertFalse(report["blocking"])
        self.assertEqual(report["status"], "WARN")
        self.assertFalse(report["checks"]["ps_3_0_paired_with_vs_3_0"])
        self.assertFalse(report["checks"]["all_samplers_have_register"])
        self.assertFalse(report["checks"]["edge_gain_guarded"])

        warning_codes = [w["code"] for w in report["warnings"]]
        self.assertEqual(warning_codes, ["MISSING_VS_3_0_FOR_PS_3_0", "MISSING_SAMPLER_REGISTER"])
        self.assertEqual(report["warnings"][0]["technique"], "HD")
        self.assertEqual(report["warnings"][0]["pass"], "Face")
        self.assertEqual(report["warnings"][1]["samplers"], ["leftSDF", "rightSDF"])
        self.assertEqual([a["code"] for a in report["advisories"]], ["UNBOUNDED_EDGE_GAIN"])
        self.assertEqual(len(report["post_unlock_patch_checklist"]), 3)

    def test_fixed_face_sdf_auto_transitions_to_pass(self):
        with tempfile.TemporaryDirectory(prefix="l165-face-sdf-") as tmp:
            fixed_path = Path(tmp) / "p9_face_sdf.fx"
            fixed_path.write_text(FIXED_FACE_SDF_FX, encoding="utf-8")
            report = self.audit.inspect_face_sdf(fixed_path)

        self.assertEqual(report["status"], "PASS")
        self.assertFalse(report["blocking"])
        self.assertTrue(report["checks"]["ps_3_0_paired_with_vs_3_0"])
        self.assertTrue(report["checks"]["all_samplers_have_register"])
        self.assertTrue(report["checks"]["edge_gain_guarded"])
        self.assertEqual(report["warnings"], [])
        self.assertEqual(report["advisories"], [])
        self.assertEqual(report["post_unlock_patch_checklist"], [])

    def test_partial_fixes_and_duplicate_registers_remain_warn(self):
        with tempfile.TemporaryDirectory(prefix="l165-face-partial-") as tmp:
            root = Path(tmp)
            only_vs = root / "only_vs.fx"
            only_vs.write_text(
                FIXED_FACE_SDF_FX.replace(" : register(s0)", "").replace(" : register(s1)", ""),
                encoding="utf-8",
            )
            only_reg = root / "only_reg.fx"
            only_reg.write_text(
                FIXED_FACE_SDF_FX.replace("VertexShader = compile vs_3_0 FaceVS();", ""),
                encoding="utf-8",
            )
            dup_reg = root / "dup_reg.fx"
            dup_reg.write_text(FIXED_FACE_SDF_FX.replace("register(s1)", "register(s0)"), encoding="utf-8")

            r_vs = self.audit.inspect_face_sdf(only_vs)
            r_reg = self.audit.inspect_face_sdf(only_reg)
            r_dup = self.audit.inspect_face_sdf(dup_reg)

        self.assertEqual(r_vs["status"], "WARN")
        self.assertEqual([w["code"] for w in r_vs["warnings"]], ["MISSING_SAMPLER_REGISTER"])
        self.assertEqual(r_reg["status"], "WARN")
        self.assertEqual([w["code"] for w in r_reg["warnings"]], ["MISSING_VS_3_0_FOR_PS_3_0"])
        self.assertEqual(r_dup["status"], "WARN")
        self.assertEqual([w["code"] for w in r_dup["warnings"]], ["DUPLICATE_SAMPLER_REGISTER"])

    def test_p9_water_shaders_pass_cross_gpu_audit(self):
        water_dir = REPO_ROOT / "shaders" / "p9_water"
        fx_files = sorted(water_dir.glob("*/*.fx"))
        self.assertEqual(len(fx_files), 4)
        for fx_path in fx_files:
            report = self.audit.inspect_face_sdf(fx_path)
            self.assertEqual(report["status"], "PASS", f"unexpected warning in {fx_path}")
            self.assertEqual(report["warnings"], [], f"unexpected warnings in {fx_path}")

    def test_audit_json_matches_live_face_sdf_audit(self):
        recorded = json.loads(AUDIT_JSON_PATH.read_text(encoding="utf-8"))
        self.assertEqual(sorted(recorded["shader_files"].keys()), ["DamageFont.fx", "Silhouette.fx", "Texture.fx"])
        live = self.audit.inspect_face_sdf(FACE_SDF_PATH)
        self.assertEqual(recorded["face_sdf_audit"], live)

    def test_cli_face_sdf_only_and_resource_root_non_blocking(self):
        proc = subprocess.run(
            [sys.executable, str(AUDIT_SCRIPT), "--face-sdf-only"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        only_doc = json.loads(proc.stdout)
        self.assertEqual(only_doc["face_sdf_audit"]["status"], "WARN")
        self.assertFalse(only_doc["face_sdf_audit"]["blocking"])

        with tempfile.TemporaryDirectory(prefix="l165-res-") as tmp:
            res = Path(tmp) / "Resource"
            shaders_dir = res / "AppleMain" / "ClientShaders"
            shaders_dir.mkdir(parents=True)
            for name in self.audit.NAMES:
                (shaders_dir / name).write_text(LEGACY_STUB_FX, encoding="utf-8")
            out_json = Path(tmp) / "audit.json"
            proc_full = subprocess.run(
                [sys.executable, str(AUDIT_SCRIPT), "--resource-root", str(res), "--output", str(out_json)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_full.returncode, 0, proc_full.stderr)
            full_doc = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(sorted(full_doc["shader_files"].keys()), ["DamageFont.fx", "Silhouette.fx", "Texture.fx"])
        self.assertEqual(full_doc["face_sdf_audit"]["status"], "WARN")


if __name__ == "__main__":
    unittest.main()
