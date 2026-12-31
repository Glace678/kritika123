// 【模块职责】把刚体世界坐标的速度和旧冲量变到局部正交基，投影后还原世界切向量。
// 【上游入口与下游输出】旧单精度路径仅供 contact_check.cpp 负面对照；两个生产房间使用 surface_frame.hpp。
// 【线程模型与不变量】房间步进线程独占每一对接触，历史冲量须来自相同的接触键。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更基矢或摩擦率后复跑 tools/zenith_physics_tests/verify.py。
#pragma once
#include "math3.hpp"
#include "../zenith/physics/contact.hpp"
#include <algorithm>
#include <cmath>
#include <limits>

namespace body
{
inline V safeUnitNormal(V v)
{
    constexpr V kFallback{0.f, 1.f, 0.f};
    if (!finite(v))
    {
        return kFallback;
    }
    const float m = std::max({std::abs(v.x), std::abs(v.y), std::abs(v.z)});
    if (!(m > 0.f) || !std::isfinite(m))
    {
        return kFallback;
    }
    const V scaled{v.x / m, v.y / m, v.z / m};
    const float len = std::sqrt(mag2(scaled));
    if (!(len > 0.f) || !std::isfinite(len))
    {
        return kFallback;
    }
    const V n = scaled * (1.f / len);
    return finite(n) ? n : kFallback;
}

inline double dotDouble(V a, V b)
{
    return double(a.x) * double(b.x) + double(a.y) * double(b.y) + double(a.z) * double(b.z);
}

struct ContactFrame
{
    V across;
    V alongPlane;

    // 法向 normal 与基矢均无量纲；按较小投影轴选基，避开平行向量的叉积奇点。
    static ContactFrame from(V normal)
    {
        const V n = safeUnitNormal(normal);
        const V axis = std::abs(n.x) < .8f ? along(0) : along(1);
        const V first = safeUnitNormal(cross(n, axis));
        const V second = safeUnitNormal(cross(n, first));
        if (!finite(first) || !finite(second))
        {
            return {{1.f, 0.f, 0.f}, {0.f, 0.f, 1.f}};
        }
        return {first, second};
    }

    // velocity [m/s]；compression 和 shear 是累计接触冲量 [N·s]，返回实际增量 [N·s]。
    V update(V normal, V velocity, double stepMass, float &compression, V &shear) const
    {
        using zenith::physics::ContactVector;
        constexpr double friction = .55;
        constexpr double kMaxImpulse = 0.125 * double(std::numeric_limits<float>::max());
        if (!std::isfinite(compression))
        {
            compression = 0.f;
        }
        if (!finite(shear))
        {
            shear = {0.f, 0.f, 0.f};
        }
        if (!finite(normal) || !finite(velocity) || !std::isfinite(stepMass) ||
            !(stepMass > 0.0) || !finite(across) || !finite(alongPlane))
        {
            return {0.f, 0.f, 0.f};
        }
        const V n = safeUnitNormal(normal);
        const ContactVector prior{double(compression), dotDouble(shear, across), dotDouble(shear, alongPlane)};
        const ContactVector speed{dotDouble(velocity, n), dotDouble(velocity, across), dotDouble(velocity, alongPlane)};
        const auto next = zenith::physics::contactSweep(speed, prior, stepMass, friction);
        if (!std::isfinite(next.normal) || !std::isfinite(next.across) || !std::isfinite(next.along))
        {
            return {0.f, 0.f, 0.f};
        }
        double nComp = next.normal;
        double aComp = next.across;
        double lComp = next.along;
        const double peak = std::max({std::abs(nComp), std::abs(aComp), std::abs(lComp)});
        if (peak > kMaxImpulse)
        {
            const double scale = kMaxImpulse / peak;
            nComp *= scale;
            aComp *= scale;
            lComp *= scale;
        }
        const float nextComp = float(nComp);
        const V tangent = across * float(aComp) + alongPlane * float(lComp);
        const V delta = n * (nextComp - compression) + (tangent - shear);
        if (!std::isfinite(nextComp) || !finite(tangent) || !finite(delta))
        {
            return {0.f, 0.f, 0.f};
        }
        compression = nextComp;
        shear = tangent;
        return delta;
    }
};
} // namespace body
