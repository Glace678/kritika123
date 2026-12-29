"""【模块职责】生成自有两档轮廓、边缘光和后处理差异，不修改原着色器。
【上下游】普通 loose shader 路径和预设层级；返回原/新字节给既有打包入口。
【不变量】原片段必须恰好出现一次，保持旧编码、公式、各档配置和生成顺序。
【复核】对照完整真实自有派生 shader 包；软件环境不等同于独显实际画质。"""

from pathlib import Path

ACES = """float3 positive=max(0.0, ret.rgb);
    float3 x=positive*positive/(positive+0.09);
    float3 mapped=saturate(x*(2.51*x+0.03)/(x*(2.43*x+0.59)+0.14));
    return half4(mapped,1.0);"""


def edit_shader(root, name, pairs):
    raw = (Path(root) / name).read_bytes()
    text = raw.decode("latin1")
    for before, after in pairs:
        if text.count(before) != 1:
            raise ValueError("source contract drift: " + name + " " + before)
        text = text.replace(before, after)
    return raw, text.encode("latin1")


def mesh_sources(root, high):
    changes = {}
    # Use the already-bound projection scaling; do not assume a new resolution uniform exists.
    scale = ".91" if high else ".65"
    outline = """float3 viewP = mul(float4(pos,1), Matrices[0]).xyz;
    float3 shell = GetOutlinePos(viewP,n);
    float edgeGain = saturate(abs(Matrices[2][1][1])*.57);
    float3 p = lerp(viewP,shell,(0.4+0.6*edgeGain)*GAIN*(1-.41*smoothstep(30,110,abs(viewP.z))));"""
    name = "Mesh/Code/AnimationMeshVertexOutline.ascp"
    changes[name] = edit_shader(
        root, name,
        [
            (
                "float3 p = GetOutlinePos( mul( float4( pos, 1 ), Matrices[0] ).xyz, n );",
                outline.replace("GAIN", scale),
            )
        ],
    )
    # A compile-time light vector is the fallback for snippets without the parent material's uniform.
    rim = """#ifndef P9_VIEW_LIGHT
    #define P9_VIEW_LIGHT float3(.41,.82,-.39)
    #endif
    float key = .57 + .43*saturate(dot(normalize(normal),P9_VIEW_LIGHT));
    factor = smoothstep(saturate(1-rimLightColor.a-.08),1.,factor)*key;"""
    name = "Mesh/Code/CommonRimLight.ascp"
    changes[name] = edit_shader(
        root, name,
        [
            (
                "factor = smoothstep( 1.0 - rimLightColor.a, 1.0, factor );",
                rim if high else "factor=smoothstep(0.65,1.0,factor)*.52;",
            )
        ],
    )
    if high:
        key = "Mesh/Code/CommonRimLight.ascp"
        old, source = changes[key]
        start = b"return half4( rimLightColor.rgb, factor );"
        if source.count(start) != 1:
            raise ValueError("rim pass drift")
        bands = b"""float nl=dot(normalize(normal),P9_VIEW_LIGHT);
    float3 cool=float3(.76,.84,1.04), warm=float3(1.08,.985,.83);
    float3 tint=lerp(cool,float3(1,1,1),smoothstep(-.16,-.11,nl));
    tint=lerp(tint,warm,smoothstep(.46,.52,nl));
    return half4(rimLightColor.rgb*tint,factor);"""
        changes[key] = (old, source.replace(start, bands))
    return changes


def post_sources(root, high):
    changes = {}
    copy = [("return half4( ret.rgb, 1.0f );", ACES if high else "return half4(0,0,0,1);")]
    if high:
        copy.append(("compile ps_2_0", "compile ps_3_0"))
    name = "HDR/BloomCopy.fx"
    changes[name] = edit_shader(root, name, copy)
    name = "HDR/BloomBlend.fx"
    changes[name] = edit_shader(
        root, name,
        [("color.rgb *= power;", "color.rgb*=min(1.2,power)*.72;" if high else "color.rgb=0;")],
    )
    name = "Glow/BackGlowRender.fx"
    changes[name] = edit_shader(
        root, name,
        [("return ret * color;", "return ret * color * .78;" if high else "return ret * color * .24;")],
    )
    name = "Include/Fxaa3_11.fx"
    changes[name] = edit_shader(
        root, name,
        [
            (
                "rangeMax * fxaaQualityEdgeThreshold;",
                "rangeMax * max(fxaaQualityEdgeThreshold, " + ("0.135" if high else "0.185") + ");",
            ),
            (
                "max(fxaaQualityEdgeThresholdMin, rangeMaxScaled);",
                "max(max(fxaaQualityEdgeThresholdMin,0.042), rangeMaxScaled);",
            ),
        ],
    )
    name = "Include/Fog.fx"
    changes[name] = edit_shader(
        root, name,
        [
            (
                "pow( FogParam[0].rgb, 2.2 )",
                "pow( saturate(FogParam[0].rgb), 2.05 )"
                if high
                else "saturate(FogParam[0].rgb)*saturate(FogParam[0].rgb)",
            )
        ],
    )
    return changes


def compile_toon(root, tier):
    if tier not in ("gpu-max", "intel-eco"):
        raise ValueError("unknown tier")
    high = tier == "gpu-max"
    changes = mesh_sources(root, high)
    changes.update(post_sources(root, high))
    return changes
