// 【模块职责】用黄金螺线、截断库仑斥力和锚点回复力组织屏幕标签，并在必要时投影到有间距的可行格。
// 【上游入口与下游输出】kpu_hud_relax 接收活跃框的稳定序号、锚点和寿命，返回分离后中心、缩放与配色。
// 【线程模型与不变量】一个视口一次提交；局部固定数组，均衡施力，坐标原子提交，不靠删除或缩小字体降低重叠。
// 【安全修改指南（供人类与轻量 AI 阅读）】极小屏的保守格可能无解，交由上层换行或错峰，失败不能标作排版成功。
#pragma once
#include "../../engine_physics_next/zenith_bridge.h"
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

inline void style(KpuHudLabel &label)
{
    constexpr std::uint32_t top[]{0xFFFFFFFFu, 0xFFF79CFFu, 0xE5FFFFFFu, 0xF9E8FFFFu, 0xD8ABFFFFu};
    constexpr std::uint32_t bottom[]{0xEFF1F6FFu, 0xFF4025FFu, 0x4CD9FFFFu, 0xA160FFFFu, 0x582CA1FFu};
    const auto kind = label.style & 7;
    const bool special = (label.style & 16) != 0;
    label.top = top[kind];
    label.bottom = bottom[kind];
    label.outline = special ? 0xFFC44FFFu : 0x25172AFFu;
    label.scale = special ? 1. + .55 * std::exp(-14. * label.age) * std::cos(28. * label.age) : 1.;
}

struct Glyph
{
    Point at;
    Point half;
    Point target;
    Point force;

    bool prepare(KpuHudLabel &label)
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
        style(label);
        half = Point{label.size[0], label.size[1]} * (.5 * label.scale);
        const double angle = double(label.serial) * 2.39996322972865332;
        const double radius = 2.4 * half.y * std::sqrt(double(label.serial % 12));
        const Point origin{label.anchor[0], label.anchor[1]};
        target = origin + Point{std::cos(angle), std::sin(angle)} * radius;
        at = label.placed ? Point{label.center[0], label.center[1]} : target;
        force = (target - at) * .18;
        return at.norm2() <= 1.e12 && target.norm2() <= 1.e12;
    }

    void repel(Glyph &other, double radius2, double strength, double softness)
    {
        const Point delta = at - other.at;
        const double square = delta.norm2();
        if (square >= radius2)
        {
            return;
        }
        const Point push = delta * (strength / (square + softness));
        force = force + push;
        other.force = other.force - push;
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

    bool setup(Point view, Point maximum, int count)
    {
        cols = std::min(limit, int(view.x / (maximum.x + 1.)));
        rows = std::min(limit, int(view.y / (maximum.y + 1.)));
        if (rows * cols < count)
        {
            return false;
        }
        cell = {view.x / cols, view.y / rows};
        const Bits available = cols == limit ? ~Bits{} : (Bits{1} << cols) - 1;
        std::fill_n(open, rows, available);
        return true;
    }

    void find(int row, int column, Point at, Nearest &choice) const
    {
        if (row < 0 || row >= rows || !open[row])
        {
            return;
        }
        const double dy = (row + .5) * cell.y - at.y;
        if (dy * dy >= choice.squared)
        {
            return;
        }
        const int l = column - std::countl_zero(open[row] << (63 - column));
        const int r = column + std::countr_zero(open[row] >> column);
        for (int c : {l, r})
        {
            if (c < 0 || c >= cols)
            {
                continue;
            }
            const double dx = (c + .5) * cell.x - at.x;
            const double square = dx * dx + dy * dy;
            if (square < choice.squared)
            {
                choice = {c, row, square};
            }
        }
    }

    void project(Glyph &glyph)
    {
        const int row = std::min(int(glyph.at.y / cell.y), rows - 1);
        const int col = std::min(int(glyph.at.x / cell.x), cols - 1);
        Nearest best;
        find(row, col, glyph.at, best);
        for (int distance = 1; distance < rows; ++distance)
        {
            const double gap = (distance - .5) * cell.y;
            if (gap * gap > best.squared)
            {
                break;
            }
            find(row - distance, col, glyph.at, best);
            find(row + distance, col, glyph.at, best);
        }
        const double left = cell.x * best.column;
        const double top = cell.y * best.row;
        open[best.row] &= ~(Bits{1} << best.column);
        glyph.at.x = std::clamp(glyph.at.x, left + glyph.half.x, left + cell.x - glyph.half.x);
        glyph.at.y = std::clamp(glyph.at.y, top + glyph.half.y, top + cell.y - glyph.half.y);
    }
};

struct Layout
{
    Point viewport;
    int count;
    Point maximum{};
    KpuHudLabel local[limit];
    Glyph glyphs[limit];

    bool prepare(const KpuHudLabel *labels)
    {
        for (int i = 0; i < count; ++i)
        {
            local[i] = labels[i];
            if (!glyphs[i].prepare(local[i]))
            {
                return false;
            }
            maximum.x = std::max(maximum.x, 2 * glyphs[i].half.x);
            maximum.y = std::max(maximum.y, 2 * glyphs[i].half.y);
        }
        return true;
    }

    bool forces()
    {
        const double radius = std::max(maximum.x, maximum.y) * 2.5;
        const double size = maximum.y * maximum.y;
        for (int i = 1; i < count; ++i)
        {
            for (int j = 0; j < i; ++j)
            {
                if (local[i].serial == local[j].serial)
                {
                    return false;
                }
                glyphs[i].repel(glyphs[j], radius * radius, .36 * size, .04 * size);
            }
        }
        return true;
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

    bool adjust()
    {
        if (maximum.x > viewport.x || maximum.y > viewport.y)
        {
            return false;
        }
        for (int i = 0; i < count; ++i)
        {
            glyphs[i].confine(viewport, maximum.x);
        }
        if (overlaps())
        {
            Slots slots;
            if (!slots.setup(viewport, maximum, count))
            {
                return false;
            }
            for (int i = 0; i < count; ++i)
            {
                slots.project(glyphs[i]);
            }
        }
        return true;
    }

    void commit(KpuHudLabel *labels)
    {
        for (int i = 0; i < count; ++i)
        {
            local[i].center[0] = glyphs[i].at.x;
            local[i].center[1] = glyphs[i].at.y;
            local[i].placed = 1;
            labels[i] = local[i];
        }
    }
};
} // namespace zenith::overlay
