// 【模块职责】为字幕选择最近空格；普通网格装不下时尝试只保留内部的一像素间距。
// 【上游入口与下游输出】屏幕、最大框和待放中心 → 分开的中心；不缩小字形。
// 【线程模型与不变量】一个视口独占格位，每格只用一次；距离相同保留原遍历顺序。
// 【安全修改指南】改变间距后用正式 C ABI 同时复核恰好装下与小一个浮点单位的视口。
#pragma once
#include <algorithm>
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
        initialize(view, 0.);
        return true;
    }

    // A packed row of n boxes needs n-1 internal gutters, not an exterior gutter after its last box.
    bool setupInnerGutters(Point view, Point maximum, int count)
    {
        cols = interiorCapacity(view.x, maximum.x);
        rows = interiorCapacity(view.y, maximum.y);
        if (cols * rows < count)
        {
            return false;
        }
        initialize({view.x + 1., view.y + 1.}, .5);
        return true;
    }

    static int interiorCapacity(double side, double extent)
    {
        int seats = std::clamp(int((side + 1.) / (extent + 1.)), 1, limit);
        if (seats * extent + (seats - 1) > side)
        {
            --seats;
        }
        return seats;
    }

    void initialize(Point span, double inset)
    {
        cell = {span.x / cols, span.y / rows};
        const Bits available = cols == limit ? ~Bits{} : (Bits{1} << cols) - 1;
        std::fill_n(open, rows, available);
        for (int col = 0; col < cols; ++col) {
            columnCenter[col] = (col + .5) * cell.x - inset;
        }
        for (int row = 0; row < rows; ++row) {
            rowCenter[row] = (row + .5) * cell.y - inset;
        }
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

    // A tight grid removes half a pixel from each center. Keep the former seat on exact ties.
    static int nearerTightSeat(double at, int home, const double *centers, int count)
    {
        const int next = home + 1;
        if (next < count && at - centers[home] > centers[next] - at)
        {
            return next;
        }
        return home;
    }

    Nearest claim(Point at, bool tight = false)
    {
        int row = std::min(int(at.y / cell.y), rows - 1);
        int col = std::min(int(at.x / cell.x), cols - 1);
        if (tight)
        {
            row = nearerTightSeat(at.y, row, rowCenter, rows);
            col = nearerTightSeat(at.x, col, columnCenter, cols);
        }
        const auto best = select(row, col, at);
        open[best.row] &= ~(Bits{1} << best.column);
        return best;
    }

    void project(Point &at, Point half)
    {
        const auto best = claim(at);
        const double left = cell.x * best.column;
        const double top = cell.y * best.row;
        at.x = std::clamp(at.x, left + half.x, left + cell.x - half.x);
        at.y = std::clamp(at.y, top + half.y, top + cell.y - half.y);
    }

    void centerInTightSeat(Point &at, Point half, Point view)
    {
        const auto best = claim(at, true);
        at.x = std::clamp(columnCenter[best.column], half.x, view.x - half.x);
        at.y = std::clamp(rowCenter[best.row], half.y, view.y - half.y);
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

} // namespace zenith::overlay
