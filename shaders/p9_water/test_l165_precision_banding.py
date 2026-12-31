"""职责：验证 P9 水面着色器的 24 小时 float32 相位精度、远景法线衰减与浅水抗条带契约。
上下游：直接读取 shaders/p9_water/{gpu-max,intel-eco}/Water.fx，供本地 pytest 与 CI 门禁守卫。
线程不变量：纯只读静态契约检查与无状态浮点仿真，无共享可变状态、无磁盘写入。
验证方法：在仓库根目录运行 pytest shaders/p9_water/test_l165_precision_banding.py。
"""

from __future__ import annotations

import math
import re
import struct
from pathlib import Path

import pytest

WATER_DIR = Path(__file__).resolve().parent
GPU_MAX_FX = WATER_DIR / "gpu-max" / "Water.fx"
INTEL_ECO_FX = WATER_DIR / "intel-eco" / "Water.fx"

TWO_PI_F32 = struct.unpack("f", struct.pack("f", 6.2831853))[0]
INV_TWO_PI_F32 = struct.unpack("f", struct.pack("f", 0.15915494))[0]


def f32(value: float) -> float:
    """将 Python float 舍入为 IEEE-754 float32。"""
    return struct.unpack("f", struct.pack("f", float(value)))[0]


def ulp_f32(value: float) -> float:
    """返回 IEEE-754 float32 在给定值处的最小精度单位（ULP）。"""
    xf = f32(abs(value))
    bits = struct.unpack("I", struct.pack("f", xf))[0]
    nxt = struct.unpack("f", struct.pack("I", bits + 1))[0]
    return abs(nxt - xf)


def hlsl_frac_f32(value: float) -> float:
    """模拟 HLSL frac(x) = x - floor(x) 在 float32 下的行为。"""
    xf = f32(value)
    return f32(xf - f32(math.floor(xf)))


def wrap_rad_f32(rad: float) -> float:
    """模拟 gpu-max/Water.fx 中 wrapRad(rad) 的 float32 归约。"""
    return f32(hlsl_frac_f32(f32(f32(rad) * INV_TWO_PI_F32)) * TWO_PI_F32)


def saturate(value: float) -> float:
    """模拟 HLSL saturate(x)。"""
    return max(0.0, min(1.0, value))


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    """模拟 HLSL smoothstep(edge0, edge1, x)。"""
    t = saturate((x - edge0) / (edge1 - edge0))
    return t * t * (3.0 - 2.0 * t)


def shallow_alpha(depth: float) -> float:
    """模拟修复后的浅水抗条带 Alpha 映射曲线。"""
    return smoothstep(0.0, 0.04, depth) * math.sqrt(max(depth, 1e-6))


def dist_fade(view_depth_w: float) -> float:
    """模拟 gpu-max/Water.fx 中基于 i.viewDepth.w 的远景衰减因子。"""
    return saturate(1.0 - view_depth_w * 0.006)


def test_baseline_vs_frac_phase_precision_24h() -> None:
    """24 小时运行（t=86400s）下，frac 归约将 3*phase ULP 从 0.50 rad 压低至 <= 0.001 rad。"""
    t_base = 86400.0
    tx_base = f32(0.5 * t_base)
    ty_base = f32(0.3 * t_base)
    baseline_phase = f32(TWO_PI_F32 * f32(f32(tx_base * f32(5.0)) + f32(ty_base * f32(3.0))))
    baseline_3phase = f32(f32(3.0) * baseline_phase)
    assert ulp_f32(baseline_3phase) >= 0.5

    for t in (86400.0, 86400.13, 86400.37, 86400.73, 86400.91):
        tx = f32(0.5 * t)
        ty = f32(0.3 * t)
        turn = hlsl_frac_f32(
            f32(
                hlsl_frac_f32(f32(hlsl_frac_f32(tx) * f32(5.0)))
                + hlsl_frac_f32(f32(hlsl_frac_f32(ty) * f32(3.0)))
            )
        )
        phase = f32(TWO_PI_F32 * turn)
        ring_phase = wrap_rad_f32(f32(f32(3.0) * phase))
        assert 0.0 <= phase < float(TWO_PI_F32) + 1e-6
        assert ulp_f32(ring_phase) <= 1e-3
        assert ulp_f32(ring_phase) <= 5.0e-7

        ref_sin = math.sin(3.0 * float(phase))
        actual_sin = math.sin(float(ring_phase))
        assert abs(actual_sin - ref_sin) <= 1e-4


