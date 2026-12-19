// 【模块职责】在已获准原创新材质上用带方向的 SDF 调整本机定格脸部颜色。
// 【上游入口与下游输出】预览绘制管线传入其真实 UV/逐角许可与只读 RG8 纹理，返回旧色或新色。
// 【线程模型与不变量】不更改像素透明度、深度、投影、轮廓或其他材质；未启用返回原值。
// 【安全修改指南】仅对已校验的同一 pose generation/source 使用，切换帧前清空绑定。
uniform mediump sampler2DArray zenithFaceSdf;
uniform vec4 zenithFaceUvRect;
uniform float zenithFaceLayer;
uniform bool zenithFaceEnabled;

vec3 zenithFaceColor(vec3 neutral, vec2 uv, float approvedCorner, bool front) {
    if (!zenithFaceEnabled || !front || approvedCorner < .999) {
        return neutral;
    }
    vec2 chartUv = (uv - zenithFaceUvRect.xy) / (zenithFaceUvRect.zw - zenithFaceUvRect.xy);
    if (any(lessThan(chartUv, vec2(0.0))) || any(greaterThanEqual(chartUv, vec2(1.0)))) {
        return neutral;
    }
    ivec2 texel = ivec2(floor(chartUv * 64.0));
    vec2 sampleValue = texelFetch(zenithFaceSdf, ivec3(texel, int(zenithFaceLayer)), 0).rg;
    if (sampleValue.g < .5) {
        return neutral;
    }
    float distance = (sampleValue.r * 255.0 - 128.0) * .125;
    float t = smoothstep(-2.0, 2.0, distance);
    vec3 shadow = neutral * vec3(.56, .64, .76);
    return mix(shadow, neutral, t);
}
