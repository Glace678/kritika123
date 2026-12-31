// 【模块职责】独立检验 14 个运动椭圆胶囊与全部顶点之间的连续区间净空，不调用求解器的投影代码。
// 【上游入口与下游输出】接收相邻两帧与骨骼原始标记，返回世界坐标、四元数、穿入与未裁决的计数。
// 【线程模型与不变量】独立的四次 Bernstein 多项式判界；近边界细分到给定上限后仍不明即报未裁决。
// 【安全修改指南（供人类与轻量 AI 阅读）】不得将纯端点无碰撞当作轨迹证书；内点负对照必须能发现。
#include "zenith_fabric_types.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>

namespace
{
constexpr double bound = 1.;
struct Point
{
    double x;
    double y;
    double z;

    Point operator+(Point other) const
    {
        return {x + other.x, y + other.y, z + other.z};
    }
    Point operator-(Point other) const
    {
        return {x - other.x, y - other.y, z - other.z};
    }
    Point times(double scale) const
    {
        return {x * scale, y * scale, z * scale};
    }
    Point resize(Point r) const
    {
        return {x * r.x, y * r.y, z * r.z};
    }
    double dot(Point v) const
    {
        return x * v.x + y * v.y + z * v.z;
    }
};

Point point(const double *v)
{
    return {v[0], v[1], v[2]};
}

Point local(const KpuFabricFrame &frame, const double *xyz)
{
    const Point d = point(xyz) - point(frame.origin);
    return {d.dot(point(frame.basis[0])), d.dot(point(frame.basis[1])), d.dot(point(frame.basis[2]))};
}

double square(Point v)
{
    return v.dot(v);
}

struct Segment
{
    Point first;
    Point second;

    double closest() const
    {
        const Point line = second - first;
        const double length = line.dot(line);
        if (length <= 1.e-25)
        {
            return square(first);
        }
        const double s = std::clamp(-first.dot(line) / length, 0., 1.);
        return square(first + line.times(s));
    }

