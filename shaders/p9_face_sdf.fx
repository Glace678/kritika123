// D3D9 effect for externally bound adjacent views. Standalone preview, no native pass replacements.
texture LightA, LightB;
sampler2D leftSDF=sampler_state {
    Texture=<LightA>;AddressU=CLAMP;AddressV=CLAMP;MinFilter=LINEAR;MagFilter=LINEAR;MipFilter=LINEAR;
};
sampler2D rightSDF=sampler_state {
    Texture=<LightB>;AddressU=CLAMP;AddressV=CLAMP;MinFilter=LINEAR;MagFilter=LINEAR;MipFilter=LINEAR;
};
float DirectionFraction=0;
float EdgeGain=26.0;
float3 Shade=float3(.57,.255,.29);
float3 Key=float3(1,.753,.59);
float4 FacePS(float2 uv:TEXCOORD0):COLOR0 {
    float sdf=lerp(tex2D(leftSDF,uv).r,tex2D(rightSDF,uv).r,saturate(DirectionFraction));
    float band=saturate((sdf-.5)*EdgeGain+.5);
    return float4(lerp(Shade,Key,band*band*(3-2*band)),1);
}
technique HD {pass Face { PixelShader=compile ps_3_0 FacePS(); }}
technique Eco {pass Face { PixelShader=compile ps_2_0 FacePS(); }}
