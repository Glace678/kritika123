// 【模块职责】把刚体世界坐标的速度和旧冲量变到局部正交基，投影后还原世界切向量。
// 【上游入口与下游输出】旧单精度路径仅供 contact_check.cpp 负面对照；两个生产房间使用 surface_frame.hpp。
// 【线程模型与不变量】房间步进线程独占每一对接触，历史冲量须来自相同的接触键。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更基矢或摩擦率后复跑 tools/zenith_physics_tests/verify.py。
#pragma once
#include "math3.hpp"
#include "../zenith/physics/contact.hpp"

namespace body
{
struct ContactFrame
{
    V across;
    V alongPlane;

    // 法向 normal 与基矢均无量纲；按较小投影轴选基，避开平行向量的叉积奇点。
    static ContactFrame from(V normal)
    {
        const V axis = std::abs(normal.x) < .8f ? along(0) : along(1);
        const V first = unit(cross(normal, axis));
        return {first, unit(cross(normal, first))};
    }

    std::array<double, 3> components(V normal, V world) const
    {
        return {dot(normal, world), dot(across, world), dot(alongPlane, world)};
    }

    // velocity [m/s]；compression 和 shear 是累计接触冲量 [N·s]，返回实际增量 [N·s]。
    V update(V normal, V velocity, double stepMass, float &compression, V &shear) const
    {
        using zenith::physics::ContactVector;
        constexpr double friction = .55;
        const ContactVector prior{compression, dot(shear, across), dot(shear, alongPlane)};
        const ContactVector speed{dot(velocity, normal), dot(velocity, across), dot(velocity, alongPlane)};
        const auto next = zenith::physics::contactSweep(speed, prior, stepMass, friction);
        const V tangent = across * float(next.across) + alongPlane * float(next.along);
        const V delta = normal * (float(next.normal) - compression) + (tangent - shear);
        compression = float(next.normal);
        shear = tangent;
        return delta;
    }
};
} // namespace body
