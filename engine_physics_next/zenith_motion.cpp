// 【模块职责】为本地显示宿主暴露姿态惯性化、连续时间弹簧与等弧长丝带桥接函数。
// 【上游入口与下游输出】调用者显式给出状态、时间和容量，成功后写回独立缓冲。
// 【线程模型与不变量】无共享帧缓存；失败时不回写半条路径或部分通道，调用前后不保存宿主指针。
// 【安全修改指南（供人类与轻量 AI 阅读）】改单位、数组顺序或容量后须重跑 motion_check 和显示管线回归。
#include "zenith_bridge.h"
#include "../zenith/physics/motion_math.hpp"
#include "../zenith/physics/ribbon.hpp"
#include <new>

extern "C" int kpu_blend(double initial, double velocity, double window, double elapsed, double *out4)
{
    zenith::motion::Blend result{};
    if (!out4 || !zenith::motion::blend(initial, velocity, window, elapsed, result))
    {
        return 0;
    }
    out4[0] = result.value;
    out4[1] = result.velocity;
    out4[2] = result.acceleration;
    out4[3] = result.effective;
    return 1;
}

extern "C" int kpu_camera_spring(double *state8, const double *kick4, double seconds, double *peak4)
{
    if (!state8 || !kick4 || !peak4 || !(seconds > 0 && seconds <= 1))
    {
        return 0;
    }
    const auto state = reinterpret_cast<uintptr_t>(state8);
    const auto peak = reinterpret_cast<uintptr_t>(peak4);
    if (state < peak ? peak - state < 8 * sizeof(double) : state - peak < 4 * sizeof(double))
    {
        return 0;
    }
    double copy[8];
    double extrema[4];
    std::copy_n(state8, 8, copy);
    zenith::motion::Spring spring(seconds);
    for (int i = 0; i < 4; ++i)
    {
        if (!(std::abs(copy[i]) <= 1.e6 && std::abs(copy[i + 4]) <= 1.e8 && std::abs(kick4[i]) <= 1.e8))
        {
            return 0;
        }
        extrema[i] = spring.advance(copy[i], copy[i + 4], kick4[i]);
    }
    std::copy_n(copy, 8, state8);
    std::copy_n(extrema, 4, peak4);
    return 1;
}

static int ribbon(const double *xyz, uint32_t count, const double *up, uint32_t rate, uint32_t intervals,
                  double half_width, KpuRibbonSample *samples, uint32_t capacity, uint32_t stride)
{
    if (!xyz || !up || !samples || count < 2 || count > 4096 || (rate != 240 && rate != 480))
    {
        return 0;
    }
    if (intervals < count - 1 || intervals > 65535 || capacity < intervals + 1)
    {
        return 0;
    }
    const auto preferred = zenith::motion::readPoint(up);
    if (!zenith::motion::reasonable(preferred) || !(half_width > 0 && half_width <= 100))
    {
        return 0;
    }
    try
    {
        zenith::motion::Ribbon curve;
        if (!curve.prepare(xyz, count) || !curve.build(preferred, intervals, rate, half_width, stride))
        {
            return 0;
        }
        std::copy(curve.samples.begin(), curve.samples.end(), samples);
        return 1;
    }
    catch (const std::bad_alloc &)
    {
        return 0;
    }
}

extern "C" int kpu_ribbon(const double *xyz, uint32_t count, const double *up, uint32_t rate, uint32_t intervals,
                          double half_width, KpuRibbonSample *samples, uint32_t capacity)
{
    return ribbon(xyz, count, up, rate, intervals, half_width, samples, capacity, 0);
}

extern "C" int kpu_ribbon_keys(const double *xyz, uint32_t count, const double *up, uint32_t rate,
                               uint32_t source_rate, double half_width, KpuRibbonSample *samples,
                               uint32_t capacity)
{
    if (source_rate < 1 || source_rate > 480 || rate % source_rate || count < 2 || count > 4096)
    {
        return 0;
    }
    if (rate != 240 && rate != 480)
    {
        return 0;
    }
    const uint32_t stride = rate / source_rate;
    return ribbon(xyz, count, up, rate, (count - 1) * stride, half_width, samples, capacity, stride);
}
