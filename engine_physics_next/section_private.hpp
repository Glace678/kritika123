// 【模块职责】共享闭合网格、边邻接和半边方向检查。
// 【上游入口与下游输出】剖面内部实现读取顶点与三角面；不新增公开结构字段。
// 【线程模型与不变量】视图的内存仍由产生切面的对象持有。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改朝向后同时跑第一版和第二版网格测试。
// v1/v2 共用所有权和有向半边检查，不把策略位加入公开调用布局。
#pragma once
#include "zenith_bridge.h"
namespace kzs_impl {
int closed(const KpuSurfaceVertex *, uint32_t, const KpuSurfaceFace *, uint32_t,
           const double *, KpuSlice **, bool consistent_section);
}
