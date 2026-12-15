// 【模块职责】二维浅水有限体积推进、干湿岸线保正和供外部调用者使用的输入验证。
// 【上游入口与下游输出】房间 Water 和 kpu_water_step 共享 advance，输出守恒水深与双向动量。
// 【线程模型与不变量】由行列分裂顺序串行推进；同一界面两侧共享限制后的通量，边界不漏水。
// 【安全修改指南（供人类与轻量 AI 阅读）】改动后复跑 tools/zenith_physics_tests/verify.py 的静止及运动水体复核。
#pragma once
#include "water_flux.hpp"
#include "water_wide.hpp"
#include <array>
#include <limits>

namespace zenith::water
{
constexpr unsigned maxSize = 256;

inline unsigned denseLanes()
{
#ifdef ZENITH_WATER_X86
    if (__builtin_cpu_supports("avx512f") && __builtin_cpu_supports("avx512dq"))
    {
        return 8;
    }
#endif
    return 1;
}

struct Row
{
    std::array<KpuWaterCell, maxSize> cells;
    std::array<Flux, maxSize + 1> faces;
    std::array<double, maxSize> pressure;
    std::array<double, maxSize> fraction;

    // 闭岸镜像只反转法向速度；闭岸质量通量严格为零。
    static Side mirror(Side side)
    {
        side.velocity = -side.velocity;
        return side;
    }

    void reconstruct(int count, double lambda)
    {
        Side last{};
        for (int index = 0; index < count; ++index)
        {
            const int low = std::max(0, index - 1);
            const int high = std::min(count - 1, index + 1);
            const auto pair = predict(cells[low], cells[index], cells[high], lambda);
            if (index == 0)
            {
                last = mirror(pair.low);
            }
            faces[index] = riemann(last, pair.low);
            pressure[index] = pair.pressureSlope;
            last = pair.high;
        }
        faces[count] = riemann(last, mirror(last));
        faces[0].mass = 0;
        faces[count].mass = 0;
    }

    // 以每个供水单元能提供的时间份额限制两侧流出。不能在更新后靠裁负水深无中生水。
    void limitOutflow(int count, double lambda)
    {
        constexpr double roundoff = 1 - 8 * std::numeric_limits<double>::epsilon();
        for (int index = 0; index < count; ++index)
        {
            const double incoming = std::min(0., faces[index].mass);
            const double outgoing = std::max(0., faces[index + 1].mass);
            const double drain = lambda * (outgoing - incoming);
            const double depth = cells[index].h;
            fraction[index] = drain > 0 && drain >= depth * roundoff ? depth * roundoff / drain : 1;
        }
        for (int index = 1; index < count; ++index)
        {
            auto &flux = faces[index];
            const double scale = fraction[flux.mass > 0 ? index - 1 : index];
            flux.mass *= scale;
            flux.normal *= scale;
            flux.lateral *= scale;
        }
    }

