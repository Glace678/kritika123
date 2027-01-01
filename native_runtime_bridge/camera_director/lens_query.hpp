// 【模块职责】对静态场景真三角形执行双面有限半径球形镜头连续扫掠，保留最早接触分数与法线。
// 【上游入口与下游输出】相机包围树提供候选三角面，扫掠分别检验面、三条有限棱和三个端点。
// 【线程模型与不变量】只读环境，区间 [0,1] 含两端；起点重叠按 0 时刻返回，包围盒不能直接当作碰撞。
// 【安全修改指南（供人类与轻量 AI 阅读）】改根求法时，重复验证擦边、起点在内、平行和薄柱反例。
#pragma once
#include "../../zenith/physics/vectors.hpp"
#include <array>
#include <cstdint>
#include <limits>

namespace zenith::cinema
{
using physics::Vector;
using Index = std::uint32_t;
constexpr Index none = std::numeric_limits<Index>::max();

inline Vector read(const double *v)
{
    return {v[0], v[1], v[2]};
}

inline void write(double *out, Vector v)
{
    out[0] = v.x;
    out[1] = v.y;
    out[2] = v.z;
}

inline bool valid(Vector v)
{
    return std::isfinite(v.dot(v)) && v.maxAbs() <= 1.e6;
}

inline double component(Vector v, int axis)
{
    if (axis == 0)
    {
        return v.x;
    }
    return axis == 1 ? v.y : v.z;
}

struct Hit
{
    double t = 1;
    Vector normal{};
    Index face = none;
    Index tests = 0;

    void accept(double fraction, Vector n, Index id)
    {
        if (!(fraction >= 0 && fraction <= t) || (fraction == t && id >= face))
        {
            return;
        }
        t = fraction;
        face = id;
        const double norm = n.norm();
        normal = norm > 1.e-14 ? n * (1. / norm) : Vector{0, 1, 0};
    }
};

struct Bounds
{
    Vector low{1.e30, 1.e30, 1.e30};
    Vector high{-1.e30, -1.e30, -1.e30};

    void add(Vector point)
    {
        low = {std::min(low.x, point.x), std::min(low.y, point.y), std::min(low.z, point.z)};
        high = {std::max(high.x, point.x), std::max(high.y, point.y), std::max(high.z, point.z)};
    }
    void join(Bounds other)
    {
        if (other.low.x <= other.high.x)
        {
            add(other.low);
            add(other.high);
        }
    }
    Vector center() const
    {
        return (low + high) * .5;
    }
    double surface() const
    {
        const auto size = high - low;
        return size.x < 0 ? 0 : size.x * size.y + size.x * size.z + size.y * size.z;
    }
};

struct Lens
{
    Vector start{};
    Vector delta{};
    double radius = 0;

    // 仅作保守剪枝，扩张盒角不代表真实球面相交。
    double entry(Bounds bounds, double latest) const
    {
        double first = 0;
        const double padding = radius + 1.e-9;
        for (int axis = 0; axis < 3; ++axis)
        {
            const double at = component(start, axis);
            const double speed = component(delta, axis);
            const double minimum = component(bounds.low, axis) - padding - at;
            const double maximum = component(bounds.high, axis) + padding - at;
            if (std::abs(speed) < 1.e-16)
            {
                if (minimum > 0 || maximum < 0)
                {
                    return 2.;
                }
                continue;
            }
            const double a = minimum / speed;
            const double b = maximum / speed;
            first = std::max(first, std::min(a, b));
            latest = std::min(latest, std::max(a, b));
            if (first > latest)
            {
                return 2.;
            }
        }
        return first;
    }

