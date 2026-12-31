// 【模块职责】在平面发光/遮挡场运行五层方向性辐射区间，按透射率合并远近光。
// 【上下游】线性发光+占据、反照率、上一级方向图和第一遍入射场；输出区间 L/T 或照度。
// 【不变量】只处理光学，不接触角色判定与地图文件；光源与材质来自明确提供的自有场景。
// 【修改指南】近层密位置低方向、远层疏位置高方向；薄墙直射用精确网格行走而非跳采样。
Texture2D<float4> EmissionCoverage : register(t0);
Texture2D<float4> Reflectance : register(t1);
Texture2D<float4> FarIntervals : register(t2);
Texture2D<float4> DirectIrradiance : register(t3);
cbuffer RadianceShape : register(b5) {
    uint width;
    uint height;
    uint level;
    uint levels;
    uint bounce;
    uint reserved0;
    uint reserved1;
    uint reserved2;
};

static const float RC_MAX_RADIANCE = 65504.0;

uint safeWidth() {return max(width, 1u);}
uint safeHeight() {return max(height, 1u);}
float sanitizeScalar(float v, float lo, float hi) {
    if (!isfinite(v)) {return lo;}
    return clamp(v, lo, hi);
}
float3 sanitizeRadiance(float3 rgb) {
    return float3(
        sanitizeScalar(rgb.r, 0.0, RC_MAX_RADIANCE),
        sanitizeScalar(rgb.g, 0.0, RC_MAX_RADIANCE),
        sanitizeScalar(rgb.b, 0.0, RC_MAX_RADIANCE)
    );
}
float4 sanitizeField(float4 field) {
    return float4(sanitizeRadiance(field.rgb), sanitizeScalar(field.a, 0.0, 1.0));
}

