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

int3 packed(uint2 q) {
    uint i = q.y * smallWidth + q.x;
    return int3(i % frameWidth, i / frameWidth, 0);
}

float4 SixWayShade(float4 position : SV_Position) : SV_Target {
    int3 p = int3(uint2(position.xy),0);
    float4 material = F2.Load(p);
    float3 plus = F0.Load(p).rgb;
    float3 minus = F1.Load(p).rgb;
    float3 l = normalize(toLight);
    float3 directional = float3(l.x >= 0 ? plus.x : minus.x,
                                l.y >= 0 ? plus.y : minus.y,
                                l.z >= 0 ? plus.z : minus.z);
    float energy = dot(l * l, directional);
    float fade = smoothstep(0, softLength, F3.Load(p).r-material.g);
    float3 scatter = float3(.68,.78,.92) * energy;
    float3 fire = float3(.30,.075,.018) * material.b * material.r;
    return float4((scatter + fire + .045 * material.r) * fade, material.r * fade);
}

float4 SixWayResolve(float4 position : SV_Position) : SV_Target {
    uint2 p = uint2(position.xy);
    float guide = F2.Load(int3(p,0)).r;
    float2 loc = (float2(p)+.5) * float2(smallWidth,smallHeight) / float2(frameWidth,frameHeight)-.5;
    int2 q0 = int2(floor(loc)); float2 phase=frac(loc);
    float4 value=0; float total=0;
    [unroll] for (int iy=0;iy<2;++iy) {
        [unroll] for(int ix=0;ix<2;++ix) {
            int2 q=clamp(q0+int2(ix,iy),int2(0,0),int2(smallWidth-1,smallHeight-1));
            float diff=abs(guide-F1.Load(packed(q)).r);
            float2 spatial=1-abs(float2(ix,iy)-phase);
            float w=spatial.x*spatial.y*exp(-40*diff)*step(diff,.09);
            value+=F0.Load(packed(q))*w;total+=w;
        }
    }
    if(total<1e-9) return 0;
    return value/total;
}