    // ||r + t v||² = R² 的首个进入根。使用 c/(-b+sqrt) 避免两大数相消。
    double root(Vector r, Vector v) const
    {
        const double c = r.dot(r) - radius * radius;
        if (c <= 0)
        {
            return 0;
        }
        const double b = r.dot(v);
        const double a = v.dot(v);
        if (b >= 0 || !(a > 0))
        {
            return 2.;
        }
        const long double square = static_cast<long double>(b) * b;
        long double disc = square - static_cast<long double>(a) * c;
        // Subtracting two nearly equal products can discard more than half the input precision.
        if (std::abs(disc) <= std::sqrt(std::numeric_limits<double>::epsilon()) * square)
        {
            // For long, nearly tangent casts, b*b and a*c cancel. Measure the actual
            // perpendicular separation instead: disc = |v|² R² - |r × v|².
            const auto crossPart = [](double x, double y, double u, double w) {
                return static_cast<long double>(x) * y - static_cast<long double>(u) * w;
            };
            const long double x = crossPart(r.y, v.z, r.z, v.y);
            const long double y = crossPart(r.z, v.x, r.x, v.z);
            const long double z = crossPart(r.x, v.y, r.y, v.x);
            disc = static_cast<long double>(a) * radius * radius - (x*x + y*y + z*z);
        }
        if (disc < 0)
        {
            return 2.;
        }
        return double(c / (-b + std::sqrt(disc)));
    }

    void edge(Vector a, Vector b, Index id, Hit &hit) const
    {
        const Vector r = start - a;
        const double cap = root(r, delta);
        if (cap <= hit.t)
        {
            hit.accept(cap, r + delta * cap, id);
        }
        const Vector direction = b - a;
        const double square = direction.dot(direction);
        if (!(square > 0))
        {
            return;
        }
        const double offset = r.dot(direction) / square;
        const double rate = delta.dot(direction) / square;
        const Vector perp = r - direction * offset;
        const Vector velocity = delta - direction * rate;
        const double t = root(perp, velocity);
        const double lambda = offset + t * rate;
        if (t <= hit.t && lambda >= 0 && lambda <= 1)
        {
            hit.accept(t, perp + velocity * t, id);
        }
    }

    void coplanar(Vector a, Vector b, Vector c, Vector normal, Index id, Hit &hit) const
    {
        double enter = 0;
        double leave = hit.t;
        const Vector points[]{a, b, c, a};
        for (int i = 0; i < 3; ++i)
        {
            const Vector side = points[i + 1] - points[i];
            const double gap = side.cross(start - points[i]).dot(normal);
            const double rate = side.cross(delta).dot(normal);
            if (rate == 0 && gap < 0)
            {
                return;
            }
            if (rate > 0)
            {
                enter = std::max(enter, -gap / rate);
            }
            if (rate < 0)
            {
                leave = std::min(leave, -gap / rate);
            }
        }
        if (enter <= leave)
        {
            hit.accept(enter, normal, id);
        }
    }

    void plane(Vector a, Vector b, Vector c, Index id, Hit &hit) const
    {
        const Vector cross = (b - a).cross(c - a);
        const double length = cross.norm();
        if (!(length > 1.e-16))
        {
            return;
        }
        const Vector n = cross * (1. / length);
        const double initial = (start - a).dot(n);
        const double closing = -delta.dot(n);
        if (radius == 0 && std::abs(initial) <= 1.e-14 && std::abs(closing) <= 1.e-14)
        {
            coplanar(a, b, c, n, id, hit);
            return;
        }
        const double sign = initial < 0 ? -1. : 1.;
        const double gap = std::abs(initial) - radius;
        if (gap > 0 && sign * closing <= 0)
        {
            return;
        }
        const double t = gap > 0 ? gap / (sign * closing) : 0.;
        if (!(t <= hit.t))
        {
            return;
        }
        const Vector center = start + delta * t;
        const double epsilon = -1.e-12 * length;
        const double u = (b - a).cross(center - a).dot(n);
        const double v = (c - b).cross(center - b).dot(n);
        const double w = (a - c).cross(center - c).dot(n);
        if (std::min({u, v, w}) >= epsilon)
        {
            hit.accept(t, n * sign, id);
        }
    }

    void triangle(Vector a, Vector b, Vector c, Index id, Hit &hit) const
    {
        ++hit.tests;
        plane(a, b, c, id, hit);
        if (radius > 0)
        {
            edge(a, b, id, hit);
            edge(b, c, id, hit);
            edge(c, a, id, hit);
        }
    }
};
} // namespace zenith::cinema