bool inside(int2 p) {
    if (width == 0u || height == 0u) {return false;}
    return all(p >= 0) && p.x < int(width) && p.y < int(height);
}
int3 address(uint linearId) {
    uint w = safeWidth();
    return int3(int(linearId % w), int(linearId / w), 0);
}
uint raysAt(uint k) {return 4u << (2u * min(k, 14u));}
uint stepAt(uint k) {return 2u << min(k, 30u);}
uint2 shapeAt(uint k) {return max(uint2(safeWidth(), safeHeight()) / stepAt(k), uint2(1u, 1u));}
float2 centerAt(int2 q, uint k) {return (float2(q) + .5) * float(stepAt(k));}
uint intervalId(int2 q, uint ray, uint k) {
    uint2 uq = uint2(max(q, int2(0, 0)));
    return (uq.y * shapeAt(k).x + uq.x) * raysAt(k) + ray;
}
float3 neighboringAir(int2 p) {
    float3 result = 0.;
    float mass = 0.;
    int2 d[4] = {int2(1, 0), int2(-1, 0), int2(0, -1), int2(0, 1)};
    for (int i = 0; i < 4; i++) {
        int2 q = p + d[i];
        if (!inside(q)) {continue;}
        float cov = sanitizeScalar(EmissionCoverage.Load(int3(q, 0)).a, 0.0, 1.0);
        if (cov < .5) {
            result += sanitizeRadiance(DirectIrradiance.Load(int3(q, 0)).rgb);
            mass += 1.;
        }
    }
    return sanitizeRadiance(result / max(1., mass));
}
float3 atSurface(int2 p, float3 emission) {
    float3 safeEmission = sanitizeRadiance(emission);
    if (bounce == 0u) {return safeEmission;}
    float3 refl = sanitizeRadiance(Reflectance.Load(int3(p, 0)).rgb);
    return sanitizeRadiance(safeEmission + refl * neighboringAir(p));
}
// 半开网格区间。边界之外是本场明确的黑色环境，不从外侧带回光或读越界。
float4 interval(float2 origin, float2 direction, float start, float stop, bool shade) {
    const float eps = .0002;
    if (!all(isfinite(origin)) || !all(isfinite(direction)) || !isfinite(start) || !isfinite(stop)) {
        return float4(0., 0., 0., 1.);
    }
    float span = stop - start;
    if (!(span > eps) || dot(direction, direction) < 1e-12) {return float4(0., 0., 0., 1.);}
    float2 at = origin + direction * (start + eps);
    int2 p = int2(floor(at));
    int stepX = direction.x >= 0. ? 1 : -1;
    int stepY = direction.y >= 0. ? 1 : -1;
    int2 stepDir = int2(stepX, stepY);
    float2 inv = 1. / max(abs(direction), float2(.000001, .000001));
    int edgeX = stepDir.x > 0 ? 1 : 0;
    int edgeY = stepDir.y > 0 ? 1 : 0;
    float2 next = (float2(p) + float2(edgeX, edgeY) - at) * float2(stepDir) * inv;
    uint gridBudget = safeWidth() + safeHeight() + 4u;
    uint spanBudget = uint(ceil(min(span, 4096.0) * 1.5)) + 4u;
    uint maxSteps = clamp(min(spanBudget, gridBudget), 96u, 4096u);
    float3 light = 0.;
    float t = 1.;
    float travel = eps;
    for (uint i = 0u; i < maxSteps && travel < span; i++) {
        if (!inside(p)) {return float4(sanitizeRadiance(light), 0.);}
        float4 cellMaterial = EmissionCoverage.Load(int3(p, 0));
        float coverage = sanitizeScalar(cellMaterial.a, 0.0, 1.0);
        if (coverage > 0.0) {
            if (shade) {light = sanitizeRadiance(light + t * coverage * atSurface(p, cellMaterial.rgb));}
            t *= 1. - coverage;
            if (!(t >= .00001)) {return float4(sanitizeRadiance(light), 0.);}
        }
        if (abs(next.x - next.y) < .00002) {travel = eps + next.x; next += inv; p += stepDir;}
        else if (next.x < next.y) {travel = eps + next.x; next.x += inv.x; p.x += stepDir.x;}
        else {travel = eps + next.y; next.y += inv.y; p.y += stepDir.y;}
    }
    if (travel < span) {t = 0.;}
    return float4(sanitizeRadiance(light), sanitizeScalar(t, 0.0, 1.0));
}
float visibility(float2 p, float2 q) {
    float2 d = q - p;
    float r = length(d);
    if (!isfinite(r) || r < .001) {return 1.;}
    return interval(p, d / r, 0., r, false).a;
}
float4 farRay(int2 probe, uint ray, uint k) {
    return sanitizeField(FarIntervals.Load(address(intervalId(probe, ray, k))));
}
float2 angularDirection(uint ray, uint k) {
    float angle = (float(ray) + .5) * (6.283185307179586 / float(raysAt(k)));
    return float2(cos(angle), sin(angle));
}
float4 finerDirections(float2 fineCenter, int2 probe, uint direction, uint k) {
    float4 sum = 0.;
    uint shift = min(k, 28u);
    uint prevLevel = k > 0u ? (k - 1u) : 0u;
    float boundary = 2. * float((1u << shift) - 1u);
    float2 join = fineCenter + angularDirection(direction, prevLevel) * boundary;
    for (uint child = 0u; child < 4u; child++) {
        uint sub = direction * 4u + child;
        float2 exitPoint = centerAt(probe, k) + angularDirection(sub, k) * boundary;
        float connect = sanitizeScalar(visibility(join, exitPoint), 0.0, 1.0);
        if (connect > 0.0) {sum += connect * farRay(probe, sub, k);}
    }
    return sanitizeField(sum * .25);
}
float4 surrounding(float2 position, uint direction, uint k, bool angular) {
    float2 grid = position / float(stepAt(k)) - .5;
    float2 weight = frac(grid);
    int2 lower = int2(floor(grid));
    int2 maxProbe = int2(shapeAt(k)) - int2(1, 1);
    float4 sum = 0.;
    float total = 0.;
    for (int iy = 0; iy < 2; iy++) {
        for (int ix = 0; ix < 2; ix++) {
            int2 probe = clamp(lower + int2(ix, iy), int2(0, 0), maxProbe);
            float wx = ix == 0 ? (1. - weight.x) : weight.x;
            float wy = iy == 0 ? (1. - weight.y) : weight.y;
            float vis = sanitizeScalar(visibility(position, centerAt(probe, k)), 0.0, 1.0);
            float w = wx * wy * vis;
            if (w > 0.0 && isfinite(w)) {
                float4 ray = angular ? finerDirections(position, probe, direction, k) : farRay(probe, direction, k);
                sum += w * sanitizeField(ray);
                total += w;
            }
        }
    }
    if (!(total > 0.0) || !isfinite(total)) {return 0.;}
    return sanitizeField(sum / total);
}
float4 RadianceCascade(float4 fragment:SV_Position):SV_Target0 {
    if (width == 0u || height == 0u) {return 0.;}
    uint2 pixel = uint2(fragment.xy);
    if (pixel.x >= width || pixel.y >= height) {return 0.;}
    uint id = pixel.y * width + pixel.x;
    uint rays = raysAt(level);
    uint probe = id / rays;
    uint ray = id % rays;
    uint2 dims = shapeAt(level);
    if (probe >= dims.x * dims.y) {return 0.;}
    int2 q = int2(int(probe % dims.x), int(probe / dims.x));
    float2 center = centerAt(q, level);
    float2 direction = angularDirection(ray, level);
    uint shift = min(level, 28u);
    float from = 2. * float((1u << shift) - 1u);
    float to = 2. * float((1u << (shift + 1u)) - 1u);
    float4 nearField = sanitizeField(interval(center, direction, from, to, true));
    if (level + 1u >= levels || !(nearField.a > 0.0) || !isfinite(nearField.a)) {return nearField;}
    float4 farField = sanitizeField(surrounding(center, ray, level + 1u, true));
    return sanitizeField(float4(nearField.rgb + nearField.a * farField.rgb, nearField.a * farField.a));
}
float4 RadianceCollapse(float4 fragment:SV_Position):SV_Target0 {
    if (width == 0u || height == 0u) {return float4(0., 0., 0., 1.);}
    uint2 xy = uint2(fragment.xy);
    if (xy.x >= width || xy.y >= height) {return float4(0., 0., 0., 1.);}
    float2 center = float2(xy) + .5;
    float3 sum = 0.;
    float4 cell = EmissionCoverage.Load(int3(int2(xy), 0));
    float coverage = sanitizeScalar(cell.a, 0.0, 1.0);
    if (coverage >= .999) {
        return float4(atSurface(int2(xy), cell.rgb), 1.);
    }
    for (uint i = 0u; i < 4u; i++) {sum += sanitizeRadiance(surrounding(center, i, 0u, false).rgb);}
    return float4(sanitizeRadiance(sum * .25), 1.);
}
