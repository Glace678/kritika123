// 【模块职责】让显式提供的旋转箱体与骨骼姿态参加原创场景碰撞。
// 【上游入口与下游输出】原生 C ABI 复用连续扫掠、闭合碎裂和力矩计算。
// 【线程模型与不变量】固定容量、局部事务；不创建 Room，不播种任何假骨骼。
// 【安全修改指南】箱体局部坐标与骨骼世界坐标不得混用；保持旧路径不变。
#pragma once
#include "kpu_authored_scene_v1.h"
#include "scene_swing.hpp"

namespace ultra::authored
{
using zenith::geometry::Travel;
using zenith::geometry::sweep;
using zenith::physics::Rotation;

inline Site point(const double p[3])
{
    return {p[0], p[1], p[2]};
}

inline void store(double p[3], Site v)
{
    p[0] = v.x;
    p[1] = v.y;
    p[2] = v.z;
}

inline Rotation rotation(const double q[4])
{
    return {q[0], {q[1], q[2], q[3]}};
}

inline bool isUnit(Rotation q)
{
    return std::abs(q.norm2() - 1.) <= 1.e-7;
}

struct Scene
{
    Site center;
    FractureBox box;
    Rotation attitude;
    std::array<Site, KPU_AUTHORED_JOINTS> pose{};
    Fracture block{};

    explicit Scene(const KpuAuthoredGeometry &source)
        : center(point(source.center)), box{point(source.half), point(source.half) * pillarInset},
          attitude(rotation(source.attitude))
    {
    }

    bool bind(const KpuAuthoredGeometry &source, const KpuAuthoredJoint *rig, uint32_t count)
    {
        const Rotation root = rotation(source.rig_attitude);
        if (!scenePoint(source.center) || !scenePoint(source.rig_origin) ||
            !isUnit(attitude) || !isUnit(root) || !SwingScene::fitHalf(box.half) || source.padding)
        {
            return false;
        }
        attitude = attitude.normalized();
        for (const Site corner : zenith::geometry::boxVertices(box.half))
        {
            if (!((center + attitude.apply(corner)).maxAbs() <= 16.))
            {
                return false;
            }
        }
        const auto orientation = root.normalized();
        const Site origin = point(source.rig_origin);
        for (uint32_t i = 0; i < count; ++i)
        {
            const auto &joint = rig[i];
            if (!scenePoint(joint.local_point) || !validJoint(joint, i))
            {
                return false;
            }
            pose[i] = origin + orientation.apply(point(joint.local_point));
            if (!(pose[i].maxAbs() <= 16.))
            {
                return false;
            }
            if (i && (pose[i] - pose[joint.parent]).norm() < .001)
            {
                return false;
            }
        }
        return true;
    }

    static bool validJoint(const KpuAuthoredJoint &joint, uint32_t id)
    {
        if (joint.padding)
        {
            return false;
        }
        if (!id)
        {
            return joint.parent == -1 && joint.radius == 0. && joint.inverse_inertia == 0.;
        }
        return joint.parent >= 0 && uint32_t(joint.parent) < id &&
            joint.radius >= .01 && joint.radius <= .25 &&
            joint.inverse_inertia > 0. && joint.inverse_inertia <= 10.;
    }

    SwingHit query(const Travel &motion, const KpuAuthoredJoint *rig, uint32_t count) const
    {
        SwingHit hit;
        if (!block.broken)
        {
            const auto corners = zenith::geometry::boxVertices(box.half);
            const Travel fixed{corners, center, {}, attitude, {}, corners.front().norm()};
            hit.consider(sweep(motion, fixed, swingSkin), propContact, 0, 0);
        }
        for (uint32_t i = 1; i < count; ++i)
        {
            const Site origin = pose[rig[i].parent];
            const Site line[] = {{}, pose[i] - origin};
            const Travel capsule{line, origin, {}, {}, {}, line[1].norm()};
            hit.consider(sweep(motion, capsule, swingSkin + rig[i].radius), bodyContact, 0, i);
        }
        return hit;
    }

    KpuAuthoredHit advance(const KpuAuthoredControl &control, const KpuAuthoredJoint *rig,
                           uint32_t count, Random &random)
    {
        const Site zero{};
        const Site from = point(control.from);
        const Site delta = point(control.to) - from;
        const Travel motion{{&zero, 1}, from, delta, {}, {}, 0.};
        const auto hit = query(motion, rig, count);
        KpuAuthoredHit out{};
        out.tick = control.tick;
        if (hit.uncertainty <= 1. && hit.uncertainty <= hit.fraction)
        {
            out.kind = uncertainContact;
            out.fraction = hit.uncertainty;
        }
        else if (hit.kind)
        {
            apply(out, hit, control, from, delta, rig, random);
        }
        if (block.broken)
        {
            out.shard_count = F;
        }
        return out;
    }

    void apply(KpuAuthoredHit &out, const SwingHit &hit, const KpuAuthoredControl &control,
               Site from, Site delta, const KpuAuthoredJoint *rig, Random &random)
    {
        const Site contact = from + delta * hit.fraction;
        const Site impulse = delta * (control.impulse / delta.norm());
        out.kind = hit.kind;
        out.joint = hit.joint;
        out.fraction = hit.fraction;
        store(out.point, contact);
        store(out.impulse, impulse);
        if (hit.kind == bodyContact)
        {
            const auto &limb = rig[hit.joint];
            const Site anchor = pose[limb.parent];
            const Site torque = (contact - anchor).cross(impulse);
            store(out.anchor, anchor);
            store(out.torque, torque);
            store(out.angular_delta, torque * limb.inverse_inertia);
        }
        else if (control.impulse >= 5.)
        {
            block.split(random, box);
        }
    }

    void exportShards(KpuAuthoredShard *out) const
    {
        for (int i = 0; i < F; ++i)
        {
            out[i] = {};
            if (!block.broken)
            {
                continue;
            }
            const Shard &piece = block.pieces[i];
            out[i].vertices = piece.n;
            out[i].triangles = piece.t;
            for (int j = 0; j < piece.n; ++j)
            {
                const Site local = widen(piece.rest) + widen(piece.verts[j]);
                store(out[i].xyz[j], center + attitude.apply(local));
            }
            for (int j = 0; j < piece.t; ++j)
            {
                std::copy_n(piece.triangles[j], 3, out[i].faces[j]);
            }
        }
    }
};

inline bool controlsValid(const KpuAuthoredControl *steps, uint32_t count)
{
    uint32_t last = 0;
    for (uint32_t i = 0; i < count; ++i)
    {
        const auto &step = steps[i];
        if (step.tick <= last || step.padding || !scenePoint(step.from) || !scenePoint(step.to) ||
            !(step.impulse > 0. && step.impulse <= 24.))
        {
            return false;
        }
        const double length = (point(step.to) - point(step.from)).norm();
        if (!(length >= .0001 && length <= 4.))
        {
            return false;
        }
        last = step.tick;
    }
    return true;
}
} // namespace ultra::authored
