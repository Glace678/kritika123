/* 【模块职责】生成覆盖整个渲染区域的三角形，不引入顶点文件。
 * 【上游入口与下游输出】读取系统顶点索引；输出供实际 KTSSR 片元使用的裁剪坐标。
 * 【线程模型与不变量】无共享数据；三个顶点完全覆盖浮点靶图。
 * 【安全修改指南】不应对这一路径添加颜色、运动、纹理坐标或其他参考算法。
 */
float4 Fullscreen(uint id: SV_VertexID): SV_Position {
    float2 p = float2(float((id << 1) & 2), float(id & 2));
    return float4(p * 2.0 - 1.0, 0.0, 1.0);
}
