// 【模块职责】用同一翻译单元分别按 C11、C++20 和 Win32 C11 检查物理桥布局及默认调用约定。
// 【上游入口与下游输出】独立调用 v1 注册器和可选足底接口；报告实际布局与完整事务状态。
// 【线程模型与不变量】仅维护单步局部水层；失败不消费结果。PE32 只静态核验，不运行目标系统。
// 【安全修改指南（供人类与轻量 AI 阅读）】不得强制结构打包掩盖布局错误；同时核字节数与成员偏移。
#include "zenith_bridge.h"
#include <assert.h>
#include <math.h>
#include <stddef.h>
#include <stdio.h>

static_assert(sizeof(KpuWaterCell) == 32, "cell size");
static_assert(sizeof(KpuFootPath) == 64, "path size");
static_assert(offsetof(KpuFootPath, finish) == 24, "path finish");
static_assert(offsetof(KpuFootPath, mass) == 56, "path mass");
static_assert(sizeof(KpuFootExchange) == 152, "exchange size");
static_assert(offsetof(KpuFootExchange, water_impulse) == 16, "fluid ledger");
static_assert(offsetof(KpuFootExchange, body_impulse) == 32, "body ledger");
static_assert(offsetof(KpuFootExchange, radial_work) == 64, "external work");
static_assert(offsetof(KpuFootExchange, probe) == 72, "probe");
static_assert(offsetof(KpuFootExchange, normal) == 96, "normal");
static_assert(offsetof(KpuFootExchange, depth) == 120, "local height");
static_assert(offsetof(KpuFootExchange, contacts) == 144, "contacts");

int main(void)
{
    KpuWaterCell grid[4];
    KpuWaterCell scratch[4];
    KpuFootExchange result;
    const KpuFootPath track = {{.5, -.06, .5}, {.55, -.06, .5}, .07, 4.};
    const uint8_t available[] = {1, 1, 1, 1};
    const KpuWaterCell initial = {.2, 0., 0., -.2};
    const KpuPhysicsV1 *table = kpu_register_v1(1, sizeof(KpuPhysicsV1));
    if (!table || table->water != kpu_water_step)
    {
        return 1;
    }
    for (int i = 0; i < 4; ++i)
    {
        grid[i] = initial;
    }
    const int status = kpu_water_stride(grid, 2, 2, 1., 1. / 120., scratch, 4, available, &track, 1,
                                        &result, sizeof(result));
    if (status != 1)
    {
        return 2;
    }
    if (result.contacts != 1 || result.spray != 1 || !(result.water_impulse[0] > 0.))
    {
        return 3;
    }
    if (!(fabs(result.water_impulse[0] + result.body_impulse[0]) < 1.e-12 && grid[0].hu > 0.))
    {
        return 4;
    }
    printf("{\"path\":%u,\"exchange\":%u,\"table\":%u,\"contacts\":%u}\n",
           (unsigned)sizeof(track), (unsigned)sizeof(result),
           (unsigned)sizeof(*table), (unsigned)result.contacts);
    return 0;
}
