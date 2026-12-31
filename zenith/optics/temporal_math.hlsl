/* 【模块职责】实现有真实运动和深度输入的时域历史拒绝、方差箱射线及低差异抖动辅助数学。
 * 【上游入口与下游输出】输入当前像素、重投影历史、局部矩及尺寸；输出线性颜色和实际历史权重。
 * 【线程模型与不变量】越界、新遮挡、裁剪和相机切换都不接受旧帧；拒绝不被伪装为高权重收敛。
 * 【安全修改指南（供人类与轻量 AI 阅读）】不能用逐轴 clamp 或空运动向量代替真实重投影闭环。
 */

float fastFraction(float2 motionPixels, float fastAt) {
    if (!isFinite2(motionPixels)) {
        return 1.0;
    }
    float safeFastAt = isFiniteScalar(fastAt) ? max(fastAt, 1e-5) : 1e-5;
    float speed = length(motionPixels) / safeFastAt;
    if (!isFiniteScalar(speed)) {
        return 1.0;
    }
    return clamp(speed, 0.0, 1.0);
}

float2 reproject(float2 current, float2 motionPixels) {
    return current - motionPixels;
}

bool historicalAllowed(float2 previous, float2 size, float depth, float priorDepth, float depthLimit, bool cut) {
    bool x = previous.x >= 0.5 && previous.x <= size.x - 0.5;
    bool y = previous.y >= 0.5 && previous.y <= size.y - 0.5;
    bool surfaces = depth >= 0.0 && depth < 1.0 && priorDepth >= 0.0 && priorDepth < 1.0;
    return !cut && x && y && surfaces && abs(depth - priorDepth) <= depthLimit;
}

float4 resolveTemporal(float3 current, float3 prior, float3 average, float3 deviation,
                       float2 motion, float fastAt, float stableAlpha, bool allowed) {
    current = sanitizeHdrColor(current);
    if (!allowed || !isFinite3(prior) || !isFinite3(average) || !isFinite3(deviation)) {
        return float4(current, 0.0);
    }
    prior = sanitizeHdrColor(prior);
    deviation = max(deviation, float3(0.0, 0.0, 0.0));
    float safeAlpha = isFiniteScalar(stableAlpha) ? clamp(stableAlpha, 0.0, 1.0) : 0.0;
    float speed = fastFraction(motion, fastAt);
    float gamma = 1.25 - 0.5 * speed;
    float historyWeight = clamp(safeAlpha + (0.15 - safeAlpha) * speed, 0.0, 1.0);
    float4 box = centerRay(average, toYCoCg(prior), deviation * gamma);
    float3 clippedPrior = sanitizeHdrColor(fromYCoCg(box.xyz));
    float3 color = sanitizeHdrColor(current + historyWeight * (clippedPrior - current));
    return float4(color, historyWeight);
}