    // F* 的压力项减去共享床面压力，再施加单元内部压力/床面差。这一符号次序保证恒水面平衡。
    bool advance(KpuWaterCell *start, int count, int stride, double lambda)
    {
        for (int index = 0; index < count; ++index)
        {
            cells[index] = start[index * stride];
            if (stride != 1)
            {
                std::swap(cells[index].hu, cells[index].hv);
            }
        }
        reconstruct(count, lambda);
        limitOutflow(count, lambda);
        for (int index = 0; index < count; ++index)
        {
            const auto &low = faces[index];
            const auto &high = faces[index + 1];
            auto updated = cells[index];
            const double left = low.normal - low.rightPressure;
            const double right = high.normal - high.leftPressure;
            updated.h += lambda * (low.mass - high.mass);
            updated.hu += lambda * (left - right - pressure[index]);
            updated.hv += lambda * (low.lateral - high.lateral);
            if (updated.h < 0 || !std::isfinite(updated.h + updated.hu + updated.hv))
            {
                return false;
            }
            if (updated.h <= dryDepth)
            {
                updated.hu = 0;
                updated.hv = 0;
            }
            if (stride != 1)
            {
                std::swap(updated.hu, updated.hv);
            }
            start[index * stride] = updated;
        }
        return true;
    }
};

// CFL 限速由当地重力波速和水流速度 [m/s] 决定，禁止跳过过快流场直接使用显示帧间隔。
inline double maxWave(const KpuWaterCell *grid, int count)
{
#ifdef ZENITH_WATER_X86
    if (count % 8 == 0 && denseLanes() == 8)
    {
        return wide::maxWave(grid, count);
    }
#endif
    double peak = 0;
    for (int index = 0; index < count; ++index)
    {
        const auto &cell = grid[index];
        const double flux = std::max(std::abs(cell.hu), std::abs(cell.hv));
        if (!(cell.h >= 0 && cell.h <= 1.e6 && std::abs(cell.bed) <= 1.e6))
        {
            return -1;
        }
        if (!std::isfinite(cell.hu) || !std::isfinite(cell.hv) || (cell.h == 0 && flux > 0))
        {
            return -1;
        }
        const double flow = cell.h > dryDepth ? flux / cell.h : 0;
        peak = std::max(peak, flow + std::sqrt(gravity * cell.h));
    }
    return peak;
}

// 掩码缺口代表没有用户地形证据的边界。将有效区段分开镜像，禁止跨空洞产生水流。
inline bool maskedRow(Row &row, KpuWaterCell *data, const uint8_t *mask, int count, int stride, double lambda)
{
    int cursor = 0;
    while (cursor < count)
    {
        while (cursor < count && !mask[cursor * stride])
        {
            ++cursor;
        }
        const int start = cursor;
        while (cursor < count && mask[cursor * stride])
        {
            ++cursor;
        }
        if (cursor > start && !row.advance(data + start * stride, cursor - start, stride, lambda))
        {
            return false;
        }
    }
    return true;
}

inline bool sweep(Row &row, KpuWaterCell *grid, int width, int height, double lambda, bool horizontal,
                  const uint8_t *mask)
{
    const int lines = horizontal ? height : width;
#ifdef ZENITH_WATER_X86
    if (!mask && lines % 8 == 0 && denseLanes() == 8)
    {
        return wide::sweep(grid, width, height, lambda, horizontal);
    }
#endif
    const int count = horizontal ? width : height;
    const int stride = horizontal ? 1 : width;
    for (int line = 0; line < lines; ++line)
    {
        const int offset = horizontal ? line * width : line;
        if (mask)
        {
            if (!maskedRow(row, grid + offset, mask + offset, count, stride, lambda))
            {
                return false;
            }
        }
        else if (!row.advance(grid + offset, count, stride, lambda))
        {
            return false;
        }
    }
    return true;
}

// Strang 对称分裂：x 半步、z 全步、x 半步。spacing 为正方形网格边长 [m]。
inline bool advance(KpuWaterCell *grid, int width, int height, double spacing, double seconds,
                    const uint8_t *mask = nullptr)
{
    if (!grid || width < 2 || height < 2 || width > int(maxSize) || height > int(maxSize))
    {
        return false;
    }
    if (!(spacing >= 1.e-5 && spacing <= 1.e6 && seconds > 0 && seconds <= 1))
    {
        return false;
    }
    Row row;
    double remaining = seconds;
    for (int iteration = 0; iteration < 256 && remaining > 0; ++iteration)
    {
        const double wave = maxWave(grid, width * height);
        if (!(wave >= 0 && wave <= 1.e5))
        {
            return false;
        }
        const double step = wave > 0 ? std::min(remaining, .65 * spacing / wave) : remaining;
        const double lambda = step / spacing;
        if (!sweep(row, grid, width, height, .5 * lambda, true, mask))
        {
            return false;
        }
        if (!sweep(row, grid, width, height, lambda, false, mask))
        {
            return false;
        }
        if (!sweep(row, grid, width, height, .5 * lambda, true, mask))
        {
            return false;
        }
        remaining -= step;
    }
    return remaining == 0;
}
} // namespace zenith::water
