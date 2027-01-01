/* 【模块职责】给出可积分的赛璐璐预览 BRDF，包括 GGX 单散射和显式方向反照率补偿。
 * 【上游入口与下游输出】需要非负线性材质预算和校验过的方向反照率；不冒充原版角色材质或灯光。
 * 【线程模型与不变量】所有 lobe 分账；滚降已声明近似；任何无效方向由上游拒绝。
 * 【安全修改指南（供人类与轻量 AI 阅读）】环境补偿依赖真正积分的 E 表，禁止随手拟合一个常数填入。
 */

#ifndef CEL_SPECULAR_CAP
#define CEL_SPECULAR_CAP 16.0
#endif

#ifndef CEL_FP16_MAX
#define CEL_FP16_MAX 65504.0
#endif

float celSanitizeFinite(float value, float lowerBound, float upperBound) {
    if (isnan(value)) {
        return lowerBound;
    }
    if (isinf(value)) {
        return value > 0.0 ? upperBound : lowerBound;
    }
    return clamp(value, lowerBound, upperBound);
}

float3 celSanitizeRgb(float3 rgb, float upperBound) {
    return float3(
        celSanitizeFinite(rgb.r, 0.0, upperBound),
        celSanitizeFinite(rgb.g, 0.0, upperBound),
        celSanitizeFinite(rgb.b, 0.0, upperBound)
    );
}

float smithVisible(float cosine, float alpha) {
    float safeCos = celSanitizeFinite(cosine, 0.0, 1.0);
    float safeAlpha = celSanitizeFinite(alpha, 0.02, 1.0);
    float first = safeAlpha * safeAlpha;
    float denominator = max(safeCos + sqrt(first + (1.0 - first) * safeCos * safeCos), 1e-6);
    return (2.0 * safeCos) / denominator;
}

float3 kullaConty(float eIn, float eOut, float eAverage, float3 spectralAverage) {
    float safeIn = celSanitizeFinite(eIn, 0.0, 1.0);
    float safeOut = celSanitizeFinite(eOut, 0.0, 1.0);
    float safeAvg = celSanitizeFinite(eAverage, 0.0, 1.0);
    float3 safeSpec = celSanitizeRgb(spectralAverage, 1.0);
    float denominator = max(1e-6, 1.0 - safeAvg);
    float normalization = (1.0 - safeIn) * (1.0 - safeOut) / (3.141592653589793 * denominator);
    float3 scatterDenom = max(
        float3(1e-6, 1e-6, 1e-6),
        float3(1.0, 1.0, 1.0) - safeSpec * (1.0 - safeAvg)
    );
    float3 scattering = safeSpec * safeSpec * safeAvg / scatterDenom;
    return normalization * scattering;
}

float3 reflectiveSample(float4 incidence, float4 tables) {
    float ndotl = celSanitizeFinite(incidence.x, -1.0, 1.0);
    float phi = (isnan(incidence.y) || isinf(incidence.y)) ? 0.0 : incidence.y;
    float ndotv = celSanitizeFinite(incidence.z, -1.0, 1.0);
    float alpha = celSanitizeFinite(incidence.w, 0.02, 1.0);
    float lens = sqrt(max(0.0, 1.0 - ndotl * ndotl));
    float3 light = float3(lens * cos(phi), lens * sin(phi), ndotl);
    float3 view = float3(sqrt(max(0.0, 1.0 - ndotv * ndotv)), 0.0, ndotv);
    float3 normal = float3(0.0, 0.0, 1.0);
    float3 tangent = float3(1.0, 0.0, 0.0);
    float3 halfVector = float3(0.0, 0.0, 0.0);
    float valid = safeShading(light, view, halfVector);
    float halfLight = .5 + .5 * ndotl;
    float3 diffuse = celRamp(halfLight, float3(.12,.20,.33), float3(.78,.21,.24), float3(.91,.77,.61),
        float2(.50,.72), .06);
    float skin = max(0.0, hermiteEdge(halfLight,.53,.06) - hermiteEdge(halfLight,.69,.06));
    float bright = hairLobe(tangent, normal, halfVector, .13, 30.0);
    float warm = hairLobe(tangent, normal, halfVector, -.31, 11.0);
    float3 hair = .65 * bright * float3(.90,.72,.40) + .35 * warm * float3(.45,.61,.78);
    float3 baseFresnel = float3(.18,.25,.30);
    float ndoth = clamp(halfVector.z, 0.0, 1.0);
    float currentF = clamp(dot(halfVector, view), 0.0, 1.0);
    float3 single = float3(0.0, 0.0, 0.0);
    if (valid > 0.0 && ndotl > 0.0 && ndotv > 0.0) {
        float geometry = smithVisible(ndotl, alpha) * smithVisible(ndotv, alpha);
        float shape = geometry * gGXNormal(ndoth, alpha) / max(1e-6, 4.0 * ndotl * ndotv);
        single = min(
            shape * schlick(currentF, baseFresnel),
            float3(CEL_SPECULAR_CAP, CEL_SPECULAR_CAP, CEL_SPECULAR_CAP)
        );
    }
    float3 spectralAverage = baseFresnel + (float3(1.0,1.0,1.0)-baseFresnel) / 21.0;
    float3 multi = kullaConty(tables.x, tables.y, tables.z, spectralAverage);
    float safeAmbient = celSanitizeFinite(tables.w, 0.0, CEL_FP16_MAX);
    float3 nonSpecular = .44*diffuse + .09*skin*float3(.93,.20,.15) + .10*hair + .06*safeAmbient*float3(.94,.78,.45);
    return celSanitizeRgb(nonSpecular / 3.141592653589793 + .31*(single + multi), CEL_FP16_MAX);
}

float3 cinematicHueFilm(float3 rgb, float stopsLow, float stopsHigh) {
    float3 safeRgb = celSanitizeRgb(rgb, CEL_FP16_MAX);
    float peak = max(safeRgb.r, max(safeRgb.g, safeRgb.b));
    if (peak <= 0.0) {
        return float3(0.0, 0.0, 0.0);
    }
    float safeLow = celSanitizeFinite(stopsLow, -64.0, 64.0);
    float safeHigh = celSanitizeFinite(stopsHigh, -64.0, 64.0);
    float span = max(safeHigh - safeLow, 1e-4);
    float t = clamp((log2(peak) - safeLow) / span, 0.0, 1.0);
    float toeShoulder = t * t * t * (10.0 + t * (-15.0 + 6.0 * t));
    return celSanitizeRgb(safeRgb * (toeShoulder / peak), CEL_FP16_MAX);
}
