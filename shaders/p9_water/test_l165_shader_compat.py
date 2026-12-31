#!/usr/bin/env python3
# 【模块职责】验证 shaders/p9_face_sdf.fx 的只读跨卡合规审计契约与修复后自动转 PASS 行为。
# 【上游入口与下游输出】通过标准 unittest 调用 tools/audit-client-shaders.py，校验 docs/P4_SHADER_AUDIT.json 与临时夹具。
# 【线程模型与不变量】所有合成夹具写入独立临时目录，严格只读访问 shaders/p9_face_sdf.fx，不修改任何锁外着色器。
# 【安全修改指南】保持对缺失 vs_3_0、缺失 register(s0/s1)、非阻断告警与修复后 PASS 转换的回归断言。
"""Read-only D3D9 cross-GPU compatibility contract tests for p9_face_sdf.fx and p9_water shaders."""

import hashlib
import importlib.util
import json
import math
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from pathlib import Path

WATER_ROOT = Path(__file__).resolve().parent
REPO_ROOT = WATER_ROOT.parents[1]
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
        with TemporaryDirectory(prefix="l165-face-sdf-") as tmp:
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
        with TemporaryDirectory(prefix="l165-face-partial-") as tmp:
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
        # Git's frozen report describes LF bytes; Windows may check out the same source as CRLF.
        # Check both hashes, rather than dropping the byte evidence to make Windows pass.
        raw = FACE_SDF_PATH.read_bytes()
        source = raw.replace(b"\r\n", b"\n")
        frozen = recorded["face_sdf_audit"]
        self.assertEqual((len(source), hashlib.sha256(source).hexdigest()), (frozen["bytes"], frozen["sha256"]))
        self.assertEqual(live, {**frozen, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})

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

        with TemporaryDirectory(prefix="l165-res-") as tmp:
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


_BLEND_STATES = (
    "Lighting=false", "ZEnable=true", "ZWriteEnable=false", "AlphaBlendEnable=true",
    "SrcBlend=SrcAlpha", "DestBlend=InvSrcAlpha",
)
_WATER_AND_WAVE = {
    "Water.fx": {
        "technique": "Shader2",
        "samplers": ("register(s0)", "register(s1)"),
        "bindings": ("WorldView", "Projection", "textureTransform1", "textureTransform2",
                     "WaterSampler1", "WaterSampler2", "RenderingPass_Map_Water"),
        "states": ("CullMode=CW", "FillMode=Solid", *_BLEND_STATES),
    },
    "Wave.fx": {
        "technique": "FixedFunction",
        "samplers": ("register(s0)",),
        "bindings": ("WorldViewProjection", "diffuse_tex", "RenderingPass_Map_Water"),
        "states": ("ColorWriteEnable=Red|Green|Blue", "CullMode=CW", *_BLEND_STATES),
    },
}
SHADER_SPECS = {
    (tier, name): {**contract, "vs_profile": "vs_" + profile, "ps_profile": "ps_" + profile}
    for tier, profile in (("gpu-max", "3_0"), ("intel-eco", "2_0"))
    for name, contract in _WATER_AND_WAVE.items()
}


def _strip_comments(source: str) -> str:
    no_block = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    return re.sub(r"//[^\n]*", "", no_block)


def _extract_structs(source: str) -> dict[str, str]:
    pattern = re.compile(r"\bstruct\s+(\w+)\s*\{([^}]*)\}\s*;", re.DOTALL)
    return {match.group(1): match.group(2) for match in pattern.finditer(source)}


def _extract_semantics(struct_body: str) -> list[str]:
    return [m.group(1).upper() for m in re.finditer(r":\s*([A-Za-z0-9_]+)\s*;", struct_body)]


def _inside(source, start, opening, closing):
    depth = 1
    for index in range(start, len(source)):
        char = source[index]
        if char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return source[start:index]
    raise AssertionError(f"未闭合的 {opening}{closing} 分隔符")


def _extract_function_body(source: str, func_name: str) -> str:
    sig = re.search(rf"\b{re.escape(func_name)}\s*\([^)]*\)[^{{]*\{{", source)
    if not sig:
        raise AssertionError(f"未找到函数定义: {func_name}")
    return _inside(source, sig.end(), "{", "}")


def _extract_call_args(body: str, func_name: str) -> list[str]:
    return [_inside(body, m.end(), "(", ")") for m in re.finditer(rf"\b{re.escape(func_name)}\s*\(", body)]


