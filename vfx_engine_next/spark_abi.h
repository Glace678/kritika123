// 【模块职责】约定可选离线旋度场和真实高度格碰撞的 C 调用格式，兼容 Python 数组。
// 【上游入口与下游输出】输入米制 XYZ（三轴为横向、纵深、向上）、米每秒及秒，输出运动段和接触记录。
// 【线程模型与不变量】无共享状态、无堆分配。输出只用作工作区；出错时禁止采用其中的部分结果。
// 【安全修改指南（供人类与轻量 AI 阅读）】工作区不得重叠；改动步长或布局后重跑 C 兼容性及碰撞对照。
#pragma once
#include <stdint.h>

typedef struct ZSparkGround
{
    const float *heights;
    uint32_t columns;
    uint32_t rows;
    double dx;
    double depth;
} ZSparkGround;

// 每个位置和速度各为 3 个 double；成功返回 1，参数不合法时为 0。
typedef int ZSparkFlow(const double *xyz, double *velocity, uint32_t count,
                                    uint32_t seed, double seconds);

// 一行输入 7 个 double：位置、速度、秒数。一行输出 12 个：位置、速度、最后一段起点、碰撞数、面数、修正。
// 一行事件 14 个：输入行号、步内时刻（秒）、位置、法线、入射速度、出射速度。
// 返回事件条数。-1 输入非法；-2 越界或初始穿地；-3 几何不可靠；-4 超过接触或事件容量。
typedef int ZSparkStep(const ZSparkGround *ground, const double *states, uint32_t count,
                                    double *out, double *events, uint32_t eventCapacity);

// C 默认调用约定。32 位构建固定 -mno-rtd，使用 .def 文件只输出这两个符号。
#ifdef __cplusplus
extern "C"
{
    extern ZSparkFlow zen_spark_flow;
    extern ZSparkStep zen_spark_step;
}
#else
extern ZSparkFlow zen_spark_flow;
extern ZSparkStep zen_spark_step;
#endif
