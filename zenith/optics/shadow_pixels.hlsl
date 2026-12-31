/* 【模块职责】让 PCSS 核心以真实 HLSL 光空间深度贴图为输入，分离直接证据和游戏集成状态。
 * 【上游入口与下游输出】实际存放的设置/深度缓冲；输出可见度、半影长度、遮挡深度及样本数。
 * 【线程模型与不变量】不硬猜原游戏配置；变换、半径与单位均从调试着色器参数传入。
 * 【安全修改指南（供人类与轻量 AI 阅读）】编译不等价于真实游戏三联阴影完成。
 */

#include "optics_math.hlsl"

Texture2D<float4> rawDepth : register(t0);
Texture2D<float4> receivers : register(t1);
cbuffer ShadowInfo : register(b2) {
    float2 dimensions;
    float cascadeRadius;
    float sourceRadius;
    float worldTexel;
    float bias;
    float searchTexels;
    float jitter;
};

float sampleLightDepth(float2 coordinate) {
    if (!all(isfinite(dimensions)) || dimensions.x < 1.0 || dimensions.y < 1.0) {
        return 0.0;
    }
    if (!all(isfinite(coordinate))) {
        return 0.0;
    }
    int2 pixel = int2(floor(coordinate));
    int2 size = int2(dimensions);
    if (pixel.x < 0 || pixel.y < 0 || pixel.x >= size.x || pixel.y >= size.y) {
        return 0.0;
    }
    float depth = rawDepth.Load(int3(pixel, 0)).x;
    return isfinite(depth) ? depth : 0.0;
}

#include "shadow_math.hlsl"

float4 ShadowMain(float4 at : SV_Position) : SV_Target0 {
    uint recvW = 0u;
    uint recvH = 0u;
    receivers.GetDimensions(recvW, recvH);
    int2 pos = int2(at.xy);
    if (recvW == 0u || recvH == 0u || pos.x < 0 || pos.y < 0 || pos.x >= int(recvW) || pos.y >= int(recvH)) {
        return float4(1.0, 0.0, 0.0, 0.0);
    }
    float4 cursor = receivers.Load(int3(pos, 0));
    return contactShadow(cursor.xy, cursor.z, sourceRadius, worldTexel, bias, searchTexels, jitter);
}
