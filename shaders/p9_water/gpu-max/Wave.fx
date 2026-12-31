#include "../Include/Common.fx"
int renderingPass=RenderingPass_Map_Water+1;
int renderingSorting=RenderingSorting_FrontToBack;
float4x4 WorldViewProjection : WORLDVIEWPROJECTION;
texture diffuse_tex : ATTRIBUTE < string name="/Shaders/textures/dummy.jpg"; string description="diffuse texture"; >;
sampler2D Sampler : register(s0) = sampler_state {
    Texture=<diffuse_tex>; AddressU=Clamp; AddressV=Clamp; MagFilter=Linear; MinFilter=Linear; MipFilter=Linear;
};
struct WaveVSOut { float4 clip:POSITION; float4 color:COLOR0; float2 uv:TEXCOORD0; };
struct WavePSIn { float4 color:COLOR0; float2 uv:TEXCOORD0; };
WaveVSOut VS(float3 pos:POSITION,float4 color:COLOR0,float2 uv:TEXCOORD0) {
    WaveVSOut o = (WaveVSOut)0; o.clip=mul(float4(pos,1),WorldViewProjection); o.color=color; o.uv=uv; return o;
}
float4 PS(WavePSIn o) : COLOR0 {
    float4 tint=tex2D(Sampler,o.uv)*o.color;
    float2 p=o.uv*2-1;
    float mask=saturate(1-dot(p,p));
    float dist=sqrt(max(dot(p,p),1e-6));
    float foam=smoothstep(.26,.86,tint.a)*(.58+.42*cos(32*dist));
    tint.rgb+=.22*foam;
    return float4(tint.rgb,tint.a*mask*(2-mask));
}
technique FixedFunction {
    pass Normal {
        VertexShader=compile vs_3_0 VS(); PixelShader=compile ps_3_0 PS();
        ColorWriteEnable=Red|Green|Blue; CullMode=CW; Lighting=false; ZEnable=true; ZWriteEnable=false;
        AlphaBlendEnable=true; SrcBlend=SrcAlpha; DestBlend=InvSrcAlpha;
    }
}
