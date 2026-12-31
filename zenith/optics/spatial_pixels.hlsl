/* 【模块职责】为实际空间重建着色器提供 HLSL 纹理入口，可与 GLES 对相同信号数值对照。
 * 【上游入口与下游输出】输入场景与张量；输出空间 Lanczos 或精确卷积张量。
 * 【线程模型与不变量】输入纹素全部夹在真实尺寸内，使用视口坐标和声明一致的缩放。
 * 【安全修改指南（供人类与轻量 AI 阅读）】不能以编译成功替代实际完整帧或题目视觉门槛。
 */

#include "optics_math.hlsl"

Texture2D<float4> scene : register(t0);
Texture2D<float4> tensor : register(t1);
cbuffer SpatialGeometry : register(b2) {
    float2 scale;
    float2 sourceSize;
};

int2 safeSourceMax() {
    float sx = isfinite(sourceSize.x) ? max(sourceSize.x, 1.0) : 1.0;
    float sy = isfinite(sourceSize.y) ? max(sourceSize.y, 1.0) : 1.0;
    return max(int2(sx, sy) - int2(1, 1), int2(0, 0));
}

float3 scenePixel(int2 at) {
    if (!all(isfinite(sourceSize)) || sourceSize.x < 1.0 || sourceSize.y < 1.0) {
        return float3(0.0, 0.0, 0.0);
    }
    return scene.Load(int3(clamp(at, int2(0, 0), safeSourceMax()), 0)).xyz;
}

#include "spatial_math.hlsl"

float4 TensorMain(float4 pixel : SV_Position) : SV_Target0 {
    if (!all(isfinite(sourceSize)) || sourceSize.x < 1.0 || sourceSize.y < 1.0) {
        return float4(0.0, 0.0, 0.0, 1.0);
    }
    return float4(gatherTensor(int2(pixel.xy)), 1.0);
}

float4 SpatialMain(float4 pixel : SV_Position) : SV_Target0 {
    if (!all(isfinite(sourceSize)) || sourceSize.x < 1.0 || sourceSize.y < 1.0) {
        return float4(0.0, 0.0, 0.0, 1.0);
    }
    float2 safeScale = all(isfinite(scale)) ? scale : float2(1.0, 1.0);
    float2 coord = pixel.xy * safeScale - 0.5;
    int2 at = clamp(int2(floor(coord + 0.5)), int2(0, 0), safeSourceMax());
    float4 frame = tangentFrame(tensor.Load(int3(at, 0)).xyz);
    return float4(spatialResolve(coord, frame), 1.0);
}
