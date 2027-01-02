/* 【模块职责】同源实现结构张量切向、保色度射线裁剪和可测的接触半影数学。
 * 【上游入口与下游输出】HLSL 与 GLES 分别适配向量和混合函数；共同执行本独立精度路径。
 * 【线程模型与不变量】每像素纯函数，关键分支不会除零，不把逐轴钳位当作中心射线。
 * 【安全修改指南（供人类与轻量 AI 阅读）】保持32位靶图、全像素正负对照和后端实际运行等级。
 */

bool isFiniteScalar(float value) {
#if defined(ZENITH_OPTICS_LEGACY_SM23) || (defined(__SHADER_TARGET_MAJOR) && (__SHADER_TARGET_MAJOR < 4))
    return abs(value) <= 3.4e38;
#else
    return !isnan(value) && !isinf(value);
#endif
}

bool isFinite2(float2 value) {
#if defined(ZENITH_OPTICS_LEGACY_SM23) || (defined(__SHADER_TARGET_MAJOR) && (__SHADER_TARGET_MAJOR < 4))
    return isFiniteScalar(value.x) && isFiniteScalar(value.y);
#else
    return !(any(isnan(value)) || any(isinf(value)));
#endif
}

bool isFinite3(float3 value) {
#if defined(ZENITH_OPTICS_LEGACY_SM23) || (defined(__SHADER_TARGET_MAJOR) && (__SHADER_TARGET_MAJOR < 4))
    return isFiniteScalar(value.x) && isFiniteScalar(value.y) && isFiniteScalar(value.z);
#else
    return !(any(isnan(value)) || any(isinf(value)));
#endif
}

float sanitizeHdrChannel(float value) {
    if (!isFiniteScalar(value)) {
        return 0.0;
    }
    return clamp(value, 0.0, 65504.0);
}

float3 sanitizeHdrColor(float3 value) {
    return float3(
        sanitizeHdrChannel(value.x),
        sanitizeHdrChannel(value.y),
        sanitizeHdrChannel(value.z)
    );
}

float sanitizeExtentChannel(float value) {
    if (!isFiniteScalar(value)) {
        return 0.0;
    }
    return max(value, 0.0);
}

float axisReach(float delta, float extent) {
    if (!isFiniteScalar(delta)) {
        return 0.0;
    }
    float safeExtent = sanitizeExtentChannel(extent);
    float distance = abs(delta);
    if (distance <= safeExtent || distance == 0.0) {
        return 1.0;
    }
    return safeExtent / distance;
}

float4 centerRay(float3 center, float3 history, float3 extent) {
    if (!isFinite3(center)) {
        float3 safeCenter = float3(
            isFiniteScalar(center.x) ? center.x : 0.0,
            isFiniteScalar(center.y) ? center.y : 0.0,
            isFiniteScalar(center.z) ? center.z : 0.0
        );
        return float4(safeCenter, 0.0);
    }
    if (!isFinite3(history)) {
        return float4(center, 0.0);
    }
    float3 safeExtent = float3(
        sanitizeExtentChannel(extent.x),
        sanitizeExtentChannel(extent.y),
        sanitizeExtentChannel(extent.z)
    );
    float3 direction = history - center;
    if (!isFinite3(direction)) {
        return float4(center, 0.0);
    }
    float ray = min(axisReach(direction.x, safeExtent.x), axisReach(direction.y, safeExtent.y));
    ray = min(ray, axisReach(direction.z, safeExtent.z));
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
    if (!isFinite3(j)) {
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
    if (!isFiniteScalar(selLen) || selLen <= 0.00000001) {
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
    if (!isFiniteScalar(position)) {
        return 0.0;
    }
    if (!isFiniteScalar(worldTexel) || worldTexel <= 0.000001) {
        return position;
    }
    return worldTexel * floor(position / worldTexel + 0.5);
}

float pcssPenumbra(float receiver, float meanBlocker, float sourceRadius) {
    if (!isFiniteScalar(receiver) || !isFiniteScalar(meanBlocker)) {
        return 0.0;
    }
    if (!isFiniteScalar(sourceRadius) || sourceRadius <= 0.0) {
        return 0.0;
    }
    if (meanBlocker <= 0.0 || receiver <= meanBlocker) {
        return 0.0;
    }
    float safeBlocker = max(meanBlocker, 0.0001);
    return min(sourceRadius * (receiver - meanBlocker) / safeBlocker, sourceRadius * 1024.0);
}

float opticsSanitizeFinite(float value, float lowerBound, float upperBound) {
#if defined(ZENITH_OPTICS_LEGACY_SM23) || (defined(__SHADER_TARGET_MAJOR) && (__SHADER_TARGET_MAJOR < 4))
    return clamp(value, lowerBound, upperBound);
#else
    if (isnan(value)) {
        return lowerBound;
    }
    if (isinf(value)) {
        return value > 0.0 ? upperBound : lowerBound;
    }
    return clamp(value, lowerBound, upperBound);
#endif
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
