/* 【模块职责】实现纹素锁定和 Vogel 盘接触硬化阴影数学，仅依赖注明深度的光照纹理。
 * 【上游入口与下游输出】调用端提供正交光空间点、阴影贴图单位、接收深度与显式光源半径。
 * 【线程模型与不变量】无挡光时全透；非正深度不当作 blocker；搜索与滤波分别实采样。
 * 【安全修改指南（供人类与轻量 AI 阅读）】不将程序正交深度证据当作游戏级联或角色接触阴影。
 */

float2 snapCascade(float2 lightCenter, float cascadeRadius, float textureWidth) {
    float unit = (2.0 * cascadeRadius) / textureWidth;
    return float2(texelSnap(lightCenter.x, unit), texelSnap(lightCenter.y, unit));
}

float2 vogelOffset(int index, float rotation) {
    float radius = sqrt((float(index) + 0.5) / 32.0);
    float angle = 2.399963229728653 * float(index) + rotation;
    return radius * float2(cos(angle), sin(angle));
}

float4 contactShadow(float2 coordinate, float receiver, float sourceRadius, float texel,
                    float bias, float searchTexels, float rotation) {
    float total = 0.0;
    float blockers = 0.0;
    for (int sampleIndex = 0; sampleIndex < 32; ++sampleIndex) {
        float2 offset = searchTexels * vogelOffset(sampleIndex, rotation);
        float depth = sampleLightDepth(coordinate + offset);
        if (depth > 0.0 && depth + bias < receiver) {
            total += depth;
            blockers += 1.0;
        }
    }
    if (blockers <= 0.0) {
        return float4(1.0, 0.0, 0.0, 0.0);
    }
    float average = total / blockers;
    float radius = pcssPenumbra(receiver, average, sourceRadius);
    float filterWidth = radius / texel;
    float visible = 0.0;
    for (int sampleIndex = 0; sampleIndex < 32; ++sampleIndex) {
        float2 offset = filterWidth * vogelOffset(sampleIndex, rotation);
        float depth = sampleLightDepth(coordinate + offset);
        visible += (depth <= 0.0 || depth + bias >= receiver) ? 1.0 : 0.0;
    }
    return float4(visible / 32.0, radius, average, blockers);
}
