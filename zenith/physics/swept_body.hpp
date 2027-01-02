// 【模块职责】将 20 个骨骼标记拟合为 14 条椭圆胶囊，用伸缩坐标中的分离平面证明整段顶点轨迹净空。
// 【上游入口与下游输出】输入世界姿态，输出共旋基、分段法向修正与接触时的材料相对切向阻尼。
// 【线程模型与不变量】半轴只在绑定时标定。两姿态间的标记与顶点在共旋系中分段线性移动。
// 【安全修改指南（供人类与轻量 AI 阅读）】包围盒只作排除。没有共同分离平面时须细分或拒绝，不能仅检查末帧。
#pragma once
#include "../../engine_physics_next/zenith_fabric_types.h"
#include "vectors.hpp"
#include <array>

namespace zenith::fabric
{
using physics::Vector;
constexpr int bones = KPU_FABRIC_MARKERS;
constexpr int tubes = KPU_FABRIC_CAGES;
constexpr double tick = 1. / double(KPU_FABRIC_HZ);
// 仅发生接触时向外留 3.5% 椭球半径缓冲，不改绑定半轴和报告的判定边界。
constexpr double clearance = 1.035;

inline Vector read(const double *a)
{
    return {a[0], a[1], a[2]};
}

inline void write(double *a, Vector x)
{
    a[0] = x.x;
    a[1] = x.y;
    a[2] = x.z;
}

inline bool bounded(Vector p, double radius)
{
    return p.dot(p) <= radius * radius;
}

inline Vector clampLength(Vector value, double limit)
{
    const double square = value.dot(value);
    return square > limit * limit ? value * (limit / std::sqrt(square)) : value;
}

struct Body
{
    Vector origin;
    Vector right;
    Vector up;
    Vector front;
    Vector marker[bones];
    Vector wind;
    double roll;

    Vector local(Vector v) const
    {
        return {v.dot(right), v.dot(up), v.dot(front)};
    }
    Vector world(Vector v) const
    {
        return origin + right * v.x + up * v.y + front * v.z;
    }
    bool fit(const KpuFabricPose &pose)
    {
        const auto &p = pose.landmarks;
        origin = read(p[0]);
        up = read(p[4]) - origin;
        right = read(p[11]) - read(p[7]);
        if (!bounded(origin, 100000) || !(up.norm() > .05 && up.norm() <= 3.))
        {
            return false;
        }
        up = up * (1. / up.norm());
        right = right - up * up.dot(right);
        if (!(right.norm() > .02 && right.norm() <= 3.))
        {
            return false;
        }
        right = right * (1. / right.norm());
        front = right.cross(up);
        for (int i = 0; i < bones; ++i)
        {
            marker[i] = local(read(p[i]) - origin);
            if (!bounded(marker[i], 6.))
            {
                return false;
            }
        }
        wind = read(pose.wind);
        roll = pose.roll;
        return bounded(wind, 200.) && std::abs(roll) <= 10.;
    }
};

struct Link
{
    int start;
    int end;
};

constexpr Link anatomy[tubes]{
    {5, 5}, {4, 5}, {3, 4}, {2, 3}, {0, 2}, {14, 17},
    {7, 8}, {8, 9}, {11, 12}, {12, 13}, {14, 15}, {15, 16}, {17, 18}, {18, 19},
};

struct Line
{
    Vector a;
    Vector b;

    static Line segment(const Body &pose, int index)
    {
        const auto [p, q] = anatomy[index];
        return {pose.marker[p], pose.marker[q]};
    }
    Vector at(double u) const
    {
        return a + (b - a) * u;
    }
};

struct Shape
{
    Vector radius;
    Vector inverse;

    bool measure(const Body &pose, int index)
    {
        const auto line = Line::segment(pose, index);
        const double height = pose.marker[4].y;
        const double width = (pose.marker[11] - pose.marker[7]).norm();
        const double hip = (pose.marker[14] - pose.marker[17]).norm();
        const double limb = (line.b - line.a).norm();
        if (index && !(limb > .005 && limb < 3.))
        {
            return false;
        }
        if (index == 0)
        {
            radius = {height * .215, height * .27, height * .23};
        }
        else if (index <= 1)
        {
            radius = {height * .12, height * .10, height * .11};
        }
        else if (index <= 4)
        {
            const double side = std::max(hip * .6, width * .42);
            radius = {side, height * .17, height * .19};
        }
        else if (index == 5)
        {
            radius = {hip * .33, height * .18, height * .21};
        }
        else
        {
            const double factor = index < 10 ? .155 : .17;
            const double hi = height * .28;
            const double lo = std::min(.015, hi);
            const double side = std::clamp(limb * factor, lo, hi);
            radius = {side, side * .94, side * 1.08};
        }
        if (!(radius.x > .002 && radius.y > .002 && radius.z > .002))
        {
            return false;
        }
        inverse = {1. / radius.x, 1. / radius.y, 1. / radius.z};
        return true;
    }
};

struct Relative
{
    Vector a;
    Vector b;