    Segment midpoint(const Segment &next) const
    {
        return {(first + next.first).times(.5), (second + next.second).times(.5)};
    }
};

struct Report
{
    std::uint64_t queries;
    std::uint64_t discarded;
    std::uint64_t polynomial;
    std::uint64_t splits;
    std::uint64_t intersections;
    std::uint64_t undecided;
    double minimum;
    double landmarks;
    double rotation;
};

bool separated(double a, double b, double c, double d)
{
    return (a >= 1 && b >= 1 && c >= 1 && d >= 1) || (a <= -1 && b <= -1 && c <= -1 && d <= -1);
}

using Quadratic = std::array<double, 3>;
Quadratic product(Point a, Point b, Point c, Point d)
{
    return {a.dot(c), (a.dot(d) + b.dot(c)) * .5, b.dot(d)};
}

bool finitePoint(const Point &p)
{
    return std::isfinite(p.x) && std::isfinite(p.y) && std::isfinite(p.z);
}

bool finiteSegment(const Segment &segment)
{
    return finitePoint(segment.first) && finitePoint(segment.second);
}

bool finiteArray(const double *values, int count)
{
    for (int i = 0; i < count; ++i)
    {
        if (!std::isfinite(values[i]))
        {
            return false;
        }
    }
    return true;
}

bool finiteFrameGeometry(const KpuFabricFrame &frame)
{
    if (!finiteArray(frame.origin, 3))
    {
        return false;
    }
    for (int i = 0; i < 3; ++i)
    {
        if (!finiteArray(frame.basis[i], 3))
        {
            return false;
        }
    }
    for (int j = 0; j < KPU_FABRIC_CAGES; ++j)
    {
        if (!finiteArray(frame.tubes[j], 6))
        {
            return false;
        }
    }
    return true;
}

bool nonpositive(const Quadratic &value)
{
    for (const double v : value)
    {
        if (!(std::isfinite(v) && v <= 0.))
        {
            return false;
        }
    }
    return true;
}

bool certified(const Segment &start, const Segment &end)
{
    // X 为顶点减线段首端，D 为轴向。内点最近距离条件是 (X·X−1)(D·D)−(X·D)² ≥ 0。
    const Point a = start.first;
    const Point b = end.first;
    const Point c = start.first - start.second;
    const Point d = end.first - end.second;
    auto distance = product(a, b, a, b);
    const auto axis = product(c, d, c, d);
    const auto projection = product(a, b, c, d);
    const auto reverse = product(start.second, end.second, c.times(-1.), d.times(-1.));
    if (nonpositive(projection) || nonpositive(reverse))
    {
        return true;
    }
    for (double &coefficient : distance)
    {
        coefficient -= bound;
    }
    // 二次 Bernstein 基的卷积。四次基共同正分母不影响符号。
    constexpr double factors[]{1., 2., 1.};
    double terms[5]{};
    for (int i = 0; i <= 2; ++i)
    {
        for (int j = 0; j <= 2; ++j)
        {
            const double value = distance[i] * axis[j] - projection[i] * projection[j];
            terms[i + j] += factors[i] * factors[j] * value;
        }
    }
    for (const double term : terms)
    {
        if (!(std::isfinite(term) && term >= 0.))
        {
            return false;
        }
    }
    return true;
}

int inspect(const Segment &start, const Segment &end, Report &result, int depth)
{
    if (certified(start, end))
    {
        return 1;
    }
    const auto middle = start.midpoint(end);
    if (middle.closest() < bound)
    {
        return 0;
    }
    if (depth >= 20)
    {
        // 胶囊轴在区间内缩为一点时，四次式两项可能同时消失。对每个固定轴参数，
        // 相对轨迹离中点的距离不超过两个端点轨迹弦长较大者的一半。使用独立下界。
        const double moveA = square(start.first - end.first);
        const double moveB = square(start.second - end.second);
        const double radius = .5 * std::sqrt(std::max(moveA, moveB));
        if (std::sqrt(middle.closest()) > 1. + radius + 1.e-10)
        {
            return 1;
        }
    }
    if (depth == 28)
    {
        return -1;
    }
    ++result.splits;
    const int left = inspect(start, middle, result, depth + 1);
    return left == 1 ? inspect(middle, end, result, depth + 1) : left;
}

int verify(const Segment &start, const Segment &end, Report &result)
{
    ++result.queries;
    if (!finiteSegment(start) || !finiteSegment(end))
    {
        return -1;
    }
    const Point a = start.first;
    const Point b = start.second;
    const Point c = end.first;
    const Point d = end.second;
    if (separated(a.x, b.x, c.x, d.x) || separated(a.y, b.y, c.y, d.y) || separated(a.z, b.z, c.z, d.z))
    {
        ++result.discarded;
        return 1;
    }
    ++result.polynomial;
    const double closest = std::min(start.closest(), end.closest());
    result.minimum = std::min(result.minimum, closest);
    if (closest < bound || Segment{a, c}.closest() < bound || Segment{b, d}.closest() < bound)
    {
        return 0;
    }
    return inspect(start, end, result, 0);
}

bool markers(const KpuFabricFrame &now, const KpuFabricPose &source, Report &result)
{
    constexpr int from[]{5, 4, 3, 2, 0, 14, 7, 8, 11, 12, 14, 15, 17, 18};
    constexpr int to[]{5, 5, 4, 3, 2, 17, 8, 9, 12, 13, 15, 16, 18, 19};
    for (int j = 0; j < 14; ++j)
    {
        const auto a = local(now, source.landmarks[from[j]]);
        const auto b = local(now, source.landmarks[to[j]]);
        const double e = std::max(square(a - point(now.tubes[j])), square(b - point(now.tubes[j] + 3)));
        if (!(e < 1.e-20))
        {
            return false;
        }
        result.landmarks = std::max(result.landmarks, std::sqrt(e));
    }
    for (int i = 0; i < 3; ++i)
    {
        const Point axis = point(now.basis[i]);
        const Point next = point(now.basis[(i + 1) % 3]);
        if (!(std::abs(axis.dot(axis) - 1.) < 1.e-12 && std::abs(axis.dot(next)) < 1.e-12))
        {
            return false;
        }
    }
    for (const auto &q : now.directors)
    {
        const double error = std::abs(q[0] * q[0] + square(point(q + 1)) - 1.);
        if (!(error < 1.e-12))
        {
            return false;
        }
        result.rotation = std::max(result.rotation, error);
    }
    return true;
}

void compare(const KpuFabricFrame &old, const KpuFabricFrame &now, Report &report)
{
    Point first[KPU_FABRIC_NODES];
    Point last[KPU_FABRIC_NODES];
    for (int i = 0; i < KPU_FABRIC_NODES; ++i)
    {
        first[i] = local(old, old.xyz[i]);
        last[i] = local(now, now.xyz[i]);
    }
    for (int j = 0; j < 14; ++j)
    {
        const auto *previous = old.tubes[j];
        const auto *current = now.tubes[j];
        const Point scale{1. / current[6], 1. / current[7], 1. / current[8]};
        const Point a = point(previous);
        const Point b = point(previous + 3);
        const Point c = point(current);
        const Point d = point(current + 3);
        for (int i = 0; i < KPU_FABRIC_NODES; ++i)
        {
            const Segment start{(first[i] - a).resize(scale), (first[i] - b).resize(scale)};
            const Segment end{(last[i] - c).resize(scale), (last[i] - d).resize(scale)};
            const int status = verify(start, end, report);
            report.intersections += status == 0;
            report.undecided += status < 0;
        }
    }
}
} // namespace

