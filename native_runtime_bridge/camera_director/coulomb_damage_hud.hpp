// 【模块职责】用黄金螺线、截断库仑斥力和锚点回复力组织屏幕标签，并在必要时投影到有间距的可行格。
// 【上游入口与下游输出】kpu_hud_relax 接收活跃框的稳定序号、锚点和寿命，返回分离后中心、缩放与配色。
// 【线程模型与不变量】一个视口一次提交；局部固定数组，均衡施力，坐标原子提交，不靠删除或缩小字体降低重叠。
// 【安全修改指南（供人类与轻量 AI 阅读）】极小屏的保守格可能无解，交由上层换行或错峰，失败不能标作排版成功。
#pragma once
#include "../../engine_physics_next/zenith_bridge.h"
#include "golden_direction.hpp"
#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>

namespace zenith::overlay
{
using Bits = std::uint64_t;
constexpr int limit = 64;
struct Point
{
    double x;
    double y;

    Point operator+(Point other) const
    {
        return {x + other.x, y + other.y};
    }
    Point operator-(Point other) const
    {
        return {x - other.x, y - other.y};
    }
    Point operator*(double amount) const
    {
        return {x * amount, y * amount};
    }
    double norm2() const
    {
        return x * x + y * y;
    }
};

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

    bool prepare(const KpuHudLabel &label)
    {
        if (!label.serial || label.placed > 1 || label.style >= 32 || (label.style & 7) >= 5)
        {
            return false;
        }
        if (!(label.age >= 0 && label.age < label.lifetime && label.lifetime <= 600))
        {
            return false;
        }
        if (!(label.size[0] >= 1 && label.size[1] >= 1 && label.size[0] <= 32768 && label.size[1] <= 32768))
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
        at = label.placed ? Point{label.center[0], label.center[1]} : target;
        force = (target - at) * .18;
        return at.norm2() <= 1.e12 && target.norm2() <= 1.e12;
    }

    void confine(Point size, double maximum)
    {
        const double square = force.norm2();
        if (square > maximum * maximum)
        {
            force = force * (maximum / std::sqrt(square));
        }
        at = at + force;
        at.x = std::clamp(at.x, half.x, size.x - half.x);
        at.y = std::clamp(at.y, half.y, size.y - half.y);
    }

    bool intersects(const Glyph &other) const
    {
        return std::abs(at.x - other.at.x) < half.x + other.half.x
            && std::abs(at.y - other.at.y) < half.y + other.half.y;
    }
};

struct Nearest
{
    int column = -1;
    int row = -1;
    double squared = 1.e100;
};

struct Slots
{
    Point cell{};
    int cols = 0;
    int rows = 0;
    Bits open[limit]{};
    double columnCenter[limit];
    double rowCenter[limit];

    bool setup(Point view, Point maximum, int count)
    {
        // Adjacent seats need a gutter; one exactly fitting seat has no neighbour on this axis.
        cols = std::clamp(int(view.x / (maximum.x + 1.)), 1, limit);
        rows = std::clamp(int(view.y / (maximum.y + 1.)), 1, limit);
        if (rows * cols < count)
        {
            return false;
        }
        cell = {view.x / cols, view.y / rows};
        const Bits available = cols == limit ? ~Bits{} : (Bits{1} << cols) - 1;
        std::fill_n(open, rows, available);
        for (int col = 0; col < cols; ++col) {
            columnCenter[col] = (col + .5) * cell.x;
        }
        for (int row = 0; row < rows; ++row) {
            rowCenter[row] = (row + .5) * cell.y;
        }
        return true;
    }

    void find(int row, int column, Point at, Nearest &choice) const
    {
        if (row < 0 || row >= rows || !open[row])
        {
            return;
        }
        const double dy = rowCenter[row] - at.y;
        if (dy * dy >= choice.squared)
        {
            return;
        }
        const double dy2 = dy * dy;
        const Bits available = open[row];
        if (available & (Bits{1} << column))
        {
            // Same row and containing column: left/right scans return this identical seat.
            consider(column, row, at.x, dy2, choice);
            return;
        }
        const Bits left = available << (63 - column);
        if (left)
        {
            consider(column - std::countl_zero(left), row, at.x, dy2, choice);
        }
        const Bits right = available >> column;
        if (right)
        {
            consider(column + std::countr_zero(right), row, at.x, dy2, choice);
        }
    }

    void consider(int column, int row, double x, double dy2, Nearest &choice) const
    {
        const double dx = columnCenter[column] - x;
        const double squared = dx * dx + dy2;
        if (squared < choice.squared)
        {
            choice = {column, row, squared};
        }
    }

    void project(Glyph &glyph)
    {
        const int row = std::min(int(glyph.at.y / cell.y), rows - 1);
        const int col = std::min(int(glyph.at.x / cell.x), cols - 1);
        const auto best = select(row, col, glyph.at);
        const double left = cell.x * best.column;
        const double top = cell.y * best.row;
        open[best.row] &= ~(Bits{1} << best.column);
        glyph.at.x = std::clamp(glyph.at.x, left + glyph.half.x, left + cell.x - glyph.half.x);
        glyph.at.y = std::clamp(glyph.at.y, top + glyph.half.y, top + cell.y - glyph.half.y);
    }

    Nearest select(int row, int col, Point at) const
    {
        if (open[row] & (Bits{1} << col))
        {
            return {col, row, 0.};
        }
        Nearest best;
        find(row, col, at, best);
        for (int distance = 1; distance < rows; ++distance)
        {
            const double gap = (distance - .5) * cell.y;
            if (gap * gap > best.squared)
            {
                break;
            }
            find(row - distance, col, at, best);
            find(row + distance, col, at, best);
        }
        return best;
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
    Glyph glyphs[limit];

    bool prepare(const KpuHudLabel *labels)
    {
        CaptionSerials serials;
        for (int i = 0; i < count; ++i)
        {
            if (!glyphs[i].prepare(labels[i]) || !serials.insert(labels[i].serial))
            {
                return false;
            }
            maximum.x = std::max(maximum.x, 2 * glyphs[i].half.x);
            maximum.y = std::max(maximum.y, 2 * glyphs[i].half.y);
        }
        return true;
    }

    // 位移与力分列，保留逐对冲量和原序累加，不近似倒数或忽略远端序号。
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

    // Dense clusters end up on a collision-free grid. Avoid calculating 2,016 pair forces
    // just to discard almost all of the candidate positions. Sparse layouts retain the old solver.
    bool dense() const
    {
        if (count < 12) {
            return false;
        }
        Point low = glyphs[0].at - glyphs[0].half;
        Point high = glyphs[0].at + glyphs[0].half;
        double area = 0.;
        for (int i = 0; i < count; ++i) {
            const auto &g = glyphs[i];
            low.x = std::min(low.x, g.at.x - g.half.x);
            low.y = std::min(low.y, g.at.y - g.half.y);
            high.x = std::max(high.x, g.at.x + g.half.x);
            high.y = std::max(high.y, g.at.y + g.half.y);
            area += 4. * g.half.x * g.half.y;
        }
        return area > .55 * (high.x - low.x) * (high.y - low.y);
    }

    void project(Slots &slots)
    {
        for (int i = 0; i < count; ++i) {
            slots.project(glyphs[i]);
        }
    }

    bool adjust()
    {
        if (maximum.x > viewport.x || maximum.y > viewport.y)
        {
            return false;
        }
        Slots slots;
        bool grid = dense() && slots.setup(viewport, maximum, count);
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
            if (!slots.setup(viewport, maximum, count))
            {
                return false;
            }
            project(slots);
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
