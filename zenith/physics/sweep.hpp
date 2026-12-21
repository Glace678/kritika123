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

// A、B 两点的相对平移与两端圆周位移之和是形状间距的 Lipschitz 界。
// 当几何近乎擦边时，再用当前支撑平面证明剩余区间不可能相交或安全推进更多。
inline Sweep sweep(const Travel &a, const Travel &b, double skin)
{
    const Vector relative = a.delta - b.delta;
    const double angular = a.turn.norm() * a.radius + b.turn.norm() * b.radius;
    const double speed = relative.norm() + angular;
    const double scale = 1. + a.center.maxAbs() + b.center.maxAbs() + a.radius + b.radius + speed;
    const double epsilon = std::max(1.e-12, 128 * std::numeric_limits<double>::epsilon() * scale);
    Sweep result{};
    for (unsigned i = 0; i < 96; ++i)
    {
        const auto d = distance(a.at(result.fraction), b.at(result.fraction), epsilon);
        result.gjk += d.iterations;
        result.advances = i + 1;
        if (i == 0 || d.upper > 4 * epsilon)
        {
            result.normal = d.normal;
        }
        result.point = d.point;
        result.lower = std::max(0., d.lower - epsilon);
        result.upper = d.upper;
        if (d.upper <= skin + 4 * epsilon)
        {
            result.status = 1;
            return result;
        }
        if (result.lower <= skin)
        {
            return result;
        }
        const double remaining = 1 - result.fraction;
        const double closure = std::max(0., -relative.dot(d.normal)) + angular;
        const double gap = result.lower - skin;
        if (gap > remaining * closure || speed == 0)
        {
            result.status = 0;
            result.fraction = 1;
            return result;
        }
        const double dt = i < 12 ? gap / speed : gap / closure;
        if (!(dt > 0 && result.fraction + dt > result.fraction))
        {
            return result;
        }
        result.fraction = std::min(1., result.fraction + dt);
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