    static Relative stretch(const Line &line, Vector x, Vector inverse)
    {
        return {(x - line.a).scaled(inverse), (x - line.b).scaled(inverse)};
    }
    double parameter() const
    {
        const Vector d = a - b;
        return std::clamp(a.dot(d) / std::max(1.e-24, d.dot(d)), 0., 1.);
    }
    Vector centerDelta() const
    {
        return a + (b - a) * parameter();
    }
    double minimum(Vector n) const
    {
        return std::min(a.dot(n), b.dot(n));
    }
};

struct Support
{
    Relative before;
    Relative after;
    Vector normal;
    double margin;

    static constexpr double safe = 1.0000005;

    void candidate(Vector trial)
    {
        const double quality = after.minimum(trial);
        if (quality > margin && before.minimum(trial) >= 1.0000001
            && std::abs(trial.dot(trial) - 1.) < 1.e-11)
        {
            margin = quality;
            normal = trial;
        }
    }

    void circle(Vector a, Vector target)
    {
        const double square = a.dot(a);
        if (!(square > safe * safe))
        {
            return;
        }
        const auto center = a * (safe / square);
        const auto axis = target - a * (a.dot(target) / square);
        const double length = axis.dot(axis);
        const double radial = 1. - center.dot(center);
        if (!(radial > 0.))
        {
            return;
        }
        if (length > 1.e-20)
        {
            candidate(center + axis * std::sqrt(radial / length));
            return;
        }
        // 目标与旧端共线时，整条圆周等价；还须给出一条实际可验的单位方向。
        const auto basis = a.x * a.x < .5 * square ? Vector{1., 0., 0.} : Vector{0., 1., 0.};
        const auto perpendicular = a.cross(basis);
        const auto offset = perpendicular * std::sqrt(radial / perpendicular.dot(perpendicular));
        candidate(center + offset);
        candidate(center - offset);
    }

    void crossing(Vector a, Vector base)
    {
        const double ds = base.dot(base);
        if (ds < 1.e-20)
        {
            return;
        }
        const auto point = a - base * (a.dot(base) / ds);
        const double square = point.dot(point);
        if (!(square > safe * safe))
        {
            return;
        }
        const auto center = point * (safe / square);
        const double scale = std::sqrt(square - safe * safe) / (square * std::sqrt(ds));
        const auto tangent = point.cross(base) * scale;
        candidate(center + tangent);
        candidate(center - tangent);
    }

    // 在此前两端均有净空的单位法向中，改善较小的末端投影。单约束活跃时在
    // 小圆上求极值；两端等投影或两个旧端同时贴合时计算平面与球面的交点。
    void improve()
    {
        const auto line = after.a - after.b;
        circle(before.a, after.a);
        circle(before.a, after.b);
        crossing(before.a, line);
        if ((before.a - before.b).dot(before.a - before.b) > 1.e-20)
        {
            circle(before.b, after.a);
            circle(before.b, after.b);
            crossing(before.b, line);
            crossing(before.a, before.a - before.b);
        }
    }
};

struct Sweep
{
    Line start;
    Line finish;
    Vector inverse;
    Vector low;
    Vector high;

    void build(const Body &old, const Body &next, const Shape &shape, int index)
    {
        start = Line::segment(old, index);
        finish = Line::segment(next, index);
        inverse = shape.inverse;
        const auto a = start.a;
        const auto b = start.b;
        const auto c = finish.a;
        const auto d = finish.b;
        const auto extra = shape.radius * clearance;
        const Vector minimum{
            std::min({a.x, b.x, c.x, d.x}), std::min({a.y, b.y, c.y, d.y}), std::min({a.z, b.z, c.z, d.z}),
        };
        low = minimum - extra;
        const Vector maximum{
            std::max({a.x, b.x, c.x, d.x}), std::max({a.y, b.y, c.y, d.y}), std::max({a.z, b.z, c.z, d.z}),
        };
        high = maximum + extra;
    }

    bool outside(Vector a, Vector b) const
    {
        return (a.z < low.z && b.z < low.z) || (a.z > high.z && b.z > high.z)
            || (a.y < low.y && b.y < low.y) || (a.y > high.y && b.y > high.y)
            || (a.x < low.x && b.x < low.x) || (a.x > high.x && b.x > high.x);
    }

