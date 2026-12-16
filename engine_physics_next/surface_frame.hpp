// 【模块职责】保存超精房间的线和角速度，并将速度变换到接触正交基做圆锥投影。
// 【上游入口与下游输出】Solid::add 建基，relax 迭代后返回增量冲量；快照保留旧单精度前缀。
// 【线程模型与不变量】每房间独占；切向量、累计冲量和下一步的速度不经渲染精度回写。
// 【安全修改指南（供人类与轻量 AI 阅读）】复跑 360 方向滑行、热启动与墙角无增能对照。
#pragma once
#include "math3.hpp"
#include "../zenith/physics/contact.hpp"
#include "../zenith/physics/vectors.hpp"
#include <stdexcept>

namespace ultra
{
using Motion = zenith::physics::Vector;

inline Motion widen(V v)
{
    return {v.x, v.y, v.z};
}

inline V renderValue(Motion v)
{
    return {float(v.x), float(v.y), float(v.z)};
}

inline Motion capSpeed(Motion v, double limit)
{
    if (v.dot(v) > limit * limit)
    {
        return v * (limit / v.norm());
    }
    return v;
}

template <int Count> struct alignas(64) Rates
{
    alignas(64) double x[Count]{}, y[Count]{}, z[Count]{};

    Motion operator[](int i) const
    {
        return {x[i], y[i], z[i]};
    }

    void set(int i, Motion v)
    {
        x[i] = v.x;
        y[i] = v.y;
        z[i] = v.z;
    }

    // 单精度快照只供渲染或旧读者使用，不能恢复真实冲量积分。
    template<class Copy> void preview(Copy &copy) const
    {
        float converted[Count];
        for (const auto *array : {x, y, z})
        {
            for (int i = 0; i < Count; ++i)
            {
                converted[i] = float(array[i]);
            }
            copy(converted);
        }
    }
};

struct SurfaceFrame
{
    Motion normal;
    Motion across;
    Motion alongPlane;

    static Motion direction(Motion value)
    {
        const double length = value.norm();
        if (!(length > 0) || !std::isfinite(length))
        {
            throw std::domain_error("invalid contact direction");
        }
        return value * (1.0 / length);
    }

    static SurfaceFrame from(V outward)
    {
        const Motion n = direction(widen(outward));
        const Motion axis = widen(std::abs(n.x) < .8 ? along(0) : along(1));
        const Motion first = direction(n.cross(axis));
        return {n, first, direction(n.cross(first))};
    }

    std::array<double, 3> components(V arm) const
    {
        const Motion offset = widen(arm);
        return {normal.dot(offset), across.dot(offset), alongPlane.dot(offset)};
    }

    Motion tangent(Motion impulse) const
    {
        return impulse - normal * normal.dot(impulse);
    }

    // 输入 [m/s] 与 [kg]，累计冲量与输出均为 [N·s]。平动和角动量共用一次投影。
    Motion update(Motion relative, double stepMass, double &compression, Motion &shear) const
    {
        using zenith::physics::ContactVector;
        constexpr double friction = .55;
        const ContactVector prior{compression, shear.dot(across), shear.dot(alongPlane)};
        const ContactVector speed{relative.dot(normal), relative.dot(across), relative.dot(alongPlane)};
        const auto next = zenith::physics::contactSweep(speed, prior, stepMass, friction);
        const Motion corrected = across * next.across + alongPlane * next.along;
        const Motion delta = normal * (next.normal - compression) + (corrected - shear);
        compression = next.normal;
        shear = corrected;
        return delta;
    }
};
} // namespace ultra
