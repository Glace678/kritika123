/* 【模块职责】同源实现结构张量切向、保色度射线裁剪和可测的接触半影数学。
 * 【上游入口与下游输出】HLSL 与 GLES 分别适配向量和混合函数；共同执行本独立精度路径。
 * 【线程模型与不变量】每像素纯函数，关键分支不会除零，不把逐轴钳位当作中心射线。
 * 【安全修改指南（供人类与轻量 AI 阅读）】保持32位靶图、全像素正负对照和后端实际运行等级。
 */

float axisReach(float delta, float extent) {
    float distance = abs(delta);
    if (distance <= extent || distance == 0.0) {
        return 1.0;
    }
    return extent / distance;
}

float4 centerRay(float3 center, float3 history, float3 extent) {
    float3 direction = history - center;
    float ray = min(axisReach(direction.x, extent.x), axisReach(direction.y, extent.y));
    ray = min(ray, axisReach(direction.z, extent.z));
    return float4(center + ray * direction, ray);
}

float3 toYCoCg(float3 rgb) {
    float center = 0.25 * (rgb.r + rgb.b);
    return float3(center + 0.5 * rgb.g, 0.5 * (rgb.r - rgb.b), 0.5 * rgb.g - center);
}

float3 fromYCoCg(float3 value) {
    float offset = value.x - value.z;
    return float3(offset + value.y, value.x + value.z, offset - value.y);
}

float4 tangentFrame(float3 j) {
    float trace = j.x + j.z;
    float orientation = j.x - j.z;
    float spectralGap = sqrt(orientation * orientation + 4.0 * j.y * j.y);
    float largest = 0.5 * (trace + spectralGap);
    if (spectralGap <= 0.00000001 * max(trace, 1.0)) {
        return float4(1.0, 0.0, 0.0, largest);
    }
    float2 candidateX = float2(largest - j.z, j.y);
    float2 candidateY = float2(j.y, largest - j.x);
    float2 selected = dot(candidateX, candidateX) >= dot(candidateY, candidateY) ? candidateX : candidateY;
    float2 normal = normalize(selected);
    float2 tangent = float2(-normal.y, normal.x);
    if (tangent.x < 0.0 || (tangent.x == 0.0 && tangent.y < 0.0)) {
        tangent = -tangent;
    }
    return float4(tangent, spectralGap / (trace + 0.00001), largest);
}

float texelSnap(float position, float worldTexel) {
    return worldTexel * floor(position / worldTexel + 0.5);
}

float pcssPenumbra(float receiver, float meanBlocker, float sourceRadius) {
    if (meanBlocker <= 0.0 || receiver <= meanBlocker) {
        return 0.0;
    }
    return sourceRadius * (receiver - meanBlocker) / meanBlocker;
}

float3 hueShoulder(float3 hdr, float whiteExposure) {
    float peak = max(hdr.r, max(hdr.g, hdr.b));
    if (peak <= 0.0) {
        return float3(0.0, 0.0, 0.0);
    }
    float mapped = peak / (peak + whiteExposure);
    return hdr * (mapped / peak);
}
