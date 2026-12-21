// 【职责】在线性 SDR 的一次最终着色中调整色觉提示、语义轮廓与可选的全画面亮度/颜色变化限速。
// 【上下游】只读当前 RGB、宿主已确认的语义覆盖、上一帧实际输出。首次开启以中性灰初始化历史。
// 【不变量】不依屏幕颜色猜敌友；mode 0、补偿 0、保护关闭精确旁路。没有 GPU→CPU 同步要求。
// 【修改指南】数值限速不是医学保证；HDR、系统叠层、设备亮度和光敏用户测试不能从本着色器外推。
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
float3 ToLab(float3 c) {
    float3 x = mul(float3x3(.4122214708,.5363325363,.0514459929,
       .2119034982,.6806995451,.1073969566,
       .0883024619,.2817188376,.6299787005), c);
    x = pow(max(x, 0.0), 1.0 / 3.0);
    return mul(float3x3(.2104542553,.793617785,-.0040720468,
       1.9779984951,-2.428592205,.4505937099,
       .0259040371,.7827717662,-.808675766), x);
}
float3 FromLab(float3 lab) {
    float3 x=mul(float3x3(1,.3963377774,.2158037573,
                           1,-.1055613458,-.0638541728,
                           1,-.0894841775,-1.291485548),lab);
    x=x*x*x;
    return saturate(mul(float3x3(4.0767416621,-3.3077115913,.2309699292,
      -1.2684380046,2.6097574011,-.3413193965,
      -.0041960863,-.7034186147,1.707614701),x));
}
// Published Machado–Oliveira–Fernandes endpoint matrices evaluate appearance; they are not the correction itself.
float3 Simulate(float3 c,uint m) {
    if(m==1) return saturate(mul(float3x3(.152286,1.052583,-.204868,.114503,.786281,.099216,-.003882,-.048116,1.051998),c));
    if(m==2) return saturate(mul(float3x3(.367322,.860646,-.227968,.280085,.672501,.047413,-.01182,.04294,.968881),c));
    if(m==3) return saturate(mul(float3x3(1.255528,-.076749,-.178779,-.078411,.930809,.147602,.004733,.691367,.3039),c));
    return c;
}
float3 Ordinary(float3 c,uint m,float amount) {
    float3 lab=ToLab(c), seen=ToLab(Simulate(c,m));
    float lost=length(lab.yz-seen.yz);
    float angle=.58;
    if(m==2)angle=-.48;
    if(m==3)angle=.82;
    float sn,cs;
    sincos(angle*amount*saturate(lost*4),sn,cs);
    lab.yz=mul(float2x2(cs,-sn,sn,cs),lab.yz);
    return FromLab(lab);
}
float3 Palette(uint m,uint role,float edge) {
    float3 shade=float3(.027,.180,.420);
    if(role==1)shade=float3(.930,.560,.045);
    if(m==3 && role==1)shade=float3(.890,.540,.355);
    if(m==3 && role==2)shade=float3(.022,.155,.095);
    // Choose the more legible endpoint after the selected appearance model.
    float seenLuma=dot(Simulate(shade,m),float3(.2126,.7152,.0722));
    float ink=1.0;
    if(seenLuma>.179128785)ink=0.0;
    return lerp(shade,ink.xxx,edge);
}
float4 AccessibilityResolve(float4 position: SV_Position): SV_Target {
    int3 p=int3(uint2(position.xy),0);
    float4 current=Scene.Load(p);
    float3 wanted=saturate(current.rgb);
    float4 tag=Semantic.Load(p);
    uint mode=min(visionMode,3u);
    float amount=saturate(intensity);
    if(mode!=0 && amount>0) {
        float3 corrected=Ordinary(wanted,mode,amount);
        uint role=(uint)round(tag.g);
        if(role==1 || role==2) corrected=lerp(corrected,Palette(mode,role,saturate(tag.b)),saturate(tag.r)*amount);
        wanted=corrected;
    }
    if(protect!=0) {
        float3 prev=saturate(Previous.Load(p).rgb);
        float cap=clamp(channelSlew,.12,.36)*clamp(elapsedSeconds,0.0,1.0/15.0);
        float rise=dot(wanted-prev,float3(.2126,.7152,.0722));
        float y=dot(wanted,float3(.2126,.7152,.0722));
        wanted=lerp(wanted,y*float3(1.0,.90,.75),.14*saturate((rise-.12)*4));
        wanted=prev+clamp(wanted-prev,-cap,cap);
    }
    return float4(wanted,current.a);
}
