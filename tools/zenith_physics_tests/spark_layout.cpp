// 【模块职责】以 C11 调用两个独立入口，核对地形跨语言布局、平面碰撞和旋度返回值。
// 【上游入口与下游输出】Linux 链接实测；i686 目标只核对未解析函数名，不能据此认定原机已通过。
// 【线程模型与不变量】所有缓冲区分离，先核入口返回状态再读取结果，确保时间与能量均有效。
// 【安全修改指南（供人类与轻量 AI 阅读）】坐标上轴为 Z；给定水平面只改变法向速度的符号和幅值。
#include "spark_abi.h"
#ifdef __cplusplus
#include "spark_wide.hpp"
#endif
#include <stddef.h>
#include <stdio.h>
#include <math.h>

int main(void)
{
    float flat[4] = {0};
    const ZSparkGround field = {flat, 2, 2, 1., 1.};
    const double start[7] = {.4, .6, .01, 0., 0., -1., .02};
    double result[12];
    double events[14];
    double velocity[3];
    if (zen_spark_step(&field, start, 1, result, events, 1) != 1)
    {
        return 1;
    }
    if (fabs(events[1] - .01) > 1.e-13 || fabs(result[5] - .48) > 1.e-13)
    {
        return 2;
    }
    if (!zen_spark_flow(start, velocity, 1, 613, 0.) || !isfinite(velocity[0] + velocity[1] + velocity[2]))
    {
        return 3;
    }
    unsigned width = 1;
#ifdef __cplusplus
    using namespace zenith::sparks;
    for (unsigned mask = 0; mask < 16; ++mask)
    {
        const unsigned expected = mask == 15 ? 8 : 1;
        if (admitted(mask & 1, mask & 2, mask & 4, mask & 8) != expected)
        {
            return 4;
        }
    }
    width = flowWidth();
#endif
    printf("{\"size\":%zu,\"depth\":%zu,\"speed\":%.17g,\"width\":%u}\n",
           sizeof(ZSparkGround), offsetof(ZSparkGround, depth), result[5], width);
    return 0;
}
