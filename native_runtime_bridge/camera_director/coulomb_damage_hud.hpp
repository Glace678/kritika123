// 【模块职责】用黄金螺线、截断库仑斥力和锚点回复力组织屏幕标签，并在必要时投影到有间距的可行格。
// 【上游入口与下游输出】kpu_hud_relax 接收活跃框的稳定序号、锚点和寿命，返回分离后中心、缩放与配色。
// 【线程模型与不变量】一个视口一次提交；局部固定数组，均衡施力，坐标原子提交，不靠删除或缩小字体降低重叠。
// 【安全修改指南（供人类与轻量 AI 阅读）】极小屏的保守格可能无解，交由上层换行或错峰，失败不能标作排版成功。
#pragma once
#include "../../engine_physics_next/zenith_bridge.h"
#include "golden_direction.hpp"
#include "caption_grid.hpp"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>

namespace zenith::overlay
{
inline double labelScale(const KpuHudLabel &label)
{
    if (!(label.style & 16))
    {
        return 1.;
    }
    if (label.age == 0.)
    {
        return 1.55;
    }
    return 1. + .55 * std::exp(-14. * label.age) * std::cos(28. * label.age);
}

inline void tint(KpuHudLabel &label)
{
    constexpr std::uint32_t top[]{0xFFFFFFFFu, 0xFFF79CFFu, 0xE5FFFFFFu, 0xF9E8FFFFu, 0xD8ABFFFFu};
    constexpr std::uint32_t bottom[]{0xEFF1F6FFu, 0xFF4025FFu, 0x4CD9FFFFu, 0xA160FFFFu, 0x582CA1FFu};
    const auto kind = label.style & 7;
    const bool special = (label.style & 16) != 0;
    label.top = top[kind];
    label.bottom = bottom[kind];
    label.outline = special ? 0xFFC44FFFu : 0x25172AFFu;
}

struct Glyph
{
    Point at;
    Point half;
    Point force;
    double scale;

    static bool validFields(const KpuHudLabel &label)
    {
        return label.serial && label.placed <= 1 && label.style < 32 && (label.style & 7) < 5
            && label.age >= 0 && label.age < label.lifetime && label.lifetime <= 600
            && label.size[0] >= 1 && label.size[1] >= 1 && label.size[0] <= 32768 && label.size[1] <= 32768;
    }

    bool prepare(const KpuHudLabel &label)
    {
        if (!validFields(label))
        {
            return false;
        }
        scale = labelScale(label);
        half = Point{label.size[0], label.size[1]} * (.5 * scale);
        constexpr double radial[] = {
            0.0, 1.0, 1.4142135623730951, 1.7320508075688772,
            2.0, 2.23606797749979, 2.449489742783178, 2.6457513110645907,
            2.8284271247461903, 3.0, 3.1622776601683795, 3.3166247903554,
        };
        const double radius = 2.4 * half.y * radial[label.serial % 12];
        const Point origin{label.anchor[0], label.anchor[1]};
        const auto direction = zenith::golden::direction(label.serial);
        const Point target = origin + Point{direction.x, direction.y} * radius;
        if (!label.placed)
        {
            at = target;
            force = {0., 0.};
            return target.norm2() <= 1.e12;
        }
        at = {label.center[0], label.center[1]};
        force = (target - at) * .18;
        return at.norm2() <= 1.e12 && target.norm2() <= 1.e12;
    }

    static bool validatesPlaced(const KpuHudLabel &label)
    {
        if (label.placed != 1 || !validFields(label))
        {
            return false;
        }
        const double scale = labelScale(label);
        const Point center{label.center[0], label.center[1]};
        if (label.scale != scale || !(center.norm2() <= 1.e12))
        {
            return false;
        }
        // Under this conservative anchor bound, even a maximum box and a direction
        // component of two give a target norm below 1e6. Borderline inputs still use
        // the original exact target check, not an approximation.
        if (std::abs(label.anchor[0]) <= 100000. && std::abs(label.anchor[1]) <= 100000. && scale <= 2.)
        {
            return true;
        }
        Glyph exact;
        return exact.prepare(label);
    }

    void confine(Point size, double maximum)
    {
        if (force.x != 0. || force.y != 0.)
        {
            const double square = force.norm2();
            if (square > maximum * maximum)
            {
                force = force * (maximum / std::sqrt(square));
            }
            at = at + force;
        }
        at.x = std::clamp(at.x, half.x, size.x - half.x);
        at.y = std::clamp(at.y, half.y, size.y - half.y);
    }

    bool intersects(const Glyph &other) const
    {
        return std::abs(at.x - other.at.x) < half.x + other.half.x
            && std::abs(at.y - other.at.y) < half.y + other.half.y;
    }
};

// One frame, one stable identity per label, both when positioning and when emitting sprites.
struct CaptionSerials
{
    std::array<std::uint32_t, 128> slots{};