def test_shallow_water_alpha_anti_banding_and_fidelity() -> None:
    """浅水 0/255 -> 1/255 跃变 <= 4/255，且 depth >= 0.25 与原版 sqrt(depth) 视觉一致。"""
    alpha_0 = shallow_alpha(0.0)
    alpha_1 = shallow_alpha(1.0 / 255.0)
    assert alpha_0 == 0.0
    assert (alpha_1 - alpha_0) <= (4.0 / 255.0)
    assert (alpha_1 - alpha_0) < (1.0 / 255.0)

    prev = alpha_0
    for step in range(1, 256):
        d = step / 255.0
        cur = shallow_alpha(d)
        assert cur >= prev
        prev = cur

    for d in (0.25, 0.4, 0.5, 0.75, 1.0):
        assert abs(shallow_alpha(d) - math.sqrt(d)) <= 1e-6


def test_far_field_distance_attenuation() -> None:
    """近景保持原版细节，viewDepth.w >= 170 处高频 ring/slope/glint 衰减至 0。"""
    assert dist_fade(0.0) == pytest.approx(1.0)
    assert dist_fade(40.0) >= 0.75
    assert dist_fade(100.0) < dist_fade(40.0)

    for depth_w in (170.0, 200.0, 320.0, 1000.0):
        fade = dist_fade(depth_w)
        assert fade == 0.0
        ring = math.sin(wrap_rad_f32(72.0 * 0.25 - 1.2)) * saturate(1.0 - 2.0 * 0.25) * fade
        assert ring == 0.0


def test_gpu_max_shader_contracts_and_palette() -> None:
    """验证 gpu-max/Water.fx 静态契约、原版水色红线与零新增 tex2D。"""
    src = GPU_MAX_FX.read_text(encoding="utf-8")

    assert len(re.findall(r"\btex2D\s*\(", src)) == 3
    assert "frac(frac(textureTransform1[2].x)*5.0)" in src
    assert "frac(frac(textureTransform2[2].y)*3.0)" in src
    assert "wrapRad(" in src
    assert "distFade=saturate(1.0-i.viewDepth.w*0.006)" in src
    assert "smoothstep(0.0,0.04,depth)*sqrt(max(depth,1e-6))" in src

    # 原版水色红线不得修改
    assert "float3(.051,.137,.16)" in src
    assert "float3(.23,.55,.71)" in src
    assert "float3 base=a.rgb*b.rgb*i.tint.rgb;" in src

    for binding in (
        "WorldView",
        "Projection",
        "textureTransform1",
        "textureTransform2",
        "WaterSampler1",
        "WaterSampler2",
        "RenderingPass_Map_Water",
    ):
        assert binding in src


def test_intel_eco_shader_contracts_and_ps20_budget() -> None:
    """验证 intel-eco/Water.fx 维持 ps_2_0 极简预算、零新增 tex2D 且无三角函数。"""
    src = INTEL_ECO_FX.read_text(encoding="utf-8")

    assert len(re.findall(r"\btex2D\s*\(", src)) == 2
    assert "smoothstep(0.0,0.04,depth)*sqrt(max(depth,1e-6))" in src
    assert "compile vs_2_0 VertexNormal()" in src
    assert "compile ps_2_0 PixelNormal()" in src
    assert "frac(m[2].xy)" in src

    pixel_block = src.split("PixelNormal", 1)[1].split("technique", 1)[0]
    assert not re.search(r"\b(sin|cos|tan|atan|pow)\s*\(", pixel_block)
