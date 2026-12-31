// 【模块职责】用两张预乘三通道图重建六向散射，再按深度作软消隐和可选双边放大。
// 【上下游】自有密度烘焙结果与场景深度；直出线性预乘 RGBA 而不接管原游戏进程。
// 【不变量】光向符号选择六个面，平方方向余弦的权和为一；遮挡像素不能跨深度边缘混合。
// 【修改指南】软边使用卡片光学平均深度，不把它说成每次着色都重新沿体积光追。
Texture2D<float4> F0 : register(t0);
Texture2D<float4> F1 : register(t1);
Texture2D<float4> F2 : register(t2);
Texture2D<float4> F3 : register(t3);
cbuffer SixWayShape : register(b5) {
    uint frameWidth;
    uint smallWidth;
    uint smallHeight;
    uint frameHeight;
    float3 toLight;
    float softLength;
};

static const float SIXWAY_MAX_RADIANCE = 65504.0;

uint safeFrameWidth() {return max(frameWidth, 1u);}
uint safeFrameHeight() {return max(frameHeight, 1u);}
uint safeSmallWidth() {return max(smallWidth, 1u);}
uint safeSmallHeight() {return max(smallHeight, 1u);}
float sanitizeSixWayScalar(float v, float lo, float hi) {
    if (!isfinite(v)) {return lo;}
    return clamp(v, lo, hi);
}
float3 sanitizeSixWayRgb(float3 rgb) {
    return float3(
        sanitizeSixWayScalar(rgb.r, 0.0, SIXWAY_MAX_RADIANCE),
        sanitizeSixWayScalar(rgb.g, 0.0, SIXWAY_MAX_RADIANCE),
        sanitizeSixWayScalar(rgb.b, 0.0, SIXWAY_MAX_RADIANCE)
    );
}
float3 safeNormalizeLight(float3 v) {
    if (!all(isfinite(v))) {return float3(0.0, 0.0, 1.0);}
    float lenSq = dot(v, v);
    if (!(lenSq > 1e-12) || !isfinite(lenSq)) {return float3(0.0, 0.0, 1.0);}
    return v * rsqrt(lenSq);
}

int3 packed(uint2 q) {
    uint sw = safeSmallWidth();
    uint fw = safeFrameWidth();
    uint i = q.y * sw + q.x;
    return int3(int(i % fw), int(i / fw), 0);
}

float4 SixWayShade(float4 position : SV_Position) : SV_Target {
    if (frameWidth == 0u || frameHeight == 0u) {return 0;}
    int3 p = int3(int2(uint2(position.xy)), 0);
    float4 material = F2.Load(p);
    float density = sanitizeSixWayScalar(material.r, 0.0, SIXWAY_MAX_RADIANCE);
    float fireFactor = sanitizeSixWayScalar(material.b, 0.0, SIXWAY_MAX_RADIANCE);
    float3 plus = sanitizeSixWayRgb(F0.Load(p).rgb);
    float3 minus = sanitizeSixWayRgb(F1.Load(p).rgb);
    float3 l = safeNormalizeLight(toLight);
    float dirX = l.x >= 0.0 ? plus.x : minus.x;
    float dirY = l.y >= 0.0 ? plus.y : minus.y;
    float dirZ = l.z >= 0.0 ? plus.z : minus.z;
    float3 directional = float3(dirX, dirY, dirZ);
    float energy = sanitizeSixWayScalar(dot(l * l, directional), 0.0, SIXWAY_MAX_RADIANCE);
    float safeSoft = isfinite(softLength) ? max(softLength, 1e-5) : 1e-5;
    float sceneZ = F3.Load(p).r;
    float cardZ = material.g;
    float depthDelta = (isfinite(sceneZ) && isfinite(cardZ)) ? (sceneZ - cardZ) : 0.0;
    float fade = smoothstep(0.0, safeSoft, depthDelta);
    float3 scatter = float3(.68, .78, .92) * energy;
    float3 fire = float3(.30, .075, .018) * fireFactor * density;
    float3 color = sanitizeSixWayRgb((scatter + fire + .045 * density) * fade);
    return float4(color, sanitizeSixWayScalar(density * fade, 0.0, SIXWAY_MAX_RADIANCE));
}

float4 SixWayResolve(float4 position : SV_Position) : SV_Target {
    if (frameWidth == 0u || frameHeight == 0u || smallWidth == 0u || smallHeight == 0u) {return 0;}
    uint fw = safeFrameWidth();
    uint fh = safeFrameHeight();
    uint sw = safeSmallWidth();
    uint sh = safeSmallHeight();
    uint2 p = uint2(position.xy);
    if (p.x >= fw || p.y >= fh) {return 0;}
    float guide = F2.Load(int3(int2(p), 0)).r;
    if (!isfinite(guide)) {return 0;}
    float2 loc = (float2(p) + .5) * float2(sw, sh) / float2(fw, fh) - .5;
    int2 q0 = int2(floor(loc));
    float2 phase = frac(loc);
    int2 maxSmall = int2(int(sw - 1u), int(sh - 1u));
    float4 value = 0;
    float total = 0;
    [unroll] for (int iy = 0; iy < 2; ++iy) {
        [unroll] for (int ix = 0; ix < 2; ++ix) {
            int2 q = clamp(q0 + int2(ix, iy), int2(0, 0), maxSmall);
            uint2 uq = uint2(max(q, int2(0, 0)));
            int3 addr = packed(uq);
            float tapDepth = F1.Load(addr).r;
            float diff = abs(guide - tapDepth);
            if (!isfinite(tapDepth) || diff > .09) {continue;}
            float2 spatial = 1.0 - abs(float2(ix, iy) - phase);
            float w = spatial.x * spatial.y * exp(-40.0 * diff);
            if (!(w > 0.0) || !isfinite(w)) {continue;}
            float4 tap = F0.Load(addr);
            if (!all(isfinite(tap))) {continue;}
            value += tap * w;
            total += w;
        }
    }
    if (!(total >= 1e-9) || !isfinite(total)) {return 0;}
    float4 resolved = value / total;
    return all(isfinite(resolved)) ? resolved : 0;
}
