/* 【模块职责】为 EO-08 的逐像素算子提供正式 DXIL 与 SPIR-V 计算入口。
 * 【上游入口与下游输出】显式四个 float4 输入和两个 float4 输出；与 GLES 像素阵列逐点对照。
 * 【线程模型与不变量】线程号必须在源数组范围内；类型保持32位，不在缓冲区外读写。
 * 【安全修改指南（供人类与轻量 AI 阅读）】修改布局先同步输入输出解码和真实驱动测试。
 */

#include "optics_math.hlsl"

struct OpticCase {
    float4 center;
    float4 history;
    float4 extent;
    float4 tensor;
};

StructuredBuffer<OpticCase> samples : register(t0);
RWStructuredBuffer<float4> answers : register(u1);

[numthreads(64, 1, 1)]
void OpticsMain(uint3 index : SV_DispatchThreadID) {
    uint count = 0u;
    uint stride = 0u;
    samples.GetDimensions(count, stride);
    uint answerCount = 0u;
    uint answerStride = 0u;
    answers.GetDimensions(answerCount, answerStride);
    if (index.x >= count || answerCount < 2u || index.x >= (answerCount / 2u)) {
        return;
    }
    uint first = index.x * 2u;
    OpticCase input = samples[index.x];
    answers[first] = centerRay(input.center.xyz, input.history.xyz, input.extent.xyz);
    answers[first + 1u] = tangentFrame(input.tensor.xyz);
}
