// 【模块职责】让本地演示道场的真实动画轨迹触发道具破碎与角色关节反馈。
// 【上游入口与下游输出】Room 单写推进消耗当拍的一条运动段，输出接触、碎片和关节状态。
// 【线程模型与不变量】每拍最多入队一次；既有定时演示模式与新互动场景互斥。
// 【安全修改指南】此接口仅为原创本地场景，不接入线上伤害、商业模型或原版协议。
#pragma once
#include "solid.hpp"
#include "textile.hpp"
#include "ultra.h"

namespace ultra
{
constexpr float swingSkin = .035f;
constexpr float boneRadius = .09f;
constexpr float inverseJointInertia = 2.f;
constexpr double pillarInset = .95;
constexpr uint32_t propContact = 1;
constexpr uint32_t bodyContact = 2;
constexpr uint32_t uncertainContact = 3;

inline Site site(V v)
{
    return {v.x, v.y, v.z};
}

inline bool scenePoint(const double point[3])
{
    return point && std::all_of(point, point + 3, [](double value) {
        return std::abs(value) <= 16.;
    });
}

inline V world(const double point[3])
{
    return {float(point[0]), float(point[1]), float(point[2])};
}

inline void coordinates(double out[3], V input)
{
    out[0] = input.x;
    out[1] = input.y;
    out[2] = input.z;
}

struct SwingHit
{
    double fraction = 2.;
    double uncertainty = 2.;
    uint32_t kind = 0;
    uint32_t doll = 0;
    uint32_t joint = 0;

    void consider(const zenith::geometry::Sweep &hit, uint32_t role, uint32_t actor, uint32_t bone)
    {
        if (hit.status < 0)
        {
            uncertainty = std::min(uncertainty, hit.fraction);
        }
        if (hit.status == 1 && hit.fraction < fraction)
        {
            fraction = hit.fraction;
            kind = role;
            doll = actor;
            joint = bone;
        }
    }
};

struct SwingScene
{
    V pillar{};
    FractureBox box{};
    V from{}, to{};
    float strength = 0;
    bool bound = false;
    bool pending = false;
    KpuSwingFrame last{};

    bool place(V center, Site dimensions)
    {
        if (!finite(center) || !fitHalf(dimensions) || !sceneMargins(center, dimensions))
        {
            return false;
        }
        pillar = center;
        box = {dimensions, dimensions * pillarInset};
        bound = true;
        return true;
    }

    static bool fitHalf(Site p)
    {
        constexpr double lower = .15, upper = 1.25;
        return p.x >= lower && p.x <= upper && p.y >= lower && p.y <= upper && p.z >= lower && p.z <= upper;
    }

    static bool sceneMargins(V c, Site h)
    {
        return c.x - h.x >= .4 && c.x + h.x <= 12.3 &&
               c.y - h.y >= .05 && c.y + h.y <= 6. &&
               c.z - h.z >= .4 && c.z + h.z <= 12.3;
    }

    bool enqueue(V a, V b, float impulse)
    {
        constexpr float maxTravel = 4.f, maxImpulse = 24.f;
        const float scale = mag2(b - a);
        if (pending || !finite(a) || !finite(b) || !(scale > 0 && scale <= maxTravel * maxTravel) ||
            !(impulse > 0 && impulse <= maxImpulse))
        {
            return false;
        }
        from = a;
        to = b;
        strength = impulse;
        pending = true;
        return true;
    }

    void considerPillar(SwingHit &hit, const zenith::geometry::Travel &motion) const
    {
        using namespace zenith::geometry;
        const auto corners = boxVertices(box.half);
        const Travel fixed{corners, site(pillar), {}, {}, {}, corners.front().norm()};
        hit.consider(sweep(motion, fixed, swingSkin), propContact, 0, 0);
    }

    static void considerRig(SwingHit &hit, const zenith::geometry::Travel &motion,
                            const Mannequin &rig, uint32_t index)
    {
        using namespace zenith::geometry;
        for (uint32_t joint = 1; joint < J; ++joint)
        {
            const Site origin = site(rig.bone[Mannequin::parent[joint]].p);
            const Site line[] = {{}, site(rig.bone[joint].p) - origin};
            const Travel limb{line, origin, {}, {}, {}, line[1].norm()};
            hit.consider(sweep(motion, limb, swingSkin + boneRadius), bodyContact, index, joint);
        }
    }

    void act(Solid &blocks, Mannequin (&rig)[R], Random &random)
    {
        last = {};
        if (!pending)
        {
            return;
        }
        pending = false;
        const Site zero{};
        const zenith::geometry::Travel motion{{&zero, 1}, site(from), site(to - from), {}, {}, 0};
        SwingHit hit;
        if (!blocks.block.broken)
        {
            considerPillar(hit, motion);
        }
        for (uint32_t doll = 0; doll < R; ++doll)
        {
            considerRig(hit, motion, rig[doll], doll);
        }
        // 更早的未决几何不得当作确定落空，也不允许穿过去产生第二个结果。
        if (hit.uncertainty <= 1. && hit.uncertainty <= hit.fraction)
        {
            last.kind = uncertainContact;
            last.fraction = hit.uncertainty;
            return;
        }
        if (!hit.kind)
        {
            return;
        }
        const V point = from + (to - from) * float(hit.fraction);
        const V impulse = unit(to - from) * strength;
        writeContact(hit, point, impulse);
        if (hit.kind == propContact)
        {
            blocks.impact(pillar, impulse, random, box);
        }
        else
        {
            applyJoint(rig[hit.doll], hit.joint, point, impulse);
        }
    }

    void writeContact(const SwingHit &hit, V point, V impulse)
    {
        last.kind = hit.kind;
        last.doll = hit.doll;
        last.joint = hit.joint;
        last.fraction = hit.fraction;
        coordinates(last.point, point);
        coordinates(last.impulse, impulse);
    }

    void applyJoint(Mannequin &rig, uint32_t joint, V point, V impulse)
    {
        const V anchor = rig.bone[Mannequin::parent[joint]].p;
        const V angular = cross(point - anchor, impulse);
        rig.bone[joint].omega += angular * inverseJointInertia;
        coordinates(last.anchor, anchor);
        coordinates(last.angularImpulse, angular);
    }

    void observe(const Solid &blocks, const Mannequin (&rig)[R], uint32_t tick)
    {
        last.tick = tick;
        last.pieces = blocks.active - B;
        if (last.kind == bodyContact)
        {
            const auto &limb = rig[last.doll].bone[last.joint];
            coordinates(last.omega, limb.omega);
            coordinates(last.rotation + 1, limb.q.a);
            last.rotation[0] = limb.q.s;
        }
    }
};
} // namespace ultra