extern "C" int fabric_audit(const KpuFabricFrame *old, const KpuFabricFrame *now,
                            const KpuFabricPose *source, Report *report)
{
    if (!old || !now || !source || !report)
    {
        return -1;
    }
    if (!finiteFrameGeometry(*old) || !finiteFrameGeometry(*now))
    {
        return -2;
    }
    if (!markers(*now, *source, *report))
    {
        return -1;
    }
    for (int i = 0; i < KPU_FABRIC_NODES; ++i)
    {
        if (!std::isfinite(square(point(now->xyz[i])) + square(point(old->xyz[i]))))
        {
            return -2;
        }
    }
    for (int j = 0; j < 14; ++j)
    {
        for (int axis = 6; axis < 9; ++axis)
        {
            const auto radius = now->tubes[j][axis];
            if (!(radius > 0 && std::isfinite(radius) && radius == old->tubes[j][axis]))
            {
                return -3;
            }
        }
    }
    compare(*old, *now, *report);
    return 1;
}

extern "C" int fabric_control(std::uint32_t seed)
{
    if (seed < 1 || seed > 10000)
    {
        return -1;
    }
    const double instant = .17 + .66 * seed / 10000.;
    const double speed = 25. + .03 * (seed % 2471);
    const double tilt = 1.6 * (seed % 769) / 769. - .8;
    const double z = seed % 2 ? .99999 : .2;
    const double x = -speed * instant;
    const double y = speed + x;
    Report report{};
    const Segment first{{x - tilt, -2, z}, {x + tilt, 2, z}};
    const Segment last{{y + tilt, -2, z}, {y - tilt, 2, z}};
    if (verify(first, last, report) != 0 || first.closest() <= 1 || last.closest() <= 1)
    {
        return -2;
    }
    // 旋转到 XZ 斜轴，让三个坐标的包围盒都跨过单位球；不能只凭边界框通过。
    const auto rotate = [](Point v) {
        return Point{.6 * v.x - .800008, v.y, .8 * v.x + .600006};
    };
    const Segment clearStart{rotate(first.first), rotate(first.second)};
    const Segment clearEnd{rotate(last.first), rotate(last.second)};
    return verify(clearStart, clearEnd, report);
}

extern "C" int fabric_relative_check(const double *values)
{
    if (!values || !finiteArray(values, 12))
    {
        return -2;
    }
    const Segment before{point(values), point(values + 3)};
    const Segment after{point(values + 6), point(values + 9)};
    Report report{};
    return verify(before, after, report);
}
