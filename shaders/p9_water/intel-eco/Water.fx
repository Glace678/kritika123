// P9 intel-eco | uses the stock animated texture matrices as a clock.
#include "../Include/Common.fx"
#include "../Include/Fog.fx"
int renderingPass = RenderingPass_Map_Water;
texture water_tex1 : ATTRIBUTE < string name="/Shaders/textures/dummy.jpg"; string description="diffuse texture"; >;
texture water_tex2 : ATTRIBUTE < string name="/Shaders/textures/dummy.jpg"; string description="diffuse texture"; >;
float4x4 WorldView : WORLDVIEW;
float4x4 Projection : PROJECTION;
float4x4 textureTransform1, textureTransform2;
sampler2D WaterSampler1 : register(s0) = sampler_state {
    Texture=<water_tex1>; AddressU=Wrap; AddressV=Wrap; MinFilter=Linear; MagFilter=Linear; MipFilter=Linear;
};
sampler2D WaterSampler2 : register(s1) = sampler_state {
    Texture=<water_tex2>; AddressU=Wrap; AddressV=Wrap; MinFilter=Linear; MagFilter=Linear; MipFilter=Linear;
};
struct WaterVSOut {
    float4 clip : POSITION;
    float4 tint : COLOR0;
    float4 uv : TEXCOORD0;
    float4 viewDepth : TEXCOORD1;
};
struct WaterPSIn {
    float4 tint : COLOR0;
    float4 uv : TEXCOORD0;
    float4 viewDepth : TEXCOORD1;
};
float2 flow(float2 uv, float4x4 m) { return uv.x*m[0].xy + uv.y*m[1].xy + frac(m[2].xy); }

WaterVSOut VertexNormal(float3 p:POSITION,float4 tint:COLOR0,float2 a:TEXCOORD0,float2 b:TEXCOORD1) {
    WaterVSOut o = (WaterVSOut)0;
    o.uv=float4(flow(a,textureTransform1), flow(b,textureTransform2));

    float3 v=mul(float4(p,1),WorldView).xyz;
    o.clip=mul(float4(v,1),Projection);
    o.tint=tint;
    o.viewDepth=float4(-v,v.z);
    return o;
}
float4 PixelNormal(WaterPSIn i) : COLOR0 {
    float4 a=tex2D(WaterSampler1,i.uv.xy);
    float4 b=tex2D(WaterSampler2,i.uv.zw);
    float3 base=a.rgb*b.rgb*i.tint.rgb;
    float depth=saturate(a.a*b.a*i.tint.a);
    float gloss=saturate(a.g+b.r-1.18);
    float3 lit=base+gloss*gloss*float3(.11,.19,.24);
    float alpha=smoothstep(0.0,0.04,depth)*sqrt(max(depth,1e-6));
    float4 fog=GetFogColorOnly(lit,i.viewDepth.w,1);
    return float4(fog.rgb, fog.a*alpha);
}
technique Shader2 {
    pass Normal {
        VertexShader = compile vs_2_0 VertexNormal();
        PixelShader = compile ps_2_0 PixelNormal();
        CullMode=CW; FillMode=Solid; Lighting=false; ZEnable=true; ZWriteEnable=false;
        AlphaBlendEnable=true; SrcBlend=SrcAlpha; DestBlend=InvSrcAlpha;
    }
}
