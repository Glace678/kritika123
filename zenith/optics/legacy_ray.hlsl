/* 【模块职责】提供旧 HLSL 渲染档可调用的逐像素中心射线入口及显式寄存器输入。
 * 【上游入口与下游输出】供具备 FXC 的实机调用；没有借 DXC 编译来冒充 SM2/SM3。
 * 【线程模型与不变量】只读染色输入、不获取或替换原生资源，输出值可与正式数学参考对照。
 * 【安全修改指南（供人类与轻量 AI 阅读）】需要 Windows FXC 的真实 exit 和汇编预算，不估充指令数。
 */

#define ZENITH_OPTICS_LEGACY_SM23 1
#include "optics_math.hlsl"

float4 OldClip(float4 center : TEXCOORD0, float4 history : TEXCOORD1,
               float4 extent : TEXCOORD2) : COLOR0 {
    return centerRay(center.xyz, history.xyz, extent.xyz);
}
