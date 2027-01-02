/* 【模块职责】根据三乘三结构张量，以12个离散输入纹素构建椭圆 Lanczos2，并限制邻域振铃。
 * 【上游入口与下游输出】由后端提供有界 scenePixel；先生成输入分辨率张量，再解析输出像素。
 * 【线程模型与不变量】实采样固定十二个位置，零票权可回退到真实中心纹素，颜色受同一采样邻域限定。
 * 【安全修改指南（供人类与轻量 AI 阅读）】此层是空间重建，不把它称作训练残差或有运动补偿的时域层。
 */

bool isFiniteFloat(float v) {
    return !isnan(v) && !isinf(v);
}

bool isFiniteRgb(float3 rgb) {
    return isFiniteFloat(rgb.x) && isFiniteFloat(rgb.y) && isFiniteFloat(rgb.z);
}

float3 cleanRgb(float3 rgb) {
    float r = isFiniteFloat(rgb.x) ? rgb.x : 0.0;
    float g = isFiniteFloat(rgb.y) ? rgb.y : 0.0;
    float b = isFiniteFloat(rgb.z) ? rgb.z : 0.0;
    return float3(r, g, b);
}

float luma(float3 rgb) {
    return dot(cleanRgb(rgb), float3(0.2126, 0.7152, 0.0722));
}

float2 localGradient(int2 coord) {
    float horizontal = luma(scenePixel(coord + int2(1, 0))) - luma(scenePixel(coord - int2(1, 0)));
    float vertical = luma(scenePixel(coord + int2(0, 1))) - luma(scenePixel(coord - int2(0, 1)));
    return float2(horizontal, vertical) * 0.5;
}

float3 gatherTensor(int2 coord) {
    float3 j = float3(0.0, 0.0, 0.0);
    for (int row = -1; row <= 1; ++row) {
        for (int col = -1; col <= 1; ++col) {
            float2 gradient = localGradient(coord + int2(col, row));
            float mass = float((2 - abs(col)) * (2 - abs(row))) * 0.0625;
            j += mass * float3(gradient.x * gradient.x, gradient.x * gradient.y, gradient.y * gradient.y);
        }
    }
    return j;
}

float lanczos(float distance) {
    if (!isFiniteFloat(distance) || distance >= 2.0) {
        return 0.0;
    }
    if (distance < 0.00001) {
        return 1.0;
    }
    float angle = 3.141592653589793 * distance;
    return sin(angle) * sin(0.5 * angle) / (0.5 * angle * angle);
}

float ellipticWeight(float2 offset, float2 tangent, float coherence) {
    float safeCoherence = isFiniteFloat(coherence) ? clamp(coherence, 0.0, 1.0) : 0.0;
    bool validTangent = isFiniteFloat(tangent.x) && isFiniteFloat(tangent.y);
    float2 safeTangent = validTangent ? tangent : float2(1.0, 0.0);
    float2 normal = float2(-safeTangent.y, safeTangent.x);
    float stretch = 1.0 + 1.8 * safeCoherence;
    float shrink = 1.0 - 0.35 * safeCoherence;
    float2 ellipse = float2(dot(offset, safeTangent) / stretch, dot(offset, normal) / shrink);
    float dist = length(ellipse);
    if (!isFiniteFloat(dist)) {
        return 0.0;
    }
    return lanczos(dist);
}

float3 spatialResolve(float2 coordinate, float4 frame) {
    int2 anchor = int2(floor(coordinate));
    float2 subpixel = coordinate - float2(anchor);
    float3 center = scenePixel(anchor);
    float3 anchorSample = cleanRgb(center);
    float3 most = anchorSample;
    float3 least = anchorSample;
    float3 color = float3(0.0, 0.0, 0.0);
    float mass = 0.0;
    for (int row = -1; row <= 2; ++row) {
        for (int col = -1; col <= 2; ++col) {
            bool horizontalEnd = col == -1 || col == 2;
            bool verticalEnd = row == -1 || row == 2;
            if (horizontalEnd && verticalEnd) {
                continue;
            }
            int2 offset = int2(col, row);
            float weight = ellipticWeight(float2(offset) - subpixel, frame.xy, frame.z);
            float3 sampleValue = center;
            if (col != 0 || row != 0) {
                sampleValue = scenePixel(anchor + offset);
            }
            if (!isFiniteRgb(sampleValue)) {
                continue;
            }
            most = max(most, sampleValue);
            least = min(least, sampleValue);
            if (weight > 0.0 && isFiniteFloat(weight)) {
                color += weight * sampleValue;
                mass += weight;
            }
        }
    }
    if (!isFiniteFloat(mass) || mass < 0.00001) {
        return anchorSample;
    }
    float3 resolved = color / mass;
    if (!isFiniteRgb(resolved)) {
        return anchorSample;
    }
    return clamp(resolved, least, most);
}
