/* 【模块职责】为积分后的方向能量模型和保色相胶片示例提供真实 HLSL 片段入口。
 * 【上游入口与下游输出】输入预计算 E 和位置固定的有限光线；输出反射及色相诊断。
 * 【线程模型与不变量】不读取任意文件；浮点数据由调用方明确设置，不假造游戏材质。
 * 【安全修改指南（供人类与轻量 AI 阅读）】此处不是 Blender AgX 变换或历史游戏覆盖补丁。
 */

#include "cel_math.hlsl"
#include "cel_brdf.hlsl"

Texture2D<float4> lightingInput : register(t0);
Texture2D<float4> energyInput : register(t1);
Texture2D<float4> exposureInput : register(t2);

float4 CelMain(float4 position : SV_Position) : SV_Target {
    int3 lookup = int3(int2(position.xy), 0);
    float4 rawAngle = lightingInput.Load(lookup);
    float4 rawEnergy = energyInput.Load(lookup);
    float safePhi = (isnan(rawAngle.y) || isinf(rawAngle.y)) ? 0.0 : rawAngle.y;
    float4 angle = float4(
        celSanitizeFinite(rawAngle.x, -1.0, 1.0),
        safePhi,
        celSanitizeFinite(rawAngle.z, -1.0, 1.0),
        celSanitizeFinite(rawAngle.w, 0.02, 1.0)
    );
    float4 energy = float4(
        celSanitizeFinite(rawEnergy.x, 0.0, 1.0),
        celSanitizeFinite(rawEnergy.y, 0.0, 1.0),
        celSanitizeFinite(rawEnergy.z, 0.0, 1.0),
        celSanitizeFinite(rawEnergy.w, 0.0, CEL_FP16_MAX)
    );
    float3 shaded = celSanitizeRgb(reflectiveSample(angle, energy), CEL_FP16_MAX);
    return float4(shaded, 1.0);
}

float4 FilmMain(float4 position : SV_Position) : SV_Target {
    float3 rawRadiance = exposureInput.Load(int3(int2(position.xy), 0)).rgb;
    float3 radiance = celSanitizeRgb(rawRadiance, CEL_FP16_MAX);
    float3 mapped = celSanitizeRgb(cinematicHueFilm(radiance, -8.0, 8.0), CEL_FP16_MAX);
    return float4(mapped, 1.0);
}
