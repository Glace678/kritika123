// Review-only SM3 preview: does not replace an original effect or change a game sampler by itself.
float4x4 PreviewWvp : register(c0);
struct VertexInput { float4 position:POSITION0; float3 normal:NORMAL0; };
struct VertexOutput { float4 position:POSITION0; float3 normal:TEXCOORD0; };
float3 SafeUnit(float3 n) { return n * rsqrt(max(dot(n,n),1e-8)); }
VertexOutput PreviewVS(VertexInput v) {
    VertexOutput o; o.position=mul(v.position,PreviewWvp); o.normal=SafeUnit(v.normal); return o;
}
float3 SoftKnee(float3 color,float threshold,float knee) {
    float light=max(color.r,max(color.g,color.b));
    float soft=clamp(light-threshold+knee,0.0,2.0*knee);
    soft=soft*soft/max(4.0*knee,1e-5);
    return color*(max(soft,light-threshold)/max(light,1e-5));
}
float4 PreviewPS(VertexOutput value):COLOR0 {
    float rim=saturate(1.0-abs(SafeUnit(value.normal).z));
    return float4(SoftKnee(float3(rim,rim,rim),0.65,0.15),1.0);
}