    bool seed(Vector &x) const
    {
        if (outside(x, x))
        {
            return false;
        }
        const auto relative = Relative::stretch(start, x, inverse);
        const auto delta = relative.centerDelta();
        const double length = delta.norm();
        if (length >= 1.000001)
        {
            return false;
        }
        const auto n = length > 1.e-12 ? delta * (1. / length) : Vector{0, 0, -1};
        const auto direction = n.scaled(inverse);
        x = x + direction * ((clearance - relative.minimum(n)) / direction.dot(direction));
        return true;
    }

    static bool witness(const std::array<Vector, 4> &vertices, Vector n)
    {
        const double square = n.dot(n);
        if (!(square > 1.e-24))
        {
            return false;
        }
        const double margin = std::sqrt(square) * 1.0000001;
        for (auto x : vertices)
        {
            if (x.dot(n) < margin)
            {
                return false;
            }
        }
        return true;
    }

    bool certified(Vector from, Vector to) const
    {
        if (outside(from, to))
        {
            return true;
        }
        const auto a = Relative::stretch(start, from, inverse);
        const auto b = Relative::stretch(finish, to, inverse);
        const std::array<Vector, 4> hull{a.a, a.b, b.a, b.b};
        // 若最短矢量在一条棱或一个面上，法向必能在该棱的投影或该面的法线中找到。
        for (int i = 0; i < 4; ++i)
        {
            if (witness(hull, hull[i]))
            {
                return true;
            }
            for (int j = 0; j < i; ++j)
            {
                if (witness(hull, Relative{hull[i], hull[j]}.centerDelta()))
                {
                    return true;
                }
            }
            const auto u = hull[i];
            const auto v = hull[(i + 1) % 4];
            const auto w = hull[(i + 2) % 4];
            const auto normal = (v - u).cross(w - u);
            if (witness(hull, normal * (normal.dot(u) < 0 ? -1. : 1.)))
            {
                return true;
            }
        }
        return false;
    }

    Vector fallbackNormal(const Relative &before, Vector step, Vector velocity) const
    {
        const Vector axis = before.a - before.b;
        const double axisSq = axis.dot(axis);
        for (const Vector candidate : {step.scaled(inverse), velocity.scaled(inverse)})
        {
            const Vector perp = axisSq > 1.e-24 ? candidate - axis * (candidate.dot(axis) / axisSq) : candidate;
            const double size = perp.norm();
            if (std::isfinite(size) && size > 1.e-12)
            {
                return perp * (1. / size);
            }
        }
        if (!(axisSq > 1.e-24))
        {
            return {1., 0., 0.};
        }
        const auto basis = axis.x * axis.x < .5 * axisSq ? Vector{1., 0., 0.} : Vector{0., 1., 0.};
        const auto perp = axis.cross(basis);
        return perp * (1. / perp.norm());
    }

    bool project(Vector from, Vector &to, Vector &velocity) const
    {
        if (outside(from, to))
        {
            return false;
        }
        const auto before = Relative::stretch(start, from, inverse);
        const auto after = Relative::stretch(finish, to, inverse);
        const auto delta = before.centerDelta();
        const double length = delta.norm();
        auto n = std::isfinite(length) && length > 1.e-12
            ? delta * (1. / length)
            : fallbackNormal(before, to - from, velocity);
        double end = after.minimum(n);
        if (end >= 1.000001)
        {
            return false;
        }
        // 对于共旋系线性运动，归一化相对向量是四个端点差的凸组合，公共支撑半空间即为全程证书。
        const auto final = after.centerDelta();
        const double size = final.norm();
        if (size > 1.e-10 && before.minimum(final) >= size * 1.0000001)
        {
            if (size >= 1.000001)
            {
                return false;
            }
            n = final * (1. / size);
            end = after.minimum(n);
        }
        else
        {
            Support support{before, after, n, end};
            support.improve();
            n = support.normal;
            end = support.margin;
            if (end >= 1.000001)
            {
                return false;
            }
        }
        const auto gradient = n.scaled(inverse);
        const double square = gradient.dot(gradient);
        const auto correction = gradient * ((clearance - end) / square);
        to = to + correction;
        const double t = before.parameter();
        const auto motion = finish.at(t) - start.at(t);
        const auto relative = velocity - motion;
        const auto tangent = relative - gradient * (relative.dot(gradient) / square);
        velocity = motion + tangent * .83 + gradient * (std::max(0., relative.dot(gradient)) / square);
        return true;
    }
};
} // namespace zenith::fabric
