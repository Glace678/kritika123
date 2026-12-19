/* 【模块职责】在 HLSL 真纹理输入上执行 KTSSR 历史深度拒绝与 YCoCg 中心射线裁剪。
 * 【上游入口与下游输出】当前/上一帧颜色、运动和深度缓冲；输出当前颜色与实际历史权重。
 * 【线程模型与不变量】只在通过裁剪和视口检查后接受历史，不对未提供的帧补颜色或深度。
 * 【安全修改指南（供人类与轻量 AI 阅读）】历史捕获、相机抖动和训练特征需另验；不作无条件全通。
 */

#include "optics_math.hlsl"
#include "temporal_math.hlsl"

Texture2D<float4> currentColor : register(t0);
Texture2D<float4> historyColor : register(t1);
Texture2D<float4> velocity : register(t2);
Texture2D<float4> currentZ : register(t3);
Texture2D<float4> historyZ : register(t4);
cbuffer HistoryFrame : register(b5) {
    float2 dimensions;
    float fastAt;
    float depthLimit;
    float stableAlpha;
    uint cameraCut;
};

int2 keepInFrame(int2 pixel) {
    return clamp(pixel, int2(0, 0), int2(dimensions) - 1);
}

float3 frameColor(int2 pixel) {
    return currentColor.Load(int3(keepInFrame(pixel), 0)).rgb;
}

void neighborhood(int2 pixel, out float3 average, out float3 deviation) {
    // 先围绕中心像素归一差量，避免亮部微纹理的方差被消减。
    float3 origin = toYCoCg(frameColor(pixel));
    average = float3(0.0, 0.0, 0.0);
    float3 squared = average;
    for (int row = -1; row <= 1; ++row) {
        for (int col = -1; col <= 1; ++col) {
            float3 color = toYCoCg(frameColor(pixel + int2(col, row))) - origin;
            average += color;
            squared += color * color;
        }
    }
    average /= 9.0;
    deviation = sqrt(max(float3(0.0, 0.0, 0.0), squared / 9.0 - average * average));
    average += origin;
}

float3 historyAt(int2 pixel) {
    return historyColor.Load(int3(keepInFrame(pixel), 0)).rgb;
}

float3 reprojectLinear(float2 coord) {
    float2 base = coord - 0.5;
    int2 anchor = int2(floor(base));
    float2 phase = base - float2(anchor);
    float3 topLeft = historyAt(anchor);
    float3 topRight = historyAt(anchor + int2(1, 0));
    float3 bottomLeft = historyAt(anchor + int2(0, 1));
    float3 bottomRight = historyAt(anchor + int2(1, 1));
    float3 top = topLeft + phase.x * (topRight - topLeft);
    float3 bottom = bottomLeft + phase.x * (bottomRight - bottomLeft);
    return top + phase.y * (bottom - top);
}

float4 TemporalMain(float4 fragment : SV_Position) : SV_Target0 {
    int2 pixel = int2(fragment.xy);
    float4 motionAndValid = velocity.Load(int3(pixel, 0));
    float2 previous = reproject(fragment.xy, motionAndValid.xy);
    float depth = currentZ.Load(int3(pixel, 0)).r;
    float lastDepth = historyZ.Load(int3(keepInFrame(int2(previous)), 0)).r;
    bool allowed = historicalAllowed(previous, dimensions, depth, lastDepth, depthLimit, cameraCut != 0);
    allowed = allowed && motionAndValid.w > 0.0;
    float3 current = frameColor(pixel);
    if (!allowed) {
        return float4(current, 0.0);
    }
    float3 average;
    float3 deviation;
    neighborhood(pixel, average, deviation);
    return resolveTemporal(current, reprojectLinear(previous), average, deviation,
        motionAndValid.xy, fastAt, stableAlpha, true);
}
