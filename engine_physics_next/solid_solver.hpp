// 【模块职责】刚体接触岛的冲量、能量验证与睡眠。
// 【上游入口与下游输出】Solid::step 在碰撞列表完整后求解；保持能量与积累冲量契约。
// 【线程模型与不变量】单线程持有房间；保留原标量执行顺序，不在子步分配。
// 【安全修改指南】运行正常 ultra / ultra_check；对照固定两房轨迹、计数和零分配。
#pragma once
#include "solid.hpp"

namespace ultra
{
inline void Solid::impulse(int a, V arm, Motion d)
{
    v.set(a, v[a] + d * massInv[a]);
    w.set(a, w[a] + widen(arm).cross(d) * inertia[a]);
}

inline void Solid::impulse(const Contact &c, Motion d)
{
    impulse(c.a, c.arm, d);
    if (c.b >= 0)
    {
        impulse(c.b, c.armB, d * -1);
    }
}

// 位置冲量不写 v 或 w。把法向穿透拆到整个接触岛，避免四个接触点反复推同一物体。
inline void Solid::splitPosition()
{
    XYZ<bodies> shift{};
    for (int pass = 0; pass < 4; ++pass)
    {
        for (int j = 0; j < count; ++j)
        {
            auto &c = list[j];
            const V other = c.b < 0 ? V{} : shift[c.b];
            const float mass = massInv[c.a] + (c.b < 0 ? 0.f : massInv[c.b]);
            const float gap = dot(c.n, shift[c.a] - other);
            const float target = .65f * std::max(0.f, c.depth - .0003f);
            const float previous = c.pseudo;
            c.pseudo = std::max(0.f, previous + (target - gap) / mass);
            const V displacement = c.n * (c.pseudo - previous);
            shift.set(c.a, shift[c.a] + displacement * massInv[c.a]);
            if (c.b >= 0)
            {
                shift.set(c.b, shift[c.b] - displacement * massInv[c.b]);
            }
        }
    }
    for (int i = 0; i < active; ++i)
    {
        p.set(i, p[i] + shift[i]);
    }
}

inline void Solid::relax(const bool *islands)
{
    for (int pass = 0; pass < 8; ++pass)
    {
        for (int j = 0; j < count; ++j)
        {
            auto &c = list[j];
            if (islands && !islands[root(c.a)])
            {
                continue;
            }
            Motion dv = v[c.a] + w[c.a].cross(widen(c.arm));
            if (c.b >= 0)
            {
                dv = dv - (v[c.b] + w[c.b].cross(widen(c.armB)));
            }
            impulse(c, c.frame.update(dv, c.mass, c.jn, c.jt));
        }
    }
}

// 速度 velocity [m/s]，角速度 spin [rad/s]，动能 kinetic energy [J]。
inline double Solid::energy(int i, Motion velocity, Motion spin) const
{
    return .5 * (velocity.dot(velocity) / massInv[i] + spin.dot(spin) / inertia[i]);
}

// 岛内求和按岛分组；对外的总动能按刚体序号求和。两种顺序必须分别非增。
// 只有岛内局部回滚可能改变总和时，才额外重新遍历向外报告的状态。
inline double Solid::orderedEnergy() const
{
    double result = 0;
    for (int i = 0; i < active; ++i)
    {
        result += energy(i, v[i], w[i]);
    }
    return result;
}

inline bool Solid::restoreGains(const Rates<bodies> &start, const Rates<bodies> &spin, bool *rejected)
{
    double before[bodies]{}, after[bodies]{};
    double totalIn = 0, totalOut = 0;
    for (int i = 0; i < active; ++i)
    {
        const int group = root(i);
        const double entry = energy(i, start[i], spin[i]);
        const double trial = energy(i, v[i], w[i]);
        before[group] += entry;
        after[group] += trial;
        totalIn += entry;
        totalOut += trial;
        if (!std::isfinite(after[group]))
        {
            throw "invalid contact velocity";
        }
    }
    bool changed = false;
    for (int i = 0; i < active; ++i)
    {
        const int group = root(i);
        rejected[group] = after[group] > before[group];
        if (rejected[group])
        {
            v.set(i, start[i]);
            w.set(i, spin[i]);
            changed = true;
        }
    }
    if (changed)
    {
        totalOut = orderedEnergy();
    }
    // 极端舍入导致按序总和上涨时，撤销本次接触速度事务并清掉参与岛的热缓存。
    if (totalOut > totalIn)
    {
        ++orderRollbacks;
        v = start;
        w = spin;
        for (int j = 0; j < count; ++j)
        {
            rejected[root(list[j].a)] = true;
        }
        changed = true;
    }
    if (changed)
    {
        for (int j = 0; j < count; ++j)
        {
            auto &c = list[j];
            if (rejected[root(c.a)])
            {
                c.jn = 0;
                c.jt = {};
            }
        }
    }
    return changed;
}

inline void Solid::solve()
{
    if (count > 0)
    {
        splitPosition();
        const auto start = v;
        const auto spin = w;
        for (int j = 0; j < count; j++)
        {
            const auto &c = list[j];
            impulse(c, c.frame.normal * c.jn + c.jt);
        }
        relax(nullptr);
        bool rejected[bodies]{};
        if (restoreGains(start, spin, rejected))
        {
            relax(rejected);
            restoreGains(start, spin, rejected);
        }
    }
    hits += count;
    for (int j = 0; j < count; j++)
    {
        auto &c = list[j];
        cache[slot(c.a, c.b, c.key)] = {c.a, c.b, c.key, c.jn, c.jt, c.n};
    }
    bool moving[bodies]{};
    for (int i = 0; i < active; ++i)
    {
        if (v[i].dot(v[i]) + .01f * w[i].dot(w[i]) > .0016f || p.y[i] > -.08f)
        {
            quiet[i] = 0;
        }

        else
        {
            quiet[i] = std::min(90, quiet[i] + 1);
        }

        moving[root(i)] |= quiet[i] < 90;
    }
    awake = 0;
    for (int i = 0; i < active; ++i)
    {
        sleep[i] = !moving[root(i)];
        if (sleep[i])
        {
            v.set(i, {});
            w.set(i, {});
            ++asleep;
        }
        else
        {
            ++awake;
        }
    }
}

} // namespace ultra
