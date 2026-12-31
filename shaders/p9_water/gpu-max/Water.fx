// P9 gpu-max | uses the stock animated texture matrices as a clock.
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
    float3 surface : TEXCOORD2;
};
static const float TWO_PI = 6.2831853;
static const float INV_TWO_PI = 0.15915494;
struct WaterPSIn {
    float4 tint : COLOR0;
    float4 uv : TEXCOORD0;
    float4 viewDepth : TEXCOORD1;
    float3 surface : TEXCOORD2;
};
float wrapRad(float rad) { return frac(rad * INV_TWO_PI) * TWO_PI; }
float2 flow(float2 uv, float4x4 m) { return uv.x*m[0].xy + uv.y*m[1].xy + frac(m[2].xy); }
float3 gerstner(float2 xz,float2 dir,float k,float amp,float phase) {
    float theta=wrapRad(dot(xz,dir)*k + phase);
    return float3(dir.x*.42*cos(theta), sin(theta), dir.y*.42*cos(theta))*amp;
}
WaterVSOut VertexNormal(float3 p:POSITION,float4 tint:COLOR0,float2 a:TEXCOORD0,float2 b:TEXCOORD1) {
    WaterVSOut o = (WaterVSOut)0;
    o.uv=float4(flow(a,textureTransform1), flow(b,textureTransform2));
    float phaseTurn = frac(frac(frac(textureTransform1[2].x)*5.0) + frac(frac(textureTransform2[2].y)*3.0));
    float phase = TWO_PI * phaseTurn;
    float2 base = p.xz;
    p += (gerstner(base,float2(.8,.6),.55,.037,phase)
          + gerstner(base,float2(-.6,.8),1.52,.014,2*phase))*saturate(tint.a);
    o.surface=float3(base,phase);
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
    float distFade=saturate(1.0-i.viewDepth.w*0.006);
    float2 radial=frac(i.surface.xy*.12)-.5;
    float r=sqrt(max(dot(radial,radial),1e-8));
    float ring=sin(wrapRad(72.0*r-i.surface.z*3.0))*saturate(1-2*r)*distFade;
    float2 slope=(a.rg+b.gr-1)*.44+radial/r*(.09*ring);
    // World-space derivatives of both Gerstner waves. The original animated matrices provide time.
    float2 k0=float2(.8,.6)*.55;
    float2 k1=float2(-.6,.8)*1.52;
    slope-=k0*(.037*cos(wrapRad(dot(i.surface.xy,k0)+i.surface.z)));
    slope-=k1*(.014*cos(wrapRad(dot(i.surface.xy,k1)+2.0*i.surface.z)));
    slope*=distFade;
    float3 rawNormal=mul(float3(slope.x,1,slope.y),(float3x3)WorldView);
    float3 normal=rawNormal*rsqrt(max(dot(rawNormal,rawNormal),1e-6));
    float3 eye=i.viewDepth.xyz*rsqrt(max(dot(i.viewDepth.xyz,i.viewDepth.xyz),1e-6));
    float facing=saturate(abs(dot(normal,eye)));
    float f=1.0-facing;
    float f2=f*f;
    float fresnel=.035+.9*(f2*f2*f);
    float3 halfSum=eye+float3(.36,.78,.51);
    float3 halfVec=halfSum*rsqrt(max(dot(halfSum,halfSum),1e-6));
    float glint=pow(max(saturate(dot(normal,halfVec)),1e-4),42)*distFade;
    float shore=(1-smoothstep(.05,.62,depth))*smoothstep(.03,.22,depth);
    float foam=shore*smoothstep(.38,.68,a.g+b.b*.31+ring*.07);
    float2 uv=i.uv.xy+(.031*slope);
    float fine=tex2D(WaterSampler2,2.0*uv+i.uv.zw).g;
    float fleck=1.0-abs(2.0*fine-1.0);
    float caustic=fleck*fleck*fleck*(1-fresnel)*depth;
    float3 lit=lerp(base+float3(.051,.137,.16)*caustic,float3(.23,.55,.71),fresnel*.75)+glint*.52+foam*.33;
    float shallowAlpha=smoothstep(0.0,0.04,depth)*sqrt(max(depth,1e-6));
    float alpha=saturate(shallowAlpha+foam*.17);
    float4 fog=GetFogColorOnly(lit,i.viewDepth.w,1);
    return float4(fog.rgb, fog.a*alpha);
}
technique Shader2 {
    pass Normal {
        VertexShader = compile vs_3_0 VertexNormal();
        PixelShader = compile ps_3_0 PixelNormal();
        CullMode=CW; FillMode=Solid; Lighting=false; ZEnable=true; ZWriteEnable=false;
        AlphaBlendEnable=true; SrcBlend=SrcAlpha; DestBlend=InvSrcAlpha;
    }
}
