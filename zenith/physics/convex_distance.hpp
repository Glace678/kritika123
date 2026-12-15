// 【模块职责】为两个自有场景凸块计算 GJK 距离上下界、最近支撑点和分离轴，供连续碰撞安全推进。
// 【上游入口与下游输出】每个时间切片给出不可变局部顶点与两组世界位姿，不读写图形或网络状态。
// 【线程模型与不变量】仅用四点固定单纯形；上界是当前凸组合，推进只能用支撑平面的保守下界。
// 【安全修改指南（供人类与轻量 AI 阅读）】退化单纯形降到低维子面处理，不能把迭代预算耗尽当成分离。
#pragma once
#include "vectors.hpp"
#include <array>
#include <limits>
#include <span>

namespace zenith::geometry
{
using physics::Vector;
using physics::Rotation;

struct Convex
{
    std::span<const Vector> points;
    Vector center;
    Rotation attitude;

    Vector support(Vector direction) const
    {
        const auto local = attitude.inverse().apply(direction);
        auto best = points.front();
        double largest = best.dot(local);
        for (auto point : points.subspan(1))
        {
            const double candidate = point.dot(local);
            if (candidate > largest)
            {
                best = point;
                largest = candidate;
            }
        }
        return center + attitude.apply(best);
    }
};

struct Pair
{
    Vector a;
    Vector b;
    Vector delta;

    static Pair along(const Convex &left, const Convex &right, Vector direction)
    {
        const Vector x = left.support(direction);
        const Vector y = right.support(direction * -1);
        return {x, y, x - y};
    }
};

using Weights = std::array<double, 4>;

struct Simplex
{
    std::array<Pair, 4> points{};
    unsigned count = 0;

    // 求选定仿射子面的正交投影。若权重落在子面外，该候选由更低维子面取代。
    bool candidate(unsigned mask, Weights &weights) const
    {
        unsigned ids[4]{};
        unsigned size = 0;
        for (unsigned i = 0; i < count; ++i)
        {
            if (mask & (1u << i))
            {
                ids[size++] = i;
            }
        }
        const Vector origin = points[ids[0]].delta;
        const Vector a = points[ids[1]].delta - origin;
        const Vector b = points[ids[2]].delta - origin;
        const Vector c = points[ids[3]].delta - origin;
        const Vector rhs = origin * -1.;
        if (size == 2)
        {
            const double denominator = a.dot(a);
            if (!(denominator > 0))
            {
                return false;
            }
            weights[ids[1]] = rhs.dot(a) / denominator;
        }
        if (size == 3)
        {
            const Vector n = a.cross(b);
            const double denominator = n.dot(n);
            if (!(denominator > 0))
            {
                return false;
            }
            weights[ids[1]] = rhs.cross(b).dot(n) / denominator;
            weights[ids[2]] = a.cross(rhs).dot(n) / denominator;
        }
        if (size == 4)
        {
            Vector result{};
            if (!physics::Columns{a, b, c}.solve(rhs, result))
            {
                return false;
            }
            weights[ids[1]] = result.x;
            weights[ids[2]] = result.y;
            weights[ids[3]] = result.z;
        }
        weights[ids[0]] = 1. - weights[0] - weights[1] - weights[2] - weights[3];
        return *std::min_element(weights.begin(), weights.end()) >= 0;
    }

    // 最近组合的微小向量会放大切向消去误差。三点近场直接用该面的叉积，
    // 两点近场则将组合向量重新投到连线的正交补，避免把 10⁻⁹ 米间距放大成切向假穿透。
    Vector axis(Vector closest) const
    {
        Vector direction = closest;
        if (count == 3)
        {
            const auto a = points[1].delta - points[0].delta;
            const auto b = points[2].delta - points[0].delta;
            direction = a.cross(b);
        }
        if (count == 2)
        {
            const auto segment = points[1].delta - points[0].delta;
            direction = segment.cross(closest).cross(segment);
        }
        const double length = direction.norm();
        if (!(length > 0))
        {
            return closest * (1. / closest.norm());
        }
        return direction * ((direction.dot(closest) < 0. ? -1. : 1.) / length);
    }

    Pair reduce()
    {
        Weights accepted{};
        double best = std::numeric_limits<double>::infinity();
        for (unsigned mask = 1; mask < (1u << count); ++mask)
        {
            Weights weights{};
            if (!candidate(mask, weights))
            {
                continue;
            }
            Vector point{};
            for (unsigned k = 0; k < count; ++k)
            {
                point = point + points[k].delta * weights[k];
            }
            const double squared = point.dot(point);
            if (squared < best)
            {
                best = squared;
                accepted = weights;
            }
        }
        Pair closest{};
        unsigned kept = 0;
        for (unsigned k = 0; k < count; ++k)
        {
            if (accepted[k] > 0)
            {
                const auto &item = points[k];
                closest.a = closest.a + item.a * accepted[k];
                closest.b = closest.b + item.b * accepted[k];
                closest.delta = closest.delta + item.delta * accepted[k];
                points[kept++] = item;
            }
        }
        count = kept;
        return closest;
    }
};

struct Distance
{
    double lower = 0;
    double upper = 0;
    Vector normal{};
    Vector point{};
    unsigned iterations = 0;
};

inline Distance distance(const Convex &a, const Convex &b, double tolerance)
{
    Vector axis = a.center - b.center;
    if (axis.dot(axis) < 1.e-26)
    {
        axis = {1, 0, 0};
    }
    Simplex simplex;
    simplex.points[simplex.count++] = Pair::along(a, b, axis * -1);
    Distance result{};
    result.normal = axis * (1. / axis.norm());
    result.lower = std::max(0., simplex.points[0].delta.dot(result.normal));
    for (unsigned iteration = 1; iteration <= 48; ++iteration)
    {
        const auto current = simplex.reduce();
        result.iterations = iteration;
        result.point = (current.a + current.b) * .5;
        result.upper = current.delta.norm();
        if (result.upper < tolerance)
        {
            result.lower = 0;
            if (result.normal.norm() < .5)
            {
                result.normal = axis * (1. / axis.norm());
            }
            return result;
        }
        const Vector normal = simplex.axis(current.delta);
        const auto next = Pair::along(a, b, normal * -1.);
        const double lower = next.delta.dot(normal);
        if (lower > result.lower)
        {
            result.lower = std::max(0., lower);
            result.normal = normal;
        }
        if (result.upper - result.lower <= tolerance || simplex.count >= 4)
        {
            return result;
        }
        simplex.points[simplex.count++] = next;
    }
    return result;
}
} // namespace zenith::geometry