def _split_top_level_args(arg_str: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    start = 0
    for idx, char in enumerate(arg_str):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(arg_str[start:idx].strip())
            start = idx + 1
    tail = arg_str[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _has_positive_max_floor(expr: str) -> bool:
    match = re.fullmatch(r"max\s*\((.*)\)", expr.strip(), flags=re.DOTALL)
    if not match:
        return False
    args = _split_top_level_args(match.group(1))
    if len(args) != 2:
        return False
    for candidate in args:
        try:
            if float(candidate) > 0.0:
                return True
        except ValueError:
            continue
    return False


def _read_shader(tier: str, name: str) -> str:
    return _strip_comments((WATER_ROOT / tier / name).read_text(encoding="utf-8"))


class TestL165WaterShaderCompat(unittest.TestCase):
    """验证 4 份水面着色器的跨卡 D3D9 语义合规、数值安全与打包契约。"""

    def test_vs_ps_structs_split_and_no_position_in_ps(self) -> None:
        for (tier, name), spec in SHADER_SPECS.items():
            with self.subTest(shader=f"{tier}/{name}"):
                src = _read_shader(tier, name)
                structs = _extract_structs(src)
                vs_m = re.search(rf"VertexShader\s*=\s*compile\s+{spec['vs_profile']}\s+(\w+)\s*\(", src)
                ps_m = re.search(rf"PixelShader\s*=\s*compile\s+{spec['ps_profile']}\s+(\w+)\s*\(", src)
                self.assertIsNotNone(vs_m, "缺少 VertexShader 编译声明")
                self.assertIsNotNone(ps_m, "缺少 PixelShader 编译声明")

                vs_func, ps_func = vs_m.group(1), ps_m.group(1)
                vs_sig = re.search(rf"\b(\w+)\s+{re.escape(vs_func)}\s*\(", src)
                ps_sig = re.search(rf"\bfloat4\s+{re.escape(ps_func)}\s*\(\s*(\w+)\s+\w+\s*\)", src)
                self.assertIsNotNone(vs_sig, "未解析到 VS 返回结构体")
                self.assertIsNotNone(ps_sig, "未解析到 PS 输入结构体")

                vs_struct, ps_struct = vs_sig.group(1), ps_sig.group(1)
                self.assertNotEqual(vs_struct, ps_struct, "VS 与 PS 禁止复用同一结构体")
                self.assertIn(vs_struct, structs)
                self.assertIn(ps_struct, structs)

                vs_sem = _extract_semantics(structs[vs_struct])
                ps_sem = _extract_semantics(structs[ps_struct])
                self.assertIn("POSITION", vs_sem, "VS 输出结构体必须保留 POSITION")
                self.assertNotIn("POSITION", ps_sem, "PS 输入结构体禁止包含 POSITION 语义")
                self.assertEqual([s for s in vs_sem if s != "POSITION"], ps_sem)

    def test_vs_output_struct_explicitly_zero_initialized(self) -> None:
        for (tier, name), spec in SHADER_SPECS.items():
            with self.subTest(shader=f"{tier}/{name}"):
                src = _read_shader(tier, name)
                vs_m = re.search(rf"VertexShader\s*=\s*compile\s+{spec['vs_profile']}\s+(\w+)\s*\(", src)
                self.assertIsNotNone(vs_m)
                vs_func = vs_m.group(1)
                vs_sig = re.search(rf"\b(\w+)\s+{re.escape(vs_func)}\s*\(", src)
                self.assertIsNotNone(vs_sig)
                vs_struct = vs_sig.group(1)
                body = _extract_function_body(src, vs_func)
                init_re = rf"\b{re.escape(vs_struct)}\s+\w+\s*=\s*\(\s*{re.escape(vs_struct)}\s*\)\s*0\s*;"
                self.assertRegex(body, init_re, f"{tier}/{name} 的 VS 结构体必须显式零初始化")

    def test_ps_nan_guards_for_pow_sqrt_normalize_and_length(self) -> None:
        for (tier, name), spec in SHADER_SPECS.items():
            with self.subTest(shader=f"{tier}/{name}"):
                src = _read_shader(tier, name)
                ps_m = re.search(rf"PixelShader\s*=\s*compile\s+{spec['ps_profile']}\s+(\w+)\s*\(", src)
                self.assertIsNotNone(ps_m)
                ps_body = _extract_function_body(src, ps_m.group(1))

                self.assertEqual(_extract_call_args(ps_body, "normalize"), [], "PS 中禁止裸 normalize()")
                self.assertEqual(_extract_call_args(ps_body, "length"), [], "PS 中禁止裸 length()")

                for args in _extract_call_args(ps_body, "pow"):
                    pow_parts = _split_top_level_args(args)
                    self.assertEqual(len(pow_parts), 2, f"{tier}/{name} pow 参数异常: {args}")
                    self.assertTrue(
                        _has_positive_max_floor(pow_parts[0]),
                        f"{tier}/{name} 存在未做正下限防护的 pow({args})",
                    )

                for fn_name in ("sqrt", "rsqrt"):
                    for args in _extract_call_args(ps_body, fn_name):
                        self.assertTrue(
                            _has_positive_max_floor(args),
                            f"{tier}/{name} 存在未做正下限防护的 {fn_name}({args})",
                        )

    def test_intel_eco_ps2_texture_sample_budget_preserved(self) -> None:
        water_ps = _extract_function_body(_read_shader("intel-eco", "Water.fx"), "PixelNormal")
        wave_ps = _extract_function_body(_read_shader("intel-eco", "Wave.fx"), "PS")
        self.assertEqual(len(_extract_call_args(water_ps, "tex2D")), 2)
        self.assertEqual(len(_extract_call_args(wave_ps, "tex2D")), 1)

    def test_packager_bindings_and_render_states_preserved(self) -> None:
        for (tier, name), spec in SHADER_SPECS.items():
            with self.subTest(shader=f"{tier}/{name}"):
                raw = (WATER_ROOT / tier / name).read_text(encoding="utf-8")
                self.assertRegex(raw, rf"\btechnique\s+{spec['technique']}\b")
                for token in spec["bindings"] + spec["samplers"] + spec["states"]:
                    self.assertIn(token, raw, f"{tier}/{name} 缺少契约标记: {token}")

    def test_numerical_edge_cases_remain_finite_and_accurate(self) -> None:
        for vec in ((0.0, 0.0, 0.0), (1e-9, -1e-9, 0.0), (0.0, 1.0, 0.0), (-0.36, -0.78, -0.51)):
            dot_v = sum(c * c for c in vec)
            inv_len = 1.0 / math.sqrt(max(dot_v, 1e-6))
            eye = tuple(c * inv_len for c in vec)
            self.assertTrue(all(math.isfinite(c) for c in eye))

        for facing in (0.0, 0.25, 0.5, 0.9, 1.0):
            f = 1.0 - facing
            f2 = f * f
            poly = 0.035 + 0.9 * (f2 * f2 * f)
            ref = 0.035 + 0.9 * ((1.0 - facing) ** 5)
            self.assertTrue(math.isfinite(poly))
            self.assertAlmostEqual(poly, ref, places=12)

        for ndoth in (-1.0, 0.0, 0.5, 0.95, 1.0):
            clamped = max(min(max(ndoth, 0.0), 1.0), 1e-4)
            glint = clamped**42
            self.assertTrue(math.isfinite(glint))
            if ndoth <= 0.0:
                self.assertLess(glint, 1e-45)

        for depth in (-0.1, 0.0, 1e-5, 0.25, 1.0):
            alpha = math.sqrt(max(depth, 1e-6))
            self.assertTrue(math.isfinite(alpha))
            if depth == 0.0:
                self.assertLess(alpha, 0.5 / 255.0)

    def test_p9_shader_packager_build_accepts_updated_shaders(self) -> None:
        tools_dir = str(REPO_ROOT / "tools")
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        from p9_shader_packager import build

        stock_stubs = {
            "Water.fx": (
                b"// stock stub\nWorldView Projection textureTransform1 textureTransform2 "
                b"WaterSampler1 WaterSampler2 RenderingPass_Map_Water\n"
            ),
            "Wave.fx": b"// stock stub\nWorldViewProjection diffuse_tex RenderingPass_Map_Water\n",
        }
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "stock"
            (root / "Water").mkdir(parents=True)
            for name, content in stock_stubs.items():
                (root / "Water" / name).write_bytes(content)
            for tier in ("gpu-max", "intel-eco"):
                out_dir = Path(tmp) / f"out-{tier}"
                staged = build(root, out_dir, tier, archive=False)
                self.assertEqual(len(staged), 2)


if __name__ == "__main__":
    unittest.main()
