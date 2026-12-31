// 【模块职责】为随时间平移、旋转的场景凸体执行双体保守推进，返回归一化首次接触时间。
// 【上游入口与下游输出】主房间高速邻近对、既有墙面查询及 kpu_hull_sweep 共同使用同一距离核。
// 【线程模型与不变量】局部顶点只读，线速度与转角均按本次时段换算。遇数值不确定明确返回未裁决。
// 【安全修改指南（供人类与轻量 AI 阅读）】不允许只看两端是否重叠；必须保留负间隙、角运动界和外离样本。
#pragma once
#include "convex_distance.hpp"
#include "rotation.hpp"

namespace zenith::geometry
{
struct Travel
{
    std::span<const Vector> local;
    Vector center;
    Vector delta;
    Rotation start;
    Vector turn;
    double radius;

    Convex at(double fraction) const
    {
        const auto attitude = physics::exponential(turn * fraction) * start;
        return {local, center + delta * fraction, attitude.normalized()};
    }
};

inline Vector logTurn(Rotation relative)
{
    if (relative.scalar < 0)
    {
        relative.scalar = -relative.scalar;
        relative.axis = relative.axis * -1.;
    }
    const double sine = relative.axis.norm();
    if (sine < 1.e-12)
    {
        return relative.axis * 2.;
    }
    return relative.axis * (2 * std::atan2(sine, relative.scalar) / sine);
}

struct Sweep
{
    int status = -1;
    double fraction = 0;
    Vector normal{};
    Vector point{};
    double lower = 0;
    double upper = 0;
    unsigned advances = 0;
    unsigned gjk = 0;
};

struct SweepBounds
{
    Vector relative{};
    double angular = 0;
    double speed = 0;
    double epsilon = 0;
};

inline bool isValidTravel(const Travel &travel)
{
    if (travel.local.empty() || !isFiniteVector(travel.center) || !isFiniteVector(travel.delta) ||
        !isFiniteVector(travel.turn) || !isFiniteRotation(travel.start) ||
        !std::isfinite(travel.radius) || travel.radius < 0.)
    {
        return false;
    }
    const double normSquared = travel.start.norm2();
    if (!std::isfinite(normSquared) || !(normSquared > 0))
    {
        return false;
    }
    for (const Vector &point : travel.local)
    {
        if (!isFiniteVector(point))
        {
            return false;
        }
    }
    return true;
}

inline bool computeSweepBounds(const Travel &a, const Travel &b, double skin, SweepBounds &out)
{
    if (!isValidTravel(a) || !isValidTravel(b) || !std::isfinite(skin) || skin < 0.)
    {
        return false;
    }
    out.relative = a.delta - b.delta;
    out.angular = a.turn.norm() * a.radius + b.turn.norm() * b.radius;
    out.speed = out.relative.norm() + out.angular;
    const double scale = 1. + a.center.maxAbs() + b.center.maxAbs() + a.radius + b.radius + out.speed;
    out.epsilon = std::max(1.e-12, 128 * std::numeric_limits<double>::epsilon() * scale);
    return isFiniteVector(out.relative) && std::isfinite(out.angular) && std::isfinite(out.speed) &&
           std::isfinite(scale) && std::isfinite(out.epsilon);
}

inline bool advanceSweepStep(const SweepBounds &bounds, Vector normal, double skin,
                             unsigned step, Sweep &result)
{
    const double remaining = 1 - result.fraction;
    const double closure = std::max(0., -bounds.relative.dot(normal)) + bounds.angular;
    const double gap = result.lower - skin;
    if (!std::isfinite(closure) || !std::isfinite(gap))
    {
        result.status = -1;
        return false;
    }
    if (gap > remaining * closure || bounds.speed == 0)
    {
        result.status = 0;
        result.fraction = 1;
        return false;
    }
    const double dt = step < 12 ? gap / bounds.speed : gap / closure;
    if (!(dt > 0 && result.fraction + dt > result.fraction))
    {
        return false;
    }
    result.fraction = std::min(1., result.fraction + dt);
    return true;
}

// A、B 两点的相对平移与两端圆周位移之和是形状间距的 Lipschitz 界。
// 当几何近乎擦边时，再用当前支撑平面证明剩余区间不可能相交或安全推进更多。
inline Sweep sweep(const Travel &a, const Travel &b, double skin)
{
    SweepBounds bounds{};
    if (!computeSweepBounds(a, b, skin, bounds))
    {
        return {};
    }
    Sweep result{};
    for (unsigned i = 0; i < 96; ++i)
    {
        const auto d = distance(a.at(result.fraction), b.at(result.fraction), bounds.epsilon);
        result.gjk += d.iterations;
        result.advances = i + 1;
        if (!isValidDistance(d))
        {
            result.status = -1;
            return result;
        }
        if (i == 0 || d.upper > 4 * bounds.epsilon)
        {
            result.normal = d.normal;
        }
        result.point = d.point;
        result.lower = std::max(0., d.lower - bounds.epsilon);
        result.upper = d.upper;
        if (d.upper <= skin + 4 * bounds.epsilon)
        {
            result.status = 1;
            return result;
        }
        if (result.lower <= skin || !advanceSweepStep(bounds, d.normal, skin, i, result))
        {
            return result;
        }
    }
    return result;
}

inline std::array<Vector, 8> boxVertices(Vector half)
{
    std::array<Vector, 8> values;
    for (int i = 0; i < 8; ++i)
    {
        values[i] = {i & 1 ? half.x : -half.x,
                     i & 2 ? half.y : -half.y,
                     i & 4 ? half.z : -half.z};
    }
    return values;
}
} // namespace zenith::geometry
