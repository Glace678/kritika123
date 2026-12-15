// 【模块职责】在给定足底运动下进行水平阻力的双向交换，以成对径向冲量表示下压挤水。
// 【上游入口与下游输出】由 kpu_water_stride 在浅水通量之前调用，返回足底反冲、作功和水面采样。
// 【线程模型与不变量】水平阻力按两质量隐式解算；径向挤水无净水平动量，外部作功另记。
// 【安全修改指南（供人类与轻量 AI 阅读）】不能把给定足迹等同实时角色动力学，不修改传入动画或存档。
#pragma once
#include "wading_path.hpp"
#include <numbers>

namespace zenith::water::wading
{
struct Contact
{
    Layer lake;
    Foot foot;
    KpuFootExchange &receipt;
    int selected = -1;
    int priority = -1;

    void drag(KpuWaterCell &cell, Vector relative, double factor)
    {
        const double scale = density * lake.spacing * lake.spacing;
        const double inverse = 1. / foot.mass + 1. / (scale * cell.h);
        // J = k (v脚' − v水')；k 冻结在本段接触前。相对动能损失非负。
        const double weight = factor / (1. + inverse * factor);
        const double x = weight * relative.x;
        const double z = weight * relative.z;
        const double beforeX = cell.hu;
        const double beforeZ = cell.hv;
        cell.hu += x / scale;
        cell.hv += z / scale;
        foot.velocity.x -= x / foot.mass;
        foot.velocity.z -= z / foot.mass;
        receipt.water_impulse[0] += scale * (cell.hu - beforeX);
        receipt.water_impulse[1] += scale * (cell.hv - beforeZ);
        const double work = x * relative.x + z * relative.z;
        receipt.drag_loss += work - .5 * inverse * (x * x + z * z);
    }

    void radial(int i, int stride, double budget, double desired)
    {
        if (!lake.across(i, stride, -1) || !lake.across(i, stride, 1))
        {
            return;
        }
        auto &left = lake.data[i - stride];
        auto &right = lake.data[i + stride];
        double &low = stride == 1 ? left.hu : left.hv;
        double &high = stride == 1 ? right.hu : right.hv;
        const double scale = density * lake.spacing * lake.spacing;
        const double inverse = (1. / left.h + 1. / right.h) / scale;
        const double relative = high / right.h - low / left.h;
        const double root = std::sqrt(relative * relative + 2. * inverse * budget);
        const double cap = relative > 0. ? 2. * budget / (root + relative) : (root - relative) / inverse;
        const double force = std::min(desired, cap);
        low -= force / scale;
        high += force / scale;
        receipt.radial_work += relative * force + .5 * inverse * force * force;
    }

    void observe(int i, Vector at, double speed, bool surface)
    {
        const double depth = lake.data[i].h;
        const double weber = density * speed * speed * (2. * foot.radius) / surfaceTension;
        const double froude = speed / std::sqrt(gravity * depth);
        const bool spray = surface && weber > 1. && froude > .06;
        const int rank = int(surface) + int(spray);
        if (priority < rank || (priority == rank && weber > receipt.weber))
        {
            selected = i;
            priority = rank;
            receipt.probe[0] = at.x;
            receipt.probe[2] = at.z;
            receipt.weber = weber;
            receipt.froude = froude;
            receipt.depth = depth;
            receipt.spray = spray;
        }
    }

    void couple(int i, const Exposure &touch)
    {
        auto &cell = lake.data[i];
        const Vector flow{cell.hu / cell.h, 0., cell.hv / cell.h};
        const Vector relative = foot.velocity - flow;
        const double speed = relative.norm();
        const double covered = lake.dt * touch.integral;
        const double area = std::numbers::pi * foot.radius * foot.radius;
        const double factor = .5 * density * area * covered;
        drag(cell, relative, factor * speed);
        const double downward = std::max(0., -relative.y);
        if (downward > 0.)
        {
            const double impulse = factor * downward * downward;
            const double work = impulse * downward;
            receipt.vertical_budget += work;
            radial(i, 1, .5 * work, .5 * impulse);
            radial(i, lake.width, .5 * work, .5 * impulse);
        }
        observe(i, foot.position + foot.delta * touch.at, speed, touch.surface);
        receipt.wet_seconds += lake.dt * touch.duration;
        receipt.covered_seconds += covered;
        ++receipt.contacts;
    }

    bool apply(const KpuFootPath &path)
    {
        if (!foot.begin(path, lake.dt))
        {
            return false;
        }
        Partition cuts;
        cuts.split(foot, lake);
        for (int k = 1; k < cuts.count; ++k)
        {
            const double low = cuts.fractions[k - 1];
            const double high = cuts.fractions[k];
            const int i = lake.locate(foot.position + foot.delta * (.5 * (low + high)));
            if (high > low && i >= 0 && lake.wet(i))
            {
                Exposure touch;
                touch.sample(low, high, foot.position.y, foot.delta.y, foot.radius, lake.data[i]);
                if (touch.integral > 0.)
                {
                    couple(i, touch);
                }
            }
        }
        receipt.body_impulse[0] = foot.mass * (foot.velocity.x - foot.initial.x);
        receipt.body_impulse[1] = foot.mass * (foot.velocity.z - foot.initial.z);
        return true;
    }
};

inline bool drive(Layer lake, const KpuFootPath *paths, unsigned count, KpuFootExchange *out)
{
    if (!(lake.spacing >= .01 && lake.spacing <= 100. && lake.dt >= 1. / 960. && lake.dt <= 1. / 15.))
    {
        return false;
    }
    const double wave = maxWave(lake.data, lake.width * lake.height);
    if (!(wave >= 0. && wave <= 1000.))
    {
        return false;
    }
    int probes[limit]{};
    for (unsigned i = 0; i < count; ++i)
    {
        Contact transaction{lake, {}, out[i]};
        if (!transaction.apply(paths[i]))
        {
            return false;
        }
        probes[i] = transaction.selected;
    }
    if (!advance(lake.data, lake.width, lake.height, lake.spacing, lake.dt, lake.mask))
    {
        return false;
    }
    for (unsigned i = 0; i < count; ++i)
    {
        lake.sample(probes[i], out[i]);
    }
    return true;
}
} // namespace zenith::water::wading
