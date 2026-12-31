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

    Point operator+(Point o) const { return {x + o.x, y + o.y, z + o.z}; }
    Point operator-(Point o) const { return {x - o.x, y - o.y, z - o.z}; }
    Point times(double s) const { return {x * s, y * s, z * s}; }
    Point resize(Point r) const { return {x * r.x, y * r.y, z * r.z}; }
    double dot(Point v) const { return x * v.x + y * v.y + z * v.z; }
};

Point point(const double *v) { return {v[0], v[1], v[2]}; }
bool finitePoint(Point p) { return std::isfinite(p.x) && std::isfinite(p.y) && std::isfinite(p.z); }
Point cross(Point a, Point b) { return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x}; }
bool samePoint(Point a, Point b) { return a.x == b.x && a.y == b.y && a.z == b.z; }

bool finiteValues(const double *values, int count)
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

bool sameValues(const double *a, const double *b, int count)
{
    for (int i = 0; i < count; ++i)
    {
        if (a[i] != b[i])
        {
            return false;
        }
    }
    return true;
}

Point local(const KpuFabricFrame &frame, const double *xyz)
{
    const Point d = point(xyz) - point(frame.origin);
    return {d.dot(point(frame.basis[0])), d.dot(point(frame.basis[1])), d.dot(point(frame.basis[2]))};
}

double square(Point v) { return v.dot(v); }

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

    Segment midpoint(const Segment &next) const { return {(first + next.first).times(.5), (second + next.second).times(.5)}; }
    Segment lerp(const Segment &next, double u) const { return {first.times(1. - u) + next.first.times(u), second.times(1. - u) + next.second.times(u)}; }
};

bool finiteSegment(const Segment &s) { return finitePoint(s.first) && finitePoint(s.second); }

struct Report
{
    std::uint64_t queries, discarded, polynomial, splits, intersections, undecided;
    double minimum, landmarks, rotation;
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
    if (!finiteSegment(start) || !finiteSegment(end))
    {
        return false;
    }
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

bool leafHits(const Segment &start, const Segment &end)
{
    constexpr double phi = 0.6180339887498948482;
    double lo = 0., hi = 1.;
    double x1 = hi - phi, x2 = lo + phi;
    double f1 = start.lerp(end, x1).closest();
    double f2 = start.lerp(end, x2).closest();
    for (int iter = 0; iter < 32 && f1 >= bound && f2 >= bound; ++iter)
    {
        if (f1 < f2)
        {
            hi = x2;
            x2 = x1;
            f2 = f1;
            x1 = hi - phi * (hi - lo);
            f1 = start.lerp(end, x1).closest();
        }
        else
        {
            lo = x1;
            x1 = x2;
            f1 = f2;
            x2 = lo + phi * (hi - lo);
            f2 = start.lerp(end, x2).closest();
        }
    }
    return f1 < bound || f2 < bound || start.lerp(end, .5 * (lo + hi)).closest() < bound;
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
        return leafHits(start, end) ? 0 : -1;
    }
    ++result.splits;
    const int left = inspect(start, middle, result, depth + 1);
    return left == 1 ? inspect(middle, end, result, depth + 1) : left;
}

int verify(const Segment &start, const Segment &end, Report &result)
{
    if (!finiteSegment(start) || !finiteSegment(end))
    {
        return -2;
    }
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
    const double firstClosest = start.closest();
    const double lastClosest = end.closest();
    if (!std::isfinite(firstClosest) || !std::isfinite(lastClosest))
    {
        return -2;
    }
    const double closest = std::min(firstClosest, lastClosest);
    result.minimum = std::min(result.minimum, closest);
    if (closest < bound || Segment{a, c}.closest() < bound || Segment{b, d}.closest() < bound)
    {
        return 0;
    }
    return inspect(start, end, result, 0);
}

bool finiteFrame(const KpuFabricFrame &frame)
{
    return finiteValues(frame.origin, 3) && finiteValues(&frame.basis[0][0], 9)
           && finiteValues(&frame.tubes[0][0], KPU_FABRIC_CAGES * 9)
           && finiteValues(&frame.xyz[0][0], KPU_FABRIC_NODES * 3)
           && finiteValues(&frame.directors[0][0], KPU_FABRIC_RODS * 4);
}

bool finitePose(const KpuFabricPose &pose) { return finiteValues(&pose.landmarks[0][0], KPU_FABRIC_MARKERS * 3); }

