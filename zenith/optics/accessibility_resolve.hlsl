// 【职责】在线性 SDR 的一次最终着色中调整色觉提示、语义轮廓与可选的全画面亮度/颜色变化限速。
// 【上下游】只读当前 RGB、宿主已确认的语义覆盖、上一帧实际输出。首次开启以中性灰初始化历史。
// 【不变量】不依屏幕颜色猜敌友；mode 0 或补偿 0 且保护关闭精确旁路；有限性清洗保证零 NaN/Inf。
// 【修改指南】数值限速先于高优先级语义预警叠加；HDR、系统叠层、设备亮度和光敏用户测试不能从本着色器外推。
Texture2D<float4> Scene : register(t0);
Texture2D<float4> Semantic : register(t1);
Texture2D<float4> Previous : register(t2);
cbuffer AccessibilityParams : register(b5) {
    uint visionMode;
    uint protect;
    uint width;
    uint height;
    float intensity;
    float elapsedSeconds;
    float channelSlew;
    float unused;
};

float3 Sanitize(float3 c) {
    float3 r = float3(0.0, 0.0, 0.0);
    if (isfinite(c.x)) {
        r.x = c.x;
    }
    if (isfinite(c.y)) {
        r.y = c.y;
    }
    if (isfinite(c.z)) {
        r.z = c.z;
    }
    return saturate(r);
}

float SanitizeAlpha(float a) {
    if (!isfinite(a)) {
        return 1.0;
    }
    return saturate(a);
}

float SafeCbrt(float v) {
    if (!isfinite(v) || v <= 1e-8) {
        return 0.0;
    }
    return pow(v, 1.0 / 3.0);
}

float3 ToLab(float3 c) {
    float3 x = mul(float3x3(0.4122214708, 0.5363325363, 0.0514459929,
        0.2119034982, 0.6806995451, 0.1073969566,
        0.0883024619, 0.2817188376, 0.6299787005), c);
    x = float3(SafeCbrt(x.x), SafeCbrt(x.y), SafeCbrt(x.z));
    return mul(float3x3(0.2104542553, 0.793617785, -0.0040720468,
        1.9779984951, -2.428592205, 0.4505937099,
        0.0259040371, 0.7827717662, -0.808675766), x);
}

float3 LabToLinearRaw(float3 lab) {
    float3 x = mul(float3x3(1.0, 0.3963377774, 0.2158037573,
        1.0, -0.1055613458, -0.0638541728,
        1.0, -0.0894841775, -1.291485548), lab);
    x = x * x * x;
    return mul(float3x3(4.0767416621, -3.3077115913, 0.2309699292,
        -1.2684380046, 2.6097574011, -0.3413193965,
        -0.0041960863, -0.7034186147, 1.707614701), x);
}

bool InGamut(float3 rgb) {
    return all(rgb >= 0.0) && all(rgb <= 1.0);
}

