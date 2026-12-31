#!/usr/bin/env python3
# 【模块职责】验证 L193 HLSL/FX 静态审计引擎对 9 类合成样本的检出/豁免准确率及全仓 25 份真实着色器零误报回归。
# 【上游入口与下游输出】通过 python3 -m unittest 直接执行，调用 texture_shader_budget_audit 的公开 API 与 CLI。
# 【线程模型与不变量】纯内存与临时目录测试，绝不修改仓库现存着色器、基线 JSON 或存量审计脚本。
# 【安全修改指南】保持 450 行/50 行/三层嵌套约束；新增审计规则时须同步补充正向检出与负向豁免用例。
"""Unit and full-repo regression tests for tools/asset_auditor/texture_shader_budget_audit.py."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

_AUDITOR_DIR = str(Path(__file__).resolve().parent)
if _AUDITOR_DIR not in sys.path:
    sys.path.insert(0, _AUDITOR_DIR)

import texture_shader_budget_audit as auditor  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]

SAMPLE_NORMAL_CEL = """
// Safe cartoon cel-shading shader with explicit registers and guards.
#ifndef CEL_SHADER_HLSL
#define CEL_SHADER_HLSL
#ifdef USE_RIM_LIGHT
static const float RIM_GAIN = 0.25;
#endif
sampler2D DiffuseMap : register(s0);
struct VS_OUT {
    float4 pos : SV_POSITION;
    float2 uv : TEXCOORD0;
    float3 normal : NORMAL0;
};
VS_OUT MainVS(float4 p : POSITION0, float2 uv : TEXCOORD0, float3 n : NORMAL0) {
    VS_OUT o = (VS_OUT)0;
    o.pos = p;
    o.uv = uv;
    o.normal = n * rsqrt(max(dot(n, n), 1e-6));
    return o;
}
float4 MainPS(VS_OUT i) : SV_TARGET {
    float4 albedo = tex2D(DiffuseMap, i.uv);
    float ndl = saturate(dot(i.normal, float3(0.0, 1.0, 0.0)));
    float band = ndl > 0.5 ? 1.0 : 0.65;
    return float4(albedo.rgb * band, 1.0);
}
#endif
"""

SAMPLE_20_MACROS = (
    "// Commented macro should be ignored: #ifdef COMMENTED_FAKE_MACRO\n"
    "/* Block comment macro: #if defined(BLOCK_FAKE_MACRO) */\n"
    + "".join(f"#ifdef FEAT_{i:02d}\nfloat v{i};\n#endif\n" for i in range(20))
    + "float4 PS() : SV_TARGET { return float4(1.0, 1.0, 1.0, 1.0); }\n"
)

SAMPLE_BARE_DIV_ZERO = """
float4 BadPS(float3 n : NORMAL0, float denom : TEXCOORD0) : SV_TARGET {
    float3 z0 = normalize(float3(0, 0, 0));
    float3 z1 = normalize(0);
    float r0 = rcp(0);
    float d0 = 1.0 / denom;
    float3 badN = normalize(n);
    return float4(z0 + z1 + badN, r0 + d0);
}
"""

SAMPLE_SAFE_INLINE_GUARD = """
float4 SafeInlinePS(float3 v : TEXCOORD0, float x : TEXCOORD1) : SV_TARGET {
    float inv = rcp(max(x, 1e-5));
    float3 dir = v * rsqrt(max(dot(v, v), 1e-6));
    float3 n = normalize(max(abs(v), float3(1e-5, 1e-5, 1e-5)));
    float ratio = x / (abs(x) + 1e-4);
    return float4(dir + n, inv + ratio);
}
"""

SAMPLE_SAFE_EARLY_RETURN_RSQRT = """
float3 SafeNormalizeGuard(float3 v) {
    if (!all(isfinite(v))) { return float3(0.0, 0.0, 0.0); }
    float lenSq = dot(v, v);
    if (!(lenSq > 1e-12) || !isfinite(lenSq)) { return float3(0.0, 0.0, 0.0); }
    return v * rsqrt(lenSq);
}
"""

SAMPLE_DEEP_BRANCHES = """
float4 DeepBranchPS(float4 c : COLOR0) : SV_TARGET {
    [branch] if (c.r > 0.1) {
        [flatten] if (c.g > 0.2) {
            if (c.b > 0.3) {
                if (c.a > 0.4) {
                    if (c.r + c.g > 0.5) {
                        return float4(1.0, 0.0, 0.0, 1.0);
                    }
                }
            }
        }
    }
    return c;
}
"""

SAMPLE_SAMPLER_OOB = """
sampler2D Tex0 : register(s0);
sampler2D Tex16 : register(s16);
Texture2D<float4> Srv17 : register(t17);
float4 PS(float2 uv : TEXCOORD0) : SV_TARGET {
    return tex2D(Tex0, uv) + tex2D(Tex16, uv);
}
"""

SAMPLE_UNINIT_OUTPUT = """
struct VS_OUT {
    float4 pos : SV_POSITION;
    float2 uv : TEXCOORD0;
    float3 normal : NORMAL0;
};
VS_OUT BadVS(float4 p : POSITION0) {
    VS_OUT o;
    o.pos = p;
    return o;
}
VS_OUT GoodFullAssignVS(float4 p : POSITION0, float2 uv : TEXCOORD0, float3 n : NORMAL0) {
    VS_OUT o;
    o.pos = p;
    o.uv = uv;
    o.normal = n;
    return o;
}
"""

SAMPLE_COMBINED_BUDGET = (
    "".join(f"#if defined(COMBO_{i:02d})\n#endif\n" for i in range(12))
    + """
