// 【模块职责】在指数深度视锥体素中计算有色散射源，再沿观察射线积分至真实提供的深度。
// 【上下游】输入体素介质、光照/遮挡、光向与教学/调用者场景颜色深度；输出线性 RGBA。
// 【不变量】透明度为透射率，几何背后不继续积分；场景或游戏战斗状态均不会被改写。
// 【修改指南】g、光色和密度来自独立照明数据，不能从原版地图日期表假造。
Texture2D<float4> Field0 : register(t0);
Texture2D<float4> Field1 : register(t1);
Texture2D<float4> Field2 : register(t2);
cbuffer FroxelShape : register(b5) {
    uint atlasWidth;
    uint visibleWidth;
    uint visibleHeight;
    uint tileX;
    uint tileY;
    uint slices;
    float nearZ;
    float farZ;
};

static const float FROXEL_MAX_RADIANCE = 65504.0;

uint safeAtlasWidth() {return max(atlasWidth, 1u);}
uint safeVisibleWidth() {return max(visibleWidth, 1u);}
uint safeVisibleHeight() {return max(visibleHeight, 1u);}
uint safeTileX() {return max(tileX, 1u);}
uint safeTileY() {return max(tileY, 1u);}
uint safeSlices() {return max(slices, 1u);}
float safeNearZ() {return isfinite(nearZ) ? max(nearZ, 1e-4) : 1e-4;}
float safeFarZ() {
    float n = safeNearZ();
    return isfinite(farZ) ? max(farZ, n + 1e-3) : (n + 1e-3);
}
float sanitizeFroxelScalar(float v, float lo, float hi) {
    if (!isfinite(v)) {return lo;}
    return clamp(v, lo, hi);
}
float3 sanitizeFroxelRgb(float3 rgb) {
    return float3(
        sanitizeFroxelScalar(rgb.r, 0.0, FROXEL_MAX_RADIANCE),
        sanitizeFroxelScalar(rgb.g, 0.0, FROXEL_MAX_RADIANCE),
        sanitizeFroxelScalar(rgb.b, 0.0, FROXEL_MAX_RADIANCE)
    );
}
float3 safeNormalizeOrZero(float3 v) {
    if (!all(isfinite(v))) {return float3(0.0, 0.0, 0.0);}
    float lenSq = dot(v, v);
    if (!(lenSq > 1e-12) || !isfinite(lenSq)) {return float3(0.0, 0.0, 0.0);}
    return v * rsqrt(lenSq);
}

