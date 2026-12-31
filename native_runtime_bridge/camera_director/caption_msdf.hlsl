// 【模块职责】将自有数字距离场转为带抗锯齿、渐变和独立边线的透明图元。
// 【上游入口与下游输出】KpuHudSprite 提供 UV、顶底颜色和描边色。调用方使用预乘 Alpha 混合。
// 【线程模型与不变量】RGB8 线性采样，无 sRGB 变换；相邻字格留有间距，距离量纲为源纹理像素。
// 【安全修改指南（供人类与轻量 AI 阅读）】只用于跳字批次，不修改游戏状态；更换字形后对齐距离范围。
Texture2D<float3> Digits : register(t0);
SamplerState LinearClamp : register(s0);
cbuffer CaptionColors : register(b0)
{
    float4 Top;
    float4 Bottom;
    float4 Edge;
};

float4 Caption(float2 uv : TEXCOORD0) : SV_TARGET
{
    float3 distances = Digits.Sample(LinearClamp, uv);
    float middle = max(min(distances.r, distances.g), min(max(distances.r, distances.g), distances.b));
    float signedDistance = (middle - .5) * 8.0;
    float footprint = clamp(fwidth(signedDistance), .001, 2.5);
    float interior = saturate(.5 + signedDistance / footprint);
    float shape = saturate(.5 + (signedDistance + 1.4) / footprint);
    float4 fill = lerp(Top, Bottom, saturate(uv.y));
    float4 foreground = float4(fill.rgb * fill.a, fill.a);
    float4 border = float4(Edge.rgb * Edge.a, Edge.a);
    return foreground * interior + border * (shape - interior);
}
