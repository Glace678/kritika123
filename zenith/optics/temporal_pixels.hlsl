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
    int2 upper = max(int2(dimensions) - int2(1, 1), int2(0, 0));
    return clamp(pixel, int2(0, 0), upper);
}

bool tryFrameColor(int2 pixel, out float3 color) {
    float3 raw = currentColor.Load(int3(keepInFrame(pixel), 0)).rgb;
    if (!isFinite3(raw)) {
        color = float3(0.0, 0.0, 0.0);
        return false;
    }
    color = clamp(raw, float3(0.0, 0.0, 0.0), float3(65504.0, 65504.0, 65504.0));
    return true;
}

float3 frameColor(int2 pixel) {
    return sanitizeHdrColor(currentColor.Load(int3(keepInFrame(pixel), 0)).rgb);
}

float3 compressYCoCg(float3 ycocg) {
    float luma = max(ycocg.x, 0.0);
    return ycocg / (1.0 + luma);
}

void neighborhood(int2 pixel, out float3 average, out float3 deviation) {
    // 在 Karis/Reinhard 压缩 YCoCg 域围绕中心归一差量，防止 Firefly 撑爆方差箱与平方溢出。
    float3 centerColor;
    float3 origin = float3(0.0, 0.0, 0.0);
    if (tryFrameColor(pixel, centerColor)) {
        origin = compressYCoCg(toYCoCg(centerColor));
    }
    float3 meanOffset = float3(0.0, 0.0, 0.0);
    float3 squared = float3(0.0, 0.0, 0.0);
    float validCount = 0.0;
    for (int row = -1; row <= 1; ++row) {
        for (int col = -1; col <= 1; ++col) {
            float3 sampleColor;
            if (tryFrameColor(pixel + int2(col, row), sampleColor)) {
                float3 compressed = compressYCoCg(toYCoCg(sampleColor)) - origin;
                meanOffset += compressed;
                squared += compressed * compressed;
                validCount += 1.0;
            }
        }
    }
    if (validCount <= 0.0) {
        average = float3(0.0, 0.0, 0.0);
        deviation = float3(0.0, 0.0, 0.0);
        return;
    }
    meanOffset /= validCount;
    float3 compressedStd = sqrt(max(float3(0.0, 0.0, 0.0), squared / validCount - meanOffset * meanOffset));
    float3 compressedMean = meanOffset + origin;
    float invScale = 1.0 / max(1.0 - compressedMean.x, 1.0 / (1.0 + 65504.0));
    average = clamp(compressedMean * invScale,
        float3(0.0, -65504.0, -65504.0), float3(65504.0, 65504.0, 65504.0));
    float3 rawDeviation = float3(
        compressedStd.x * invScale * invScale,
        compressedStd.y * invScale,
        compressedStd.z * invScale
    );
    deviation = clamp(rawDeviation, float3(0.0, 0.0, 0.0), float3(65504.0, 65504.0, 65504.0));
}

bool tryHistoryAt(int2 pixel, out float3 color) {
    float3 raw = historyColor.Load(int3(keepInFrame(pixel), 0)).rgb;
    if (!isFinite3(raw)) {
        color = float3(0.0, 0.0, 0.0);
        return false;
    }
    color = clamp(raw, float3(0.0, 0.0, 0.0), float3(65504.0, 65504.0, 65504.0));
    return true;
}

float3 historyAt(int2 pixel) {
    return sanitizeHdrColor(historyColor.Load(int3(keepInFrame(pixel), 0)).rgb);
}

void accumulateCorner(int2 corner, float weight, inout float3 accum, inout float weightSum) {
    if (weight <= 0.0) {
        return;
    }
    float3 sampleColor;
    if (tryHistoryAt(corner, sampleColor)) {
        accum += weight * sampleColor;
        weightSum += weight;
    }
}

bool tryReprojectLinear(float2 coord, out float3 color) {
    if (!isFinite2(coord)) {
        color = float3(0.0, 0.0, 0.0);
        return false;
    }
    float2 base = coord - 0.5;
    int2 anchor = int2(floor(base));
    float2 phase = clamp(base - float2(anchor), float2(0.0, 0.0), float2(1.0, 1.0));
    float3 accum = float3(0.0, 0.0, 0.0);
    float weightSum = 0.0;
    accumulateCorner(anchor, (1.0 - phase.x) * (1.0 - phase.y), accum, weightSum);
    accumulateCorner(anchor + int2(1, 0), phase.x * (1.0 - phase.y), accum, weightSum);
    accumulateCorner(anchor + int2(0, 1), (1.0 - phase.x) * phase.y, accum, weightSum);
    accumulateCorner(anchor + int2(1, 1), phase.x * phase.y, accum, weightSum);
    if (weightSum <= 0.0) {
        color = float3(0.0, 0.0, 0.0);
        return false;
    }
    float3 resolved = accum / weightSum;
    if (!isFinite3(resolved)) {
        color = float3(0.0, 0.0, 0.0);
        return false;
    }
    color = sanitizeHdrColor(resolved);
    return true;
}

float4 TemporalMain(float4 fragment : SV_Position) : SV_Target0 {
    int2 pixel = int2(fragment.xy);
    float4 motionAndValid = velocity.Load(int3(pixel, 0));
    float2 previous = reproject(fragment.xy, motionAndValid.xy);
    float depth = currentZ.Load(int3(pixel, 0)).r;
    int2 priorDepthPixel = isFinite2(previous) ? keepInFrame(int2(floor(previous))) : int2(0, 0);
    float lastDepth = historyZ.Load(int3(priorDepthPixel, 0)).r;
    bool allowed = historicalAllowed(previous, dimensions, depth, lastDepth, depthLimit, cameraCut != 0);
    allowed = allowed && motionAndValid.w > 0.0;
    float3 current = frameColor(pixel);
    if (!allowed) {
        return float4(current, 0.0);
    }
    float3 prior = float3(0.0, 0.0, 0.0);
    bool historyValid = tryReprojectLinear(previous, prior);
    if (!historyValid) {
        return float4(current, 0.0);
    }
    float3 average;
    float3 deviation;
    neighborhood(pixel, average, deviation);
    return resolveTemporal(current, prior, average, deviation,
        motionAndValid.xy, fastAt, stableAlpha, true);
}
