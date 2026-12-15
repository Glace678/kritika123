// 【模块职责】对实际骨架的二十条选中父链实施共旋惯性姿态偏转与 SO(3) 比例微分回正。
// 【上游入口与下游输出】由 kpu_rig_step 提交目标和外部扰动，输出保持各段长度的世界标记、姿态和力矩。
// 【线程模型与不变量】每个虚拟角色只有一个写者；单步 1/240 秒。整身后序检查失败不改变历史。
// 【安全修改指南（供人类与轻量 AI 阅读）】祖先拓扑须由真实绑定表确认；不通过姿态反推装备、碰撞或命中。
#pragma once
#include "../../engine_physics_next/zenith_pose_types.h"
#include "swept_body.hpp"
#include "sweep.hpp"
#include <cstdint>

namespace zenith::posture
{
using physics::Vector;
using physics::Rotation;
using geometry::logTurn;
using fabric::read;
using fabric::write;
constexpr int count = KPU_FABRIC_MARKERS;
constexpr double dt = fabric::tick;
constexpr int parents[count]{
    -1, 0, 1, 2, 3, 4, 4, 6, 7, 8, 4, 10, 11, 12, 1, 14, 15, 1, 17, 18,
};

inline void quaternion(double *dst, Rotation q)
{
    dst[0] = q.scalar;
    write(dst + 1, q.axis);
}

inline bool accepted(const KpuRigConfig &config)
{
    const double rate = config.angular_rate;
    const double damping = config.damping_ratio;
    if (!(rate >= 6 && rate <= 48 && damping >= .25 && damping <= 2))
    {
        return false;
    }
    for (double value : config.inertia)
    {
        if (!(value >= .0001 && value <= 100))
        {
            return false;
        }
    }
    return true;
}

struct Targets
{
    std::array<Rotation, count> world;

    bool prepare(const KpuRigPose &pose, const KpuRigConfig &config, bool initial)
    {
        fabric::Body check;
        if (!check.fit(pose.source))
        {
            return false;
        }
        for (int i = 0; i < count; ++i)
        {
            const auto *data = pose.wxyz[i];
            const Rotation q{*data, read(data + 1)};
            const auto push = read(pose.impulse[i]);
            const double magnitude = push.norm();
            if (!(std::abs(q.norm2() - 1.) <= 1.e-6 && magnitude <= 60. * config.inertia[i]))
            {
                return false;
            }
            if (initial && (push.x != 0 || push.y != 0 || push.z != 0))
            {
                return false;
            }
            world[i] = q.normalized();
        }
        return true;
    }
};

struct Response
{
    Vector torque;
    Vector applied;
    double energy;
};

struct Joint
{
    Rotation offset{};
    Vector velocity{};

    bool step(const KpuRigConfig &config, int i, Rotation parent, Vector impulse, Response &response)
    {
        // q_phys = offset · q_anim。因此 log(q_anim · q_phys⁻¹) = log(offset⁻¹)。
        const auto error = logTurn(offset.inverse());
        const double inertia = config.inertia[i];
        const double rate = config.angular_rate;
        const double stiffness = rate * rate;
        const double friction = 2. * rate * config.damping_ratio;
        const auto kick = parent.inverse().apply(impulse) * (1. / inertia);
        const auto before = velocity;
        // 只对阻尼做隐式求解。速度是相对于父坐标中随动画运输的朝向，不将目标本身的旋转当作误差。
        velocity = (before + kick + error * (dt * stiffness)) * (1. / (1. + dt * friction));
        if (!(velocity.norm() <= 200.))
        {
            return false;
        }
        const auto torque = (error * stiffness - velocity * friction) * inertia;
        offset = (physics::exponential(velocity * dt) * offset).normalized();
        if (!(offset.scalar > 1.e-4))
        {
            return false;
        }
        response.torque = parent.apply(torque);
        // 由实际速度变化扣除内部回正力矩，独立回算本步吸收的外部角冲量，而非回显传入向量。
        response.applied = parent.apply((velocity - before) * inertia - torque * dt);
        const auto angle = logTurn(offset);
        response.energy = .5 * inertia * (velocity.dot(velocity) + stiffness * angle.dot(angle));
        return std::isfinite(response.energy);
    }
};

struct Forward
{
    std::array<Rotation, count> rotation;
    std::array<Rotation, count> change;

    Rotation parent(int index) const
    {
        return parents[index] >= 0 ? rotation[parents[index]] : Rotation{};
    }

    void solve(int index, const KpuRigPose &pose, const Targets &targets, const Joint &joint, KpuRigFrame &out)
    {
        const int prior = parents[index];
        const Rotation transfer = prior < 0 ? Rotation{} : change[prior];
        const Rotation base = parent(index);
        auto delta = transfer;
        if (joint.offset.axis.maxAbs() != 0)
        {
            delta = (base * joint.offset * base.inverse() * transfer).normalized();
        }
        change[index] = delta;
        rotation[index] = (delta * targets.world[index]).normalized();
        if (prior >= 0)
        {
            const auto initial = read(pose.source.landmarks[prior]);
            const auto translated = read(out.driven.landmarks[prior]);
            if (transfer.axis.maxAbs() != 0 || (translated - initial).maxAbs() != 0)
            {
                const auto vector = read(pose.source.landmarks[index]) - initial;
                write(out.driven.landmarks[index], translated + transfer.apply(vector));
            }
        }
        quaternion(out.wxyz[index], rotation[index]);
        quaternion(out.offset[index], joint.offset);
        write(out.relative[index], joint.velocity);
    }
};

struct Controller
{
    KpuRigConfig config{};
    std::array<Joint, count> joints{};
    std::uint64_t tick = 0;

    bool bind(const KpuRigConfig &model, const KpuRigPose &initial)
    {
        Targets goals;
        if (!accepted(model) || !goals.prepare(initial, model, true))
        {
            return false;
        }
        config = model;
        return true;
    }

    int step(const KpuRigPose &pose, KpuRigFrame &out)
    {
        Targets goals;
        if (!goals.prepare(pose, config, false) || tick >= 86400 * KPU_FABRIC_HZ)
        {
            return -1;
        }
        auto next = joints;
        Forward body;
        KpuRigFrame frame{};
        frame.driven = pose.source;
        for (int index = 0; index < count; ++index)
        {
            Response response;
            if (!next[index].step(config, index, body.parent(index), read(pose.impulse[index]), response))
            {
                return -2;
            }
            body.solve(index, pose, goals, next[index], frame);
            write(frame.world_torque[index], response.torque);
            write(frame.applied[index], response.applied);
            frame.energy[index] = response.energy;
        }
        fabric::Body validation;
        if (!validation.fit(frame.driven))
        {
            return -3;
        }
        joints = next;
        frame.tick = ++tick;
        out = frame;
        return 1;
    }
};
} // namespace zenith::posture
