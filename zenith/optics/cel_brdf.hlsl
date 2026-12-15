/* 【模块职责】给出可积分的赛璐璐预览 BRDF，包括 GGX 单散射和显式方向反照率补偿。
 * 【上游入口与下游输出】需要非负线性材质预算和校验过的方向反照率；不冒充原版角色材质或灯光。
 * 【线程模型与不变量】所有 lobe 分账；滚降已声明近似；任何无效方向由上游拒绝。
 * 【安全修改指南（供人类与轻量 AI 阅读）】环境补偿依赖真正积分的 E 表，禁止随手拟合一个常数填入。
 */

float smithVisible(float cosine, float alpha) {
    float first = alpha * alpha;
    float denominator = cosine + sqrt(first + (1.0 - first) * cosine * cosine);
    return (2.0 * cosine) / denominator;
}

float3 kullaConty(float eIn, float eOut, float eAverage, float3 spectralAverage) {
    float denominator = max(0.000001, 1.0 - eAverage);
    float normalization = (1.0 - eIn) * (1.0 - eOut) / (3.141592653589793 * denominator);
    float3 scattering = spectralAverage * spectralAverage * eAverage /
        (float3(1.0, 1.0, 1.0) - spectralAverage * (1.0 - eAverage));
    return normalization * scattering;
}

float3 reflectiveSample(float4 incidence, float4 tables) {
    float ndotl = incidence.x;
    float ndotv = incidence.z;
    float alpha = incidence.w;
    float lens = sqrt(max(0.0, 1.0 - ndotl * ndotl));
    float3 light = float3(lens * cos(incidence.y), lens * sin(incidence.y), ndotl);
    float3 view = float3(sqrt(max(0.0, 1.0 - ndotv * ndotv)), 0.0, ndotv);
    float3 normal = float3(0.0, 0.0, 1.0);
    float3 tangent = float3(1.0, 0.0, 0.0);
    float3 halfVector;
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
    float geometry = smithVisible(ndotl,alpha) * smithVisible(ndotv,alpha);
    float shape = valid * geometry * gGXNormal(ndoth,alpha) / max(0.000001,4.0*ndotl*ndotv);
    float3 single = shape * schlick(currentF,baseFresnel);
    float3 spectralAverage = baseFresnel + (float3(1.0,1.0,1.0)-baseFresnel) / 21.0;
    float3 multi = kullaConty(tables.x,tables.y,tables.z,spectralAverage);
    float3 nonSpecular = .44*diffuse + .09*skin*float3(.93,.20,.15) + .10*hair + .06*tables.w*float3(.94,.78,.45);
    return nonSpecular / 3.141592653589793 + .31*(single + multi);
}

float3 cinematicHueFilm(float3 rgb, float stopsLow, float stopsHigh) {
    float peak = max(rgb.r,max(rgb.g,rgb.b));
    if (peak <= 0.0) {
        return float3(0.0,0.0,0.0);
    }
    float t = clamp((log2(peak)-stopsLow)/(stopsHigh-stopsLow),0.0,1.0);
    float toeShoulder = t*t*t*(10.0 + t*(-15.0 + 6.0*t));
    return rgb * (toeShoulder / peak);
}
