// 【模块职责】对主角自身材质做屏幕空间 8×8 秩阈值消隐，保留其它对象的着色路径。
// 【上游入口与下游输出】原场景传入像素位置、材质颜色和相机臂长；秩纹理由 kpu_camera_noise 初始化。
// 【线程模型与不变量】静态单通道 R8_UNORM 存储字节 0 至 63，逐像素读取无插值；不改变前景物体。
// 【安全修改指南（供人类与轻量 AI 阅读）】检查 .42、1.15 米两端以及每个中间覆盖率，不得绑定在整个场景后处理。
Texture2D<float> SelfFadeRanks : register(t0);
cbuffer CameraFade : register(b0)
{
    float ArmLength;
};

float4 SelfFade(float4 pixel : SV_POSITION, float4 color : COLOR0) : SV_TARGET
{
    int2 address = int2(pixel.xy) & 7;
    float rank = round(SelfFadeRanks.Load(int3(address, 0)) * 255.0);
    float opacity = smoothstep(.42, 1.15, ArmLength);
    clip(64.0 * opacity - (rank + .5));
    return color;
}
