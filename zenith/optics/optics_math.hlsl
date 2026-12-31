/* 【模块职责】同源实现结构张量切向、保色度射线裁剪和可测的接触半影数学。
 * 【上游入口与下游输出】HLSL 与 GLES 分别适配向量和混合函数；共同执行本独立精度路径。
 * 【线程模型与不变量】每像素纯函数，关键分支不会除零，不把逐轴钳位当作中心射线。
 * 【安全修改指南（供人类与轻量 AI 阅读）】保持32位靶图、全像素正负对照和后端实际运行等级。
 */

float axisReach(float delta, float extent) {
    float deltaLen = abs(delta);
    if (deltaLen <= extent || deltaLen == 0.0) {
        return 1.0;
    }
    return extent / deltaLen;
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
    if (isnan(j.x) || isinf(j.x) || isnan(j.y) || isinf(j.y) || isnan(j.z) || isinf(j.z)) {
        return float4(1.0, 0.0, 0.0, 0.0);
    }
    float trace = j.x + j.z;
    float orientation = j.x - j.z;
    float spectralGap = sqrt(orientation * orientation + 4.0 * j.y * j.y);
    float largest = 0.5 * (trace + spectralGap);
    if (spectralGap <= 0.00000001 * max(trace, 1.0)) {
        return float4(1.0, 0.0, 0.0, largest);
    }
    // 直接用谱隙与对角差求特征方向，避免近平谱时以两个大数相减。
    float2 selected = float2(2.0 * j.y, spectralGap - orientation);
    if (orientation >= 0.0) {
        selected = float2(spectralGap + orientation, 2.0 * j.y);
    }
    float selLen = length(selected);
    if (isnan(selLen) || isinf(selLen) || selLen <= 0.00000001) {
        return float4(1.0, 0.0, 0.0, largest);
    }
    float2 normal = selected / selLen;
    float2 tangent = float2(-normal.y, normal.x);
    if (tangent.x < 0.0 || (tangent.x == 0.0 && tangent.y < 0.0)) {
        tangent = -tangent;
    }
    return float4(tangent, spectralGap / (trace + 0.00001), largest);
}

float texelSnap(float position, float worldTexel) {
    if (isnan(position) || isinf(position)) {
        return 0.0;
    }
    if (isnan(worldTexel) || isinf(worldTexel) || worldTexel <= 0.000001) {
        return position;
    }
    return worldTexel * floor(position / worldTexel + 0.5);
}

float pcssPenumbra(float receiver, float meanBlocker, float sourceRadius) {
    if (isnan(receiver) || isinf(receiver) || isnan(meanBlocker) || isinf(meanBlocker)) {
        return 0.0;
    }
    if (isnan(sourceRadius) || isinf(sourceRadius) || sourceRadius <= 0.0) {
        return 0.0;
    }
    if (meanBlocker <= 0.0 || receiver <= meanBlocker) {
        return 0.0;
    }
    float safeBlocker = max(meanBlocker, 0.0001);
    return min(sourceRadius * (receiver - meanBlocker) / safeBlocker, sourceRadius * 1024.0);
}

float opticsSanitizeFinite(float value, float lowerBound, float upperBound) {
    if (isnan(value)) {
        return lowerBound;
    }
    if (isinf(value)) {
        return value > 0.0 ? upperBound : lowerBound;
    }
    return clamp(value, lowerBound, upperBound);
}

float3 hueShoulder(float3 hdr, float whiteExposure) {
    float3 safeHdr = float3(
        opticsSanitizeFinite(hdr.r, 0.0, 65504.0),
        opticsSanitizeFinite(hdr.g, 0.0, 65504.0),
        opticsSanitizeFinite(hdr.b, 0.0, 65504.0)
    );
    float peak = max(safeHdr.r, max(safeHdr.g, safeHdr.b));
    if (peak <= 0.0) {
        return float3(0.0, 0.0, 0.0);
    }
    float safeExposure = opticsSanitizeFinite(whiteExposure, 1e-4, 65504.0);
    float mapped = peak / (peak + safeExposure);
    float scale = mapped / peak;
    return float3(
        opticsSanitizeFinite(safeHdr.r * scale, 0.0, 65504.0),
        opticsSanitizeFinite(safeHdr.g * scale, 0.0, 65504.0),
        opticsSanitizeFinite(safeHdr.b * scale, 0.0, 65504.0)
    );
}