    bool insert(std::uint32_t serial)
    {
        auto cell = (serial ^ (serial >> 7) ^ (serial >> 17)) % slots.size();
        while (slots[cell] && slots[cell] != serial)
        {
            cell = (cell + 1) % slots.size();
        }
        if (slots[cell] == serial)
        {
            return false;
        }
        slots[cell] = serial;
        return true;
    }
};

struct Layout
{
    Point viewport;
    int count;
    Point maximum{};
    bool denseCluster = false;
    Glyph glyphs[limit];

    bool prepare(const KpuHudLabel *labels)
    {
        CaptionSerials serials;
        const bool measureDensity = count >= 12;
        Point low{}, high{};
        double area = 0.;
        for (int i = 0; i < count; ++i)
        {
            auto &g = glyphs[i];
            if (!g.prepare(labels[i]) || !serials.insert(labels[i].serial))
            {
                return false;
            }
            maximum.x = std::max(maximum.x, 2 * g.half.x);
            maximum.y = std::max(maximum.y, 2 * g.half.y);
            if (measureDensity)
            {
                const Point bottom = g.at - g.half;
                const Point top = g.at + g.half;
                if (i == 0)
                {
                    low = bottom;
                    high = top;
                }
                else
                {
                    low.x = std::min(low.x, bottom.x);
                    low.y = std::min(low.y, bottom.y);
                    high.x = std::max(high.x, top.x);
                    high.y = std::max(high.y, top.y);
                }
                area += 4. * g.half.x * g.half.y;
            }
        }
        // 消除单独的密度遍历；面积仍按原字幕序累加，网格判定不变。
        denseCluster = measureDensity && area > .55 * (high.x - low.x) * (high.y - low.y);
        return true;
    }

    // 位移与力分列，保留逐对冲量和原序累加，不近似倒数或忽略远端序号。
    // Sparse pair math needs four scratch arrays. Keep them off dense-grid call frames.
#if defined(_MSC_VER)
    __declspec(noinline)
#elif defined(__GNUC__) || defined(__clang__)
    __attribute__((noinline))
#endif
    void compute(double radius2, double strength, double softness)
    {
        alignas(64) double x[limit];
        alignas(64) double y[limit];
        alignas(64) double fx[limit];
        alignas(64) double fy[limit];
        for (int i = 0; i < count; ++i)
        {
            x[i] = glyphs[i].at.x;
            y[i] = glyphs[i].at.y;
            fx[i] = glyphs[i].force.x;
            fy[i] = glyphs[i].force.y;
        }
        for (int i = 1; i < count; ++i)
        {
            double tx = fx[i];
            double ty = fy[i];
            for (int j = 0; j < i; ++j)
            {
                const double dx = x[i] - x[j];
                const double dy = y[i] - y[j];
                const double square = dx * dx + dy * dy;
                const double impact = square < radius2 ? strength : 0.;
                const double coeff = impact / (square + softness);
                tx += dx * coeff;
                ty += dy * coeff;
                fx[j] -= dx * coeff;
                fy[j] -= dy * coeff;
            }
            fx[i] = tx;
            fy[i] = ty;
        }
        for (int i = 0; i < count; ++i)
        {
            glyphs[i].force = {fx[i], fy[i]};
        }
    }

    bool overlaps() const
    {
        for (int i = 1; i < count; ++i)
        {
            for (int j = 0; j < i; ++j)
            {
                if (glyphs[i].intersects(glyphs[j]))
                {
                    return true;
                }
            }
        }
        return false;
    }

    void project(Slots &slots)
    {
        for (int i = 0; i < count; ++i) {
            slots.project(glyphs[i].at, glyphs[i].half);
        }
    }

    bool adjust()
    {
        if (maximum.x > viewport.x || maximum.y > viewport.y)
        {
            return false;
        }
        Slots slots;
        const bool grid = denseCluster && slots.setup(viewport, maximum, count);
        if (!grid) {
            const double radius = std::max(maximum.x, maximum.y) * 2.5;
            const double size = maximum.y * maximum.y;
            compute(radius * radius, .36 * size, .04 * size);
        }
        for (int i = 0; i < count; ++i) {
            glyphs[i].confine(viewport, maximum.x);
        }
        if (grid) {
            project(slots);
            return true;
        }
        if (overlaps())
        {
            if (!denseCluster && slots.setup(viewport, maximum, count))
            {
                project(slots);
                return true;
            }
            if (!slots.setupInnerGutters(viewport, maximum, count))
            {
                return false;
            }
            for (int i = 0; i < count; ++i)
            {
                slots.centerInTightSeat(glyphs[i].at, glyphs[i].half, viewport);
            }
        }
        return true;
    }

    void commit(KpuHudLabel *labels)
    {
        for (int i = 0; i < count; ++i)
        {
            auto &label = labels[i];
            label.center[0] = glyphs[i].at.x;
            label.center[1] = glyphs[i].at.y;
            label.scale = glyphs[i].scale;
            tint(label);
            label.placed = 1;
        }
    }
};
} // namespace zenith::overlay
