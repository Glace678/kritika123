// 【模块职责】定义物理桥的 C 语言数据和链接约定，默认 C 调用约定 cdecl。
// 【上游入口与下游输出】客户端调用者包含本头；不跨模块传递对象所有权。
// 【线程模型与不变量】每份可写状态只允许一个调用线程；调用后不保存外部指针。
// 【安全修改指南（供人类与轻量 AI 阅读）】改接口须核对 C11、C++20 和 Python ctypes 的尺寸与顺序。
#pragma once
#include <stdint.h>

// 深度 h [m]、两个水平深度通量 hu/hv [m²/s] 与绝对河床标高 bed [m]。
typedef struct KpuWaterCell
{
    double h;
    double hu;
    double hv;
    double bed;
} KpuWaterCell;

typedef struct KpuPhysicsV1
{
    uint32_t abi;
    uint32_t bytes;
    int (*contact)(const double *, double, double, double *);
    int (*rotate)(double *, const double *, double);
    int (*water)(KpuWaterCell *, uint32_t, uint32_t, double, double, KpuWaterCell *, uint32_t);
} KpuPhysicsV1;

#ifdef __cplusplus
extern "C"
{
#include "zenith_exports.h"
}
#else
#include "zenith_exports.h"
#endif
