/* 【模块职责】根据三乘三结构张量，以12个离散输入纹素构建椭圆 Lanczos2，并限制邻域振铃。
 * 【上游入口与下游输出】由后端提供有界 scenePixel；先生成输入分辨率张量，再解析输出像素。
 * 【线程模型与不变量】实采样固定十二个位置，零票权可回退到真实中心纹素，颜色受同一采样邻域限定。
 * 【安全修改指南（供人类与轻量 AI 阅读）】此层是空间重建，不把它称作训练残差或有运动补偿的时域层。
 */

float luma(float3 rgb) {
    return dot(rgb, float3(0.2126, 0.7152, 0.0722));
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
    if (distance >= 2.0) {
        return 0.0;
    }
    if (distance < 0.00001) {
        return 1.0;
    }
    float angle = 3.141592653589793 * distance;
    return sin(angle) * sin(0.5 * angle) / (0.5 * angle * angle);
}

float ellipticWeight(float2 offset, float2 tangent, float coherence) {
    float2 normal = float2(-tangent.y, tangent.x);
    float stretch = 1.0 + 1.8 * coherence;
    float shrink = 1.0 - 0.35 * coherence;
    float2 ellipse = float2(dot(offset, tangent) / stretch, dot(offset, normal) / shrink);
    return lanczos(length(ellipse));
}

float3 spatialResolve(float2 coordinate, float4 frame) {
    int2 anchor = int2(floor(coordinate));
    float2 subpixel = coordinate - float2(anchor);
    float3 most = scenePixel(anchor);
    float3 least = most;
    float3 color = float3(0.0, 0.0, 0.0);
    float mass = 0.0;
    for (int row = -1; row <= 2; ++row) {
        for (int col = -1; col <= 2; ++col) {
            bool horizontalEnd = col == -1 || col == 2;
            bool verticalEnd = row == -1 || row == 2;
            if (!(horizontalEnd && verticalEnd)) {
                int2 offset = int2(col, row);
                float weight = ellipticWeight(float2(offset) - subpixel, frame.xy, frame.z);
                float3 sampleValue = scenePixel(anchor + offset);
                color += weight * sampleValue;
                mass += weight;
                most = max(most, sampleValue);
                least = min(least, sampleValue);
            }
        }
    }
    if (abs(mass) < 0.00001) {
        return scenePixel(anchor);
    }
    return clamp(color / mass, least, most);
}