float3 FromLab(float3 lab) {
    float L = saturate(lab.x);
    float3 raw = LabToLinearRaw(float3(L, lab.y, lab.z));
    if (InGamut(raw)) {
        return raw;
    }
    float lo = 0.0;
    float hi = 1.0;
    [unroll]
    for (int i = 0; i < 10; ++i) {
        float mid = 0.5 * (lo + hi);
        float3 cand = LabToLinearRaw(float3(L, lab.y * mid, lab.z * mid));
        if (InGamut(cand)) {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    return saturate(LabToLinearRaw(float3(L, lab.y * lo, lab.z * lo)));
}

// Published Machado–Oliveira–Fernandes endpoint matrices evaluate appearance; they are not the correction itself.
float3 Simulate(float3 c, uint m) {
    if (m == 1u) {
        return saturate(mul(float3x3(0.152286, 1.052583, -0.204868, 0.114503, 0.786281, 0.099216, -0.003882, -0.048116, 1.051998), c));
    }
    if (m == 2u) {
        return saturate(mul(float3x3(0.367322, 0.860646, -0.227968, 0.280085, 0.672501, 0.047413, -0.01182, 0.04294, 0.968881), c));
    }
    if (m == 3u) {
        return saturate(mul(float3x3(1.255528, -0.076749, -0.178779, -0.078411, 0.930809, 0.147602, 0.004733, 0.691367, 0.3039), c));
    }
    return c;
}

float3 Ordinary(float3 c, uint m, float amount) {
    float3 lab = ToLab(c);
    float3 seen = ToLab(Simulate(c, m));
    float lost = length(lab.yz - seen.yz);
    float angle = -0.58;
    if (m == 2u) {
        angle = -0.48;
    }
    if (m == 3u) {
        angle = 0.65;
    }
    float sn, cs;
    sincos(angle * amount * saturate(lost * 4.0), sn, cs);
    lab.yz = mul(float2x2(cs, -sn, sn, cs), lab.yz);
    return FromLab(lab);
}

float3 PaletteShade(uint m, uint role) {
    float3 shade = float3(0.015, 0.110, 0.340);
    if (role == 1u) {
        shade = float3(0.960, 0.680, 0.040);
    }
    if (m == 3u && role == 1u) {
        shade = float3(0.890, 0.540, 0.355);
    }
    if (m == 3u && role == 2u) {
        shade = float3(0.022, 0.155, 0.095);
    }
    return shade;
}

float3 ApplySemanticOverlay(float3 baseColor, uint m, uint role, float mask, float edge) {
    float3 shade = PaletteShade(m, role);
    float3 bg = lerp(baseColor, shade, mask);
    // Choose the more legible icon ink against the actual blended background after appearance simulation.
    float seenBgLuma = dot(Simulate(bg, m), float3(0.2126, 0.7152, 0.0722));
    float ink = 1.0;
    if (seenBgLuma > 0.179128785) {
        ink = 0.0;
    }
    return lerp(bg, ink.xxx, edge);
}

float3 ApplyProtect(float3 wanted, float3 prev) {
    float slew = 0.12;
    if (isfinite(channelSlew)) {
        slew = clamp(channelSlew, 0.12, 0.36);
    }
    float dt = 0.0;
    if (isfinite(elapsedSeconds)) {
        dt = clamp(elapsedSeconds, 0.0, 1.0 / 15.0);
    }
    float cap = slew * dt;
    float3 lumaWeights = float3(0.2126, 0.7152, 0.0722);
    float rise = dot(wanted - prev, lumaWeights);
    float y = dot(wanted, lumaWeights);
    float3 warm = y * float3(1.0, 0.90, 0.75);
    float3 target = lerp(wanted, warm, 0.14 * saturate((rise - 0.12) * 4.0));
    return prev + clamp(target - prev, -cap, cap);
}

float4 AccessibilityResolve(float4 position: SV_Position): SV_Target {
    int3 p = int3(uint2(position.xy), 0);
    float4 current = Scene.Load(p);
    float3 wanted = Sanitize(current.rgb);
    float safeAlpha = SanitizeAlpha(current.a);
    uint mode = min(visionMode, 3u);
    float amount = 0.0;
    if (isfinite(intensity)) {
        amount = saturate(intensity);
    }
    if ((mode == 0u || amount <= 0.0) && protect == 0u) {
        return float4(wanted, safeAlpha);
    }
    if (mode != 0u && amount > 0.0) {
        wanted = Ordinary(wanted, mode, amount);
    }
    if (protect != 0u) {
        wanted = ApplyProtect(wanted, Sanitize(Previous.Load(p).rgb));
    }
    if (mode != 0u && amount > 0.0) {
        float4 tag = Semantic.Load(p);
        float rawRole = 0.0;
        if (isfinite(tag.g)) {
            rawRole = tag.g;
        }
        uint role = uint(clamp(round(rawRole), 0.0, 3.0));
        if (role == 1u || role == 2u) {
            float tagMask = isfinite(tag.r) ? saturate(tag.r) : 0.0;
            float tagEdge = isfinite(tag.b) ? saturate(tag.b) : 0.0;
            wanted = ApplySemanticOverlay(wanted, mode, role, tagMask * amount, tagEdge);
        }
    }
    return float4(wanted, safeAlpha);
}