sampler2D OverSlot : register(s20);
struct PS_OUT { float4 color : SV_TARGET0; float depth : SV_DEPTH; };
PS_OUT BadCombo(float3 v : TEXCOORD0) {
    PS_OUT o;
    if (v.x > 0.0) { if (v.y > 0.0) { if (v.z > 0.0) { if (v.x > 1.0) { o.color = float4(normalize(0), 1.0); } } } }
    return o;
}
"""
)


class TestSyntheticHLSLSamples(unittest.TestCase):
    def test_01_normal_cel_shader_passes(self) -> None:
        res = auditor.audit_shader_source(SAMPLE_NORMAL_CEL, "synthetic/cel_ok.hlsl", tier="low")
        self.assertTrue(res["passed"])
        self.assertEqual(res["violations"], [])
        self.assertEqual(res["macros"], ["USE_RIM_LIGHT"])
        self.assertEqual(res["variant_count"], 2)
        self.assertEqual(res["max_branch_depth"], 0)

    def test_02_macro_variant_explosion_20_macros(self) -> None:
        res = auditor.audit_shader_source(SAMPLE_20_MACROS, "synthetic/macro_boom.hlsl", tier="high")
        self.assertFalse(res["passed"])
        self.assertEqual(res["macro_count"], 20)
        self.assertEqual(res["variant_count"], 1 << 20)
        self.assertNotIn("COMMENTED_FAKE_MACRO", res["macros"])
        self.assertNotIn("BLOCK_FAKE_MACRO", res["macros"])
        codes = [v["code"] for v in res["violations"]]
        self.assertIn("SHADER_VARIANT_EXPLOSION", codes)

    def test_03_bare_div_by_zero_detected(self) -> None:
        res = auditor.audit_shader_source(SAMPLE_BARE_DIV_ZERO, "synthetic/div_zero.hlsl", tier="low")
        self.assertFalse(res["passed"])
        div_v = [v for v in res["violations"] if v["code"] == "SHADER_POTENTIAL_DIV_BY_ZERO"]
        self.assertEqual(len(div_v), 5)

    def test_04_safe_inline_guard_exempted(self) -> None:
        res = auditor.audit_shader_source(SAMPLE_SAFE_INLINE_GUARD, "synthetic/safe_inline.hlsl", tier="low")
        self.assertTrue(res["passed"])
        self.assertEqual(res["violations"], [])

    def test_05_safe_early_return_rsqrt_exempted(self) -> None:
        res = auditor.audit_shader_source(SAMPLE_SAFE_EARLY_RETURN_RSQRT, "synthetic/safe_rsqrt.hlsl", tier="low")
        self.assertTrue(res["passed"])
        self.assertEqual(res["violations"], [])

    def test_06_deep_dynamic_branches_detected(self) -> None:
        res_low = auditor.audit_shader_source(SAMPLE_DEEP_BRANCHES, "synthetic/deep_if.hlsl", tier="low")
        res_high = auditor.audit_shader_source(SAMPLE_DEEP_BRANCHES, "synthetic/deep_if.hlsl", tier="high")
        self.assertEqual(res_low["max_branch_depth"], 5)
        self.assertFalse(res_low["passed"])
        self.assertFalse(res_high["passed"])
        self.assertIn("SHADER_DYNAMIC_BRANCH_DEPTH", [v["code"] for v in res_low["violations"]])

    def test_07_sampler_slot_out_of_bounds_detected(self) -> None:
        res = auditor.audit_shader_source(SAMPLE_SAMPLER_OOB, "synthetic/sampler_oob.hlsl", tier="low")
        self.assertFalse(res["passed"])
        oob = [v for v in res["violations"] if v["code"] == "SHADER_SAMPLER_OUT_OF_BOUNDS"]
        self.assertEqual(len(oob), 2)

    def test_08_uninitialized_output_semantics_detected(self) -> None:
        res = auditor.audit_shader_source(SAMPLE_UNINIT_OUTPUT, "synthetic/uninit_out.hlsl", tier="low")
        self.assertFalse(res["passed"])
        uninit = [v for v in res["violations"] if v["code"] == "SHADER_UNINITIALIZED_OUTPUT"]
        self.assertEqual(len(uninit), 1)
        self.assertEqual(uninit[0]["function"], "BadVS")
        self.assertIn("uv:TEXCOORD0", uninit[0]["detail"])
        self.assertIn("normal:NORMAL0", uninit[0]["detail"])

    def test_09_combined_budget_violations(self) -> None:
        res = auditor.audit_shader_source(SAMPLE_COMBINED_BUDGET, "synthetic/combo.hlsl", tier="low")
        codes = {v["code"] for v in res["violations"]}
        self.assertTrue({
            "SHADER_VARIANT_EXPLOSION",
            "SHADER_DYNAMIC_BRANCH_DEPTH",
            "SHADER_SAMPLER_OUT_OF_BOUNDS",
            "SHADER_POTENTIAL_DIV_BY_ZERO",
            "SHADER_UNINITIALIZED_OUTPUT",
        }.issubset(codes))


class TestRepositoryShaderRegression(unittest.TestCase):
    def test_full_repo_25_shaders_zero_false_positives(self) -> None:
        report = auditor.audit_repository(REPO_ROOT, tier="low")
        self.assertEqual(report["summary"]["total_files"], 25)
        self.assertEqual(report["summary"]["passed_files"], 25)
        self.assertEqual(report["summary"]["error_count"], 0)
        self.assertTrue(report["summary"]["gate_passed"])
        self.assertTrue(report["baseline"]["loaded"])

        by_path = {f["path"]: f for f in report["files"]}
        for blind_spot in (
            "config/p6_preview.hlsl",
            "native_runtime_bridge/camera_director/caption_msdf.hlsl",
            "native_runtime_bridge/camera_director/self_fade.hlsl",
            "tools/zenith_vulkan_temporal/fullscreen.hlsl",
        ):
            self.assertIn(blind_spot, by_path)
            self.assertTrue(by_path[blind_spot]["passed"])

        for guarded_optics in ("zenith/optics/froxel_godrays.hlsl", "zenith/optics/six_way_vfx.hlsl"):
            div_errs = [v for v in by_path[guarded_optics]["violations"] if v["code"] == "SHADER_POTENTIAL_DIV_BY_ZERO"]
            self.assertEqual(div_errs, [], f"Unexpected div-by-zero false positive in {guarded_optics}")

        self.assertEqual(by_path["zenith/optics/cel_brdf.hlsl"]["macro_count"], 2)
        self.assertEqual(by_path["zenith/optics/cel_brdf.hlsl"]["variant_count"], 4)
        self.assertEqual(by_path["zenith/optics/cel_math.hlsl"]["macro_count"], 1)
        self.assertEqual(by_path["zenith/optics/cel_math.hlsl"]["variant_count"], 2)

        face_warns = [v for v in by_path["shaders/p9_face_sdf.fx"]["violations"] if v["code"] == "SHADER_SAMPLER_MISSING_REGISTER"]
        self.assertEqual(len(face_warns), 2)
        self.assertTrue(all(w.get("baseline_known") for w in face_warns))

    def test_deterministic_json_output_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out1 = Path(tmp) / "r1.json"
            out2 = Path(tmp) / "r2.json"
            rc1 = auditor.main(["--root", str(REPO_ROOT), "--tier", "low", "--strict", "--json-out", str(out1)])
            rc2 = auditor.main(["--root", str(REPO_ROOT), "--tier", "low", "--strict", "--json-out", str(out2)])
            self.assertEqual(rc1, 0)
            self.assertEqual(rc2, 0)
            raw1, raw2 = out1.read_bytes(), out2.read_bytes()
            self.assertEqual(raw1, raw2)
            parsed = json.loads(raw1.decode("utf-8"))
            self.assertEqual(parsed["summary"]["total_files"], 25)


if __name__ == "__main__":
    unittest.main()
