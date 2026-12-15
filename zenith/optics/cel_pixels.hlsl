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
    int3 lookup = int3(int2(position.xy),0);
    float4 angle = lightingInput.Load(lookup);
    float4 energy = energyInput.Load(lookup);
    return float4(reflectiveSample(angle,energy),1.0);
}

float4 FilmMain(float4 position : SV_Position) : SV_Target {
    float3 radiance = exposureInput.Load(int3(int2(position.xy),0)).rgb;
    return float4(cinematicHueFilm(radiance,-8.0,8.0),1.0);
}