uint flatIndex(uint2 p) {return p.y * safeAtlasWidth() + p.x;}
int3 address(uint index) {
    uint w = safeAtlasWidth();
    return int3(int(index % w), int(index / w), 0);
}
uint flatCell(uint2 xy, uint z) {return (z * safeTileY() + xy.y) * safeTileX() + xy.x;}
float3 viewRay(float2 uv) {
    float aspect = float(safeVisibleWidth()) / float(safeVisibleHeight());
    float2 p = (uv * 2.0 - 1.0) * float2(0.6 * aspect, 0.6);
    return float3(p, 1.0);
}
float sliceBoundary(uint z) {
    float n = safeNearZ();
    float f = safeFarZ();
    float ratio = max(f / n, 1.0);
    float t = saturate(float(z) / float(safeSlices()));
    return n * exp2(log2(ratio) * t);
}
float phaseMix(float cosine, float rawG) {
    const float inv4Pi = 0.07957747154594767;
    float safeCos = sanitizeFroxelScalar(cosine, -1.0, 1.0);
    float g = sanitizeFroxelScalar(rawG, -.95, .95);
    float denom = max(.000001, 1.0 + g * g - 2.0 * g * safeCos);
    float mie = (1.0 - g * g) * rsqrt(denom) / denom;
    float rayleigh = .75 * (1.0 + safeCos * safeCos);
    return inv4Pi * lerp(rayleigh, mie, .78);
}
float4 FroxelInject(float4 fragment:SV_Position):SV_Target0 {
    if (atlasWidth == 0u || tileX == 0u || tileY == 0u || slices == 0u) {return 0.;}
    uint tx = safeTileX();
    uint ty = safeTileY();
    uint sz = safeSlices();
    uint id = flatIndex(uint2(fragment.xy));
    if (id >= tx * ty * sz) {return 0.;}
    uint2 cell = uint2(id % tx, (id / tx) % ty);
    float3 view = safeNormalizeOrZero(viewRay((float2(cell) + .5) / float2(tx, ty)));
    int3 at = address(id);
    float4 medium = Field0.Load(at);
    float4 light = Field1.Load(at);
    float4 incoming = Field2.Load(at);
    float3 lightDir = safeNormalizeOrZero(incoming.xyz);
    float cosine = clamp(dot(-view, lightDir), -1., 1.);
    float3 medRgb = sanitizeFroxelRgb(medium.rgb);
    float3 lightRgb = sanitizeFroxelRgb(light.rgb);
    float lightVis = sanitizeFroxelScalar(light.a, 0.0, 1.0);
    float3 source = sanitizeFroxelRgb(medRgb * lightRgb * lightVis * phaseMix(cosine, incoming.a));
    return float4(source, sanitizeFroxelScalar(medium.a, 0.0, FROXEL_MAX_RADIANCE));
}
float3 integrateCell(float4 coeff, float meters, float transmission, out float nextT) {
    float safeT = sanitizeFroxelScalar(transmission, 0.0, 1.0);
    float safeMeters = sanitizeFroxelScalar(meters, 0.0, FROXEL_MAX_RADIANCE);
    float sigma = sanitizeFroxelScalar(coeff.a, 0.0, FROXEL_MAX_RADIANCE);
    float tau = max(0., sigma * safeMeters);
    float stay = exp(-tau);
    nextT = safeT * stay;
    if (safeT <= 1e-6) {return float3(0.0, 0.0, 0.0);}
    float path = safeMeters * (1. - .5 * tau + tau * tau / 6.);
    if (tau > .0001 && sigma > 1e-6) {path = (1.0 - stay) / sigma;}
    return sanitizeFroxelRgb(safeT * sanitizeFroxelRgb(coeff.rgb) * path);
}
float4 FroxelResolve(float4 fragment:SV_Position):SV_Target0 {
    if (atlasWidth == 0u || visibleWidth == 0u || visibleHeight == 0u || tileX == 0u || tileY == 0u || slices == 0u) {
        return float4(0., 0., 0., 1.);
    }
    uint vw = safeVisibleWidth();
    uint vh = safeVisibleHeight();
    uint tx = safeTileX();
    uint ty = safeTileY();
    uint sz = safeSlices();
    uint pixel = flatIndex(uint2(fragment.xy));
    if (pixel >= vw * vh) {return 0.;}
    uint2 xy = uint2(pixel % vw, pixel / vw);
    float2 uv = (float2(xy) + .5) / float2(vw, vh);
    uint2 tile = min(uint2(uv * float2(tx, ty)), uint2(tx - 1u, ty - 1u));
    float4 background = Field1.Load(address(pixel));
    float n = safeNearZ();
    float f = safeFarZ();
    float limit = sanitizeFroxelScalar(background.a, n, f);
    float rayScale = length(viewRay(uv));
    float transmission = 1.;
    float z0 = n;
    float3 radiance = 0.;
    for (uint k = 0u; k < sz; k++) {
        float z1 = sliceBoundary(k + 1u);
        float meters = max(0., min(limit, z1) - z0) * rayScale;
        if (meters <= 0.) {break;}
        float nextT = 0.0;
        radiance = sanitizeFroxelRgb(radiance + integrateCell(Field0.Load(address(flatCell(tile, k))), meters, transmission, nextT));
        transmission = nextT;
        z0 = z1;
    }
    float3 totalRgb = radiance;
    if (transmission > 1e-6) {
        totalRgb = sanitizeFroxelRgb(totalRgb + transmission * sanitizeFroxelRgb(background.rgb));
    }
    return float4(sanitizeFroxelRgb(totalRgb), sanitizeFroxelScalar(transmission, 0.0, 1.0));
}
