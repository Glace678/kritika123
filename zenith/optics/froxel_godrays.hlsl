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

uint flatIndex(uint2 p) {return p.y*atlasWidth+p.x;}
int3 address(uint index) {return int3(index%atlasWidth,index/atlasWidth,0);}
uint flatCell(uint2 xy,uint z) {return (z*tileY+xy.y)*tileX+xy.x;}
float3 viewRay(float2 uv) {
    float2 p=(uv*2.0-1.0)*float2(0.6*visibleWidth/visibleHeight,0.6);
    return float3(p,1.0);
}
float sliceBoundary(uint z) {
    return nearZ*exp2(log2(farZ/nearZ)*float(z)/float(slices));
}
float phaseMix(float cosine,float rawG) {
    const float inv4Pi=0.07957747154594767;
    float g=clamp(rawG,-.95,.95);
    float denom=max(.000001,1.0+g*g-2.0*g*cosine);
    float mie=(1.0-g*g)*rsqrt(denom)/denom;
    float rayleigh=.75*(1.0+cosine*cosine);
    return inv4Pi*lerp(rayleigh,mie,.78);
}
float4 FroxelInject(float4 fragment:SV_Position):SV_Target0 {
    uint id=flatIndex(uint2(fragment.xy));
    if(id>=tileX*tileY*slices){return 0;}
    uint2 cell=uint2(id%tileX,(id/tileX)%tileY);
    float3 view=normalize(viewRay((float2(cell)+.5)/float2(tileX,tileY)));
    int3 at=address(id);
    float4 medium=Field0.Load(at), light=Field1.Load(at), incoming=Field2.Load(at);
    float cosine=clamp(dot(-view,incoming.xyz),-1.,1.);
    float3 source=medium.rgb*light.rgb*saturate(light.a)*phaseMix(cosine,incoming.a);
    return float4(source,max(0.,medium.a));
}
float3 integrateCell(float4 coeff,float meters,float transmission,out float nextT) {
    float tau=max(0.,coeff.a*meters);
    float stay=exp(-tau);
    float path=meters;
    if(tau>.0001){path=(1.0-stay)/coeff.a;}
    else {path=meters*(1.-.5*tau+tau*tau/6.);}
    nextT=transmission*stay;
    return transmission*coeff.rgb*path;
}
float4 FroxelResolve(float4 fragment:SV_Position):SV_Target0 {
    uint pixel=flatIndex(uint2(fragment.xy));
    if(pixel>=visibleWidth*visibleHeight){return 0;}
    uint2 xy=uint2(pixel%visibleWidth,pixel/visibleWidth);
    float2 uv=(float2(xy)+.5)/float2(visibleWidth,visibleHeight);
    uint2 tile=min(uint2(uv*float2(tileX,tileY)),uint2(tileX-1,tileY-1));
    float4 background=Field1.Load(address(pixel));
    float limit=clamp(background.a,nearZ,farZ);
    float rayScale=length(viewRay(uv)),transmission=1.,z0=nearZ;
    float3 radiance=0;
    for(uint k=0;k<slices;k++){
        float z1=sliceBoundary(k+1);
        float meters=max(0.,min(limit,z1)-z0)*rayScale;
        if(meters<=0.){break;}
        float nextT;
        radiance+=integrateCell(Field0.Load(address(flatCell(tile,k))),meters,transmission,nextT);
        transmission=nextT;
        z0=z1;
    }
    return float4(radiance+transmission*background.rgb,transmission);
}
