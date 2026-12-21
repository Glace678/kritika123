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

bool inside(int2 p) {return all(p>=0) && p.x<int(width) && p.y<int(height);}
int3 address(uint linearId) {return int3(linearId%width,linearId/width,0);}
uint raysAt(uint k) {return 4u<<(2u*k);}
uint stepAt(uint k) {return 2u<<k;}
uint2 shapeAt(uint k) {return uint2(width,height)/stepAt(k);}
float2 centerAt(int2 q,uint k) {return (float2(q)+.5)*stepAt(k);}
uint intervalId(int2 q,uint ray,uint k) {
    return (uint(q.y)*shapeAt(k).x+uint(q.x))*raysAt(k)+ray;
}
float3 neighboringAir(int2 p) {
    float3 result=0.;float mass=0.;
    int2 d[4]={int2(1,0),int2(-1,0),int2(0,-1),int2(0,1)};
    for(int i=0;i<4;i++){
        int2 q=p+d[i];
        if(inside(q) && EmissionCoverage.Load(int3(q,0)).a<.5){
            result+=DirectIrradiance.Load(int3(q,0)).rgb;mass+=1.;
        }
    }
    return result/max(1.,mass);
}
float3 atSurface(int2 p,float3 emission) {
    if(bounce==0){return emission;}
    return emission+Reflectance.Load(int3(p,0)).rgb*neighboringAir(p);
}
// 半开网格区间。边界之外是本场明确的黑色环境，不从外侧带回光或读越界。
float4 interval(float2 origin,float2 direction,float start,float stop,bool shade) {
    const float eps=.0002;
    float span=stop-start;
    if(span<=eps){return float4(0,0,0,1);}
    float2 at=origin+direction*(start+eps);
    int2 p=int2(floor(at));
    int2 stepDir=int2(direction.x>=0.?1:-1,direction.y>=0.?1:-1);
    float2 inv=1./max(abs(direction),float2(.000001,.000001));
    float2 next=(float2(p)+float2(stepDir.x>0?1:0,stepDir.y>0?1:0)-at)*float2(stepDir)*inv;
    float3 light=0.;float t=1.;float travel=eps;
    for(uint i=0;i<96u && travel<span;i++){
        if(!inside(p)){return float4(light,0);}
        float4 cellMaterial=EmissionCoverage.Load(int3(p,0));
        if(cellMaterial.a>0.){
            if(shade){light+=t*cellMaterial.a*atSurface(p,cellMaterial.rgb);}
            t*=1.-cellMaterial.a;
            if(t<.00001){return float4(light,0);}
        }
        if(abs(next.x-next.y)<.00002){travel=eps+next.x;next+=inv;p+=stepDir;}
        else if(next.x<next.y){travel=eps+next.x;next.x+=inv.x;p.x+=stepDir.x;}
        else {travel=eps+next.y;next.y+=inv.y;p.y+=stepDir.y;}
    }
    return float4(light,t);
}
float visibility(float2 p,float2 q) {
    float2 d=q-p;float r=length(d);
    if(r<.001){return 1.;}
    return interval(p,d/r,0.,r,false).a;
}
float4 farRay(int2 probe,uint ray,uint k) {
    return FarIntervals.Load(address(intervalId(probe,ray,k)));
}
float2 angularDirection(uint ray,uint k){
    float angle=(float(ray)+.5)*(6.283185307179586/float(raysAt(k)));
    return float2(cos(angle),sin(angle));
}
float4 finerDirections(float2 fineCenter,int2 probe,uint direction,uint k) {
    float4 sum=0.;float boundary=2.*((1u<<k)-1u);
    float2 join=fineCenter+angularDirection(direction,k-1u)*boundary;
    for(uint child=0;child<4;child++){
        uint sub=direction*4+child;
        float2 exitPoint=centerAt(probe,k)+angularDirection(sub,k)*boundary;
        float connect=visibility(join,exitPoint);
        if(connect>0.){sum+=connect*farRay(probe,sub,k);}
    }
    return sum*.25;
}
float4 surrounding(float2 position,uint direction,uint k,bool angular) {
    float2 grid=position/stepAt(k)-.5,weight=frac(grid);
    int2 lower=int2(floor(grid));float4 sum=0.;float total=0.;
    for(int iy=0;iy<2;iy++){
        for(int ix=0;ix<2;ix++){
            int2 probe=clamp(lower+int2(ix,iy),int2(0,0),int2(shapeAt(k))-1);
            float w=(ix==0?1.-weight.x:weight.x)*(iy==0?1.-weight.y:weight.y);
            w*=visibility(position,centerAt(probe,k));
            if(w>0.){
                float4 ray=farRay(probe,direction,k);
                if(angular){ray=finerDirections(position,probe,direction,k);}
                sum+=w*ray;total+=w;
            }
        }
    }
    if(total==0.){return 0.;}
    return sum/total;
}
float4 RadianceCascade(float4 fragment:SV_Position):SV_Target0 {
    uint2 pixel=uint2(fragment.xy);
    uint id=pixel.y*width+pixel.x, rays=raysAt(level);
    uint probe=id/rays,ray=id%rays;
    uint2 dims=shapeAt(level);if(probe>=dims.x*dims.y){return 0;}
    int2 q=int2(probe%dims.x,probe/dims.x);float2 center=centerAt(q,level);
    float angle=(float(ray)+.5)*(6.283185307179586/float(rays));
    float2 direction=float2(cos(angle),sin(angle));
    float from=2.*((1u<<level)-1u), to=2.*((1u<<(level+1u))-1u);
    float4 nearField=interval(center,direction,from,to,true);
    if(level+1u>=levels || nearField.a<=0.){return nearField;}
    float4 farField=surrounding(center,ray,level+1u,true);
    return float4(nearField.rgb+nearField.a*farField.rgb,nearField.a*farField.a);
}
float4 RadianceCollapse(float4 fragment:SV_Position):SV_Target0 {
    uint2 xy=uint2(fragment.xy);float2 center=float2(xy)+.5;float3 sum=0.;
    if(EmissionCoverage.Load(int3(xy,0)).a>=.999){
        return float4(atSurface(int2(xy),EmissionCoverage.Load(int3(xy,0)).rgb),1);
    }
    for(uint i=0;i<4;i++){sum+=surrounding(center,i,0u,false).rgb;}
    return float4(sum*.25,1);
}
