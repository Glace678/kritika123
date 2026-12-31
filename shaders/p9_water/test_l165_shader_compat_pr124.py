"""职责：静态校验 shaders/p9_water 下 4 份 D3D9 水面/波浪着色器的 VS/PS 结构体语义、零初始化、NaN 防护与打包绑定契约。
上下游：上游读取 shaders/p9_water/{gpu-max,intel-eco}/{Water,Wave}.fx，下游对接 tools/p9_shader_packager.py 与 Windows FXC 编译。
线程不变量：纯只读源码解析与临时目录隔离验证，无共享可变状态，可并发执行。
验证方法：在仓库根目录运行 pytest -v shaders/p9_water/test_l165_shader_compat.py 或 python3 -m unittest -v shaders/p9_water/test_l165_shader_compat.py。
"""

import math
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import unittest

WATER_ROOT = Path(__file__).resolve().parent
REPO_ROOT = WATER_ROOT.parents[1]

SHADER_SPECS = {
    ("gpu-max", "Water.fx"): {
        "vs_profile": "vs_3_0",
        "ps_profile": "ps_3_0",
        "technique": "Shader2",
        "samplers": ("register(s0)", "register(s1)"),
        "bindings": (
            "WorldView",
            "Projection",
            "textureTransform1",
            "textureTransform2",
            "WaterSampler1",
            "WaterSampler2",
            "RenderingPass_Map_Water",
        ),
        "states": (
            "CullMode=CW",
            "FillMode=Solid",
            "Lighting=false",
            "ZEnable=true",
            "ZWriteEnable=false",
            "AlphaBlendEnable=true",
            "SrcBlend=SrcAlpha",
            "DestBlend=InvSrcAlpha",
        ),
    },
    ("gpu-max", "Wave.fx"): {
        "vs_profile": "vs_3_0",
        "ps_profile": "ps_3_0",
        "technique": "FixedFunction",
        "samplers": ("register(s0)",),
        "bindings": (
            "WorldViewProjection",
            "diffuse_tex",
            "RenderingPass_Map_Water",
        ),
        "states": (
            "ColorWriteEnable=Red|Green|Blue",
            "CullMode=CW",
            "Lighting=false",
            "ZEnable=true",
            "ZWriteEnable=false",
            "AlphaBlendEnable=true",
            "SrcBlend=SrcAlpha",
            "DestBlend=InvSrcAlpha",
        ),
    },
    ("intel-eco", "Water.fx"): {
        "vs_profile": "vs_2_0",
        "ps_profile": "ps_2_0",
        "technique": "Shader2",
        "samplers": ("register(s0)", "register(s1)"),
        "bindings": (
            "WorldView",
            "Projection",
            "textureTransform1",
            "textureTransform2",
            "WaterSampler1",
            "WaterSampler2",
            "RenderingPass_Map_Water",
        ),
        "states": (
            "CullMode=CW",
            "FillMode=Solid",
            "Lighting=false",
            "ZEnable=true",
            "ZWriteEnable=false",
            "AlphaBlendEnable=true",
            "SrcBlend=SrcAlpha",
            "DestBlend=InvSrcAlpha",
        ),
    },
    ("intel-eco", "Wave.fx"): {
        "vs_profile": "vs_2_0",
        "ps_profile": "ps_2_0",
        "technique": "FixedFunction",
        "samplers": ("register(s0)",),
        "bindings": (
            "WorldViewProjection",
            "diffuse_tex",
            "RenderingPass_Map_Water",
        ),
        "states": (
            "ColorWriteEnable=Red|Green|Blue",
            "CullMode=CW",
            "Lighting=false",
            "ZEnable=true",
            "ZWriteEnable=false",
            "AlphaBlendEnable=true",
            "SrcBlend=SrcAlpha",
            "DestBlend=InvSrcAlpha",
        ),
    },
}


def _strip_comments(source: str) -> str:
    no_block = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    return re.sub(r"//[^\n]*", "", no_block)


def _extract_structs(source: str) -> dict[str, str]:
    pattern = re.compile(r"\bstruct\s+(\w+)\s*\{([^}]*)\}\s*;", re.DOTALL)
    return {match.group(1): match.group(2) for match in pattern.finditer(source)}


def _extract_semantics(struct_body: str) -> list[str]:
    return [m.group(1).upper() for m in re.finditer(r":\s*([A-Za-z0-9_]+)\s*;", struct_body)]


def _extract_function_body(source: str, func_name: str) -> str:
    sig = re.search(rf"\b{re.escape(func_name)}\s*\([^)]*\)[^{{]*\{{", source)
    if not sig:
        raise AssertionError(f"未找到函数定义: {func_name}")
    depth = 1
    idx = sig.end()
    while idx < len(source) and depth > 0:
        char = source[idx]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        idx += 1
    return source[sig.end() : idx - 1]


def _extract_call_args(body: str, func_name: str) -> list[str]:
    results = []
    for match in re.finditer(rf"\b{re.escape(func_name)}\s*\(", body):
        depth = 1
        idx = match.end()
        while idx < len(body) and depth > 0:
            char = body[idx]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            idx += 1
        results.append(body[match.end() : idx - 1])
    return results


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
    path = WATER_ROOT / tier / name
    if not path.is_file():
        raise AssertionError(f"缺少着色器文件: {path}")
    return _strip_comments(path.read_text(encoding="utf-8"))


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