bool markers(const KpuFabricFrame &now, const KpuFabricPose &source, Report &result, bool strict)
{
    constexpr int from[]{5, 4, 3, 2, 0, 14, 7, 8, 11, 12, 14, 15, 17, 18};
    constexpr int to[]{5, 5, 4, 3, 2, 17, 8, 9, 12, 13, 15, 16, 18, 19};
    const double frameLimit = strict ? 4. * std::numeric_limits<double>::epsilon() : 1.e-14;
    for (int j = 0; j < 14; ++j)
    {
        const auto a = local(now, source.landmarks[from[j]]);
        const auto b = local(now, source.landmarks[to[j]]);
        const Point ta = point(now.tubes[j]);
        const Point tb = point(now.tubes[j] + 3);
        const double e = std::max(square(a - ta), square(b - tb));
        if (strict ? (!samePoint(a, ta) || !samePoint(b, tb)) : !(e < 1.e-26))
        {
            return false;
        }
        result.landmarks = std::max(result.landmarks, std::sqrt(e));
    }
    for (int i = 0; i < 3; ++i)
    {
        const Point axis = point(now.basis[i]);
        const Point next = point(now.basis[(i + 1) % 3]);
        if (!(std::abs(axis.dot(axis) - 1.) < frameLimit && std::abs(axis.dot(next)) < frameLimit))
        {
            return false;
        }
    }
    for (const auto &q : now.directors)
    {
        const double error = std::abs(q[0] * q[0] + square(point(q + 1)) - 1.);
        if (!(error < frameLimit))
        {
            return false;
        }
        result.rotation = std::max(result.rotation, error);
    }
    return true;
}

bool strictOriginAndBasis(const KpuFabricFrame &now, const KpuFabricPose &source)
{
    const Point origin = point(source.landmarks[0]);
    const Point upRaw = point(source.landmarks[4]) - origin;
    const double upNorm = std::sqrt(square(upRaw));
    if (!(upNorm > .05 && upNorm <= 3.))
    {
        return false;
    }
    const Point up = upRaw.times(1. / upNorm);
    const Point rightRaw = point(source.landmarks[11]) - point(source.landmarks[7]);
    const Point rightOrtho = rightRaw - up.times(up.dot(rightRaw));
    const double rightNorm = std::sqrt(square(rightOrtho));
    if (!(rightNorm > .02 && rightNorm <= 3.))
    {
        return false;
    }
    const Point right = rightOrtho.times(1. / rightNorm);
    const Point front = cross(right, up);
    return samePoint(point(now.origin), origin) && samePoint(point(now.basis[0]), right)
           && samePoint(point(now.basis[1]), up) && samePoint(point(now.basis[2]), front);
}

bool matchesReference(const KpuFabricFrame &now, const KpuFabricFrame &ref)
{
    return sameValues(now.origin, ref.origin, 3)
           && sameValues(&now.basis[0][0], &ref.basis[0][0], 9)
           && sameValues(&now.tubes[0][0], &ref.tubes[0][0], KPU_FABRIC_CAGES * 9)
           && sameValues(&now.xyz[0][0], &ref.xyz[0][0], KPU_FABRIC_NODES * 3)
           && sameValues(&now.directors[0][0], &ref.directors[0][0], KPU_FABRIC_RODS * 4);
}

bool validRadii(const KpuFabricFrame &old, const KpuFabricFrame &now)
{
    for (int j = 0; j < 14; ++j)
    {
        for (int axis = 6; axis < 9; ++axis)
        {
            const auto radius = now.tubes[j][axis];
            if (!(radius > 0 && std::isfinite(radius) && radius == old.tubes[j][axis]))
            {
                return false;
            }
        }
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
int auditImpl(const KpuFabricFrame *old, const KpuFabricFrame *now,
              const KpuFabricPose *source, const KpuFabricFrame *reference,
              Report *report, bool strict)
{
    if (!old || !now || !source || !report)
    {
        return -1;
    }
    if (!finiteFrame(*old) || !finiteFrame(*now) || !finitePose(*source) || (reference && !finiteFrame(*reference)))
    {
        return -2;
    }
    if (!markers(*now, *source, *report, strict) || (strict && !strictOriginAndBasis(*now, *source)))
    {
        return strict ? -4 : -1;
    }
    if (reference && !matchesReference(*now, *reference))
    {
        return -5;
    }
    if (!validRadii(*old, *now))
    {
        return -3;
    }
    compare(*old, *now, *report);
    return 1;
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
    return auditImpl(old, now, source, nullptr, report, false);
}

extern "C" int fabric_audit_strict(const KpuFabricFrame *old, const KpuFabricFrame *now,
                                   const KpuFabricPose *source, const KpuFabricFrame *reference,
                                   Report *report)
{
    if (!old || !now || !source || !report)
    {
        return -1;
    }
    if (!finiteFrameGeometry(*old) || !finiteFrameGeometry(*now))
    {
        return -2;
    }
    return auditImpl(old, now, source, reference, report, true);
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
