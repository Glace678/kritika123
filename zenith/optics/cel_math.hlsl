/* 【模块职责】实现可独立对账的软阈值赛璐璐、双色发丝角度响应和 GGX 配光。
 * 【上游入口与下游输出】输入已归一化的局部光照方向、粗糙度和预览材质；输出全精度线性 RGB。
 * 【线程模型与不变量】零半程向量和相反光线有显式处理；仅提供预览材质，不声称原作 ILM。
 * 【安全修改指南（供人类与轻量 AI 阅读）】演示配色不得标为原作；补偿 LUT、SSS 深度、实际灯光需另验。
 */

#ifndef CEL_GGX_PEAK_LIMIT
#define CEL_GGX_PEAK_LIMIT 1024.0
#endif

float hermiteEdge(float light, float center, float width) {
    float safeWidth = max(width, 1e-5);
    return smoothstep(center - safeWidth, center + safeWidth, light);
}

float3 celRamp(float light, float3 shadow, float3 transit, float3 clearColor, float2 edges, float feather) {
    float keepShadow = hermiteEdge(light, edges.x, feather);
    float keepLight = hermiteEdge(light, edges.y, feather);
    float3 middle = shadow + (transit - shadow) * keepShadow;
    return middle + (clearColor - middle) * keepLight;
}

float hairLobe(float3 tangent, float3 normal, float3 halfVector, float offset, float exponent) {
    float3 shifted = tangent + offset * normal;
    float shiftedEnergy = dot(shifted, shifted);
    float3 strand = float3(1.0, 0.0, 0.0);
    if (shiftedEnergy > 1e-12) {
        strand = shifted * (1.0 / sqrt(shiftedEnergy));
    }
    float direction = clamp(dot(strand, halfVector), -1.0, 1.0);
    float profile = sqrt(max(0.0, 1.0 - direction * direction));
    float lobe = profile > 1e-6 ? pow(profile, max(exponent, 1e-4)) : 0.0;
    return smoothstep(-1.0, 0.0, direction) * lobe;
}

float gGXNormal(float alignment, float roughness) {
    float ndoth = clamp(alignment, 0.0, 1.0);
    float r = clamp(roughness, 0.02, 1.0);
    float squares = r * r;
    float base = ndoth * ndoth * (squares - 1.0) + 1.0;
    float denom = max(3.141592653589793 * base * base, 1e-6);
    return min(squares / denom, CEL_GGX_PEAK_LIMIT);
}

float3 schlick(float cosine, float3 facingReflectance) {
    float x = clamp(1.0 - clamp(cosine, 0.0, 1.0), 0.0, 1.0);
    float x2 = x * x;
    float x5 = x2 * x2 * x;
    return facingReflectance + (float3(1.0, 1.0, 1.0) - facingReflectance) * x5;
}

float safeShading(float3 light, float3 view, out float3 halfway) {
    float3 combined = light + view;
    float energy = dot(combined, combined);
    halfway = energy > 0.0000001 ? combined * (1.0 / sqrt(energy)) : view;
    return energy > 0.0000001 ? 1.0 : 0.0;
}
