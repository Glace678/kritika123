// 【模块职责】在固定 240Hz 微步推进自有披风、发束和腰带垂饰，同时校核前后姿态间 14 个椭圆胶囊。
// 【上游入口与下游输出】轻型角色接口和耦合房间复用 Garment；每次提交一组合法标记后读取世界点和材料应变。
// 【线程模型与不变量】绑定后无堆分配；每批原子提交。所有顶点含固定端都经过碰撞，不从统计中删点。
// 【安全修改指南（供人类与轻量 AI 阅读）】发束不是角色原网；接触只对给定胶囊和共旋轨迹成立，不外推真实皮肤净空。
#pragma once
#include "material_rods.hpp"
#include <bit>
#include <cstdint>

namespace zenith::fabric
{
struct State
{
    Body body{};
    Nodes x{};
    Nodes shift{};
    Frames frame{};
    Frames previous{};
    Vector velocity{};
    std::uint64_t steps = 0;
    std::uint64_t corrections = 0;
    std::uint64_t pins = 0;
    std::uint64_t rescues = 0;

    bool valid() const
    {
        for (int i = 0; i < points; ++i)
        {
            if (!bounded(x[i], 12.) || !bounded(shift[i], 1.))
            {
                return false;
            }
        }
        for (const auto &q : frame)
        {
            if (!(std::abs(q.norm2() - 1.) < 1.e-10))
            {
                return false;
            }
        }
        return true;
    }

    void inertia(const Pattern &pattern, const Body &next)
    {
        const Vector current = (next.origin - body.origin) * (1. / tick);
        const Vector transport = clampLength((velocity - current) * (1. / tick), 120.);
        const auto gravity = next.local(Vector{0, -9.81, 0} + next.wind + transport);
        const Vector acceleration = gravity * (tick * tick);
        velocity = current;
        for (int i = 0; i < points; ++i)
        {
            if (anchor(i))
            {
                shift[i] = pattern.pin(next, i) - x[i];
            }
            else
            {
                shift[i] = clampLength(shift[i] * .987 + acceleration, .12);
            }
            x[i] = x[i] + shift[i];
        }
        const Rotation root = physics::exponential({0., next.roll, 0.});
        for (int i = 0; i < rods; ++i)
        {
            const auto old = frame[i];
            if (i % pieces == 0)
            {
                frame[i] = root;
            }
            else
            {
                const Vector delta = materialTurn(previous[i].inverse() * old);
                frame[i] = update(old, clampLength(delta * .93, .3));
            }
            previous[i] = old;
        }
    }
};

// 低 16 位为起点已到的盒，高 16 位为终点未过的盒。端桶饱和，只能多留候选。
// 轨迹两端桶做或，再逐轴合取；真正判定仍调用原坐标上的窄相投影。
struct AxisBins
{
    static constexpr int buckets = 64;
    unsigned spans[buckets]{};

    static int bin(double x)
    {
        return int(std::min(63., std::max(0., x * 32. + 32.)));
    }

    void insert(double low, double high, unsigned bit)
    {
        spans[bin(low)] |= bit;
        spans[bin(high)] |= bit << 16;
    }

    void close()
    {
        for (int i = 1; i < buckets; ++i)
        {
            spans[i] |= spans[i - 1] & 0xffffU;
            spans[buckets - i - 1] |= spans[buckets - i] & 0xffff0000U;
        }
    }

    unsigned possible(double first, double last) const
    {
        return spans[bin(first)] | spans[bin(last)];
    }
};

struct Envelope
{
    AxisBins x;
    AxisBins y;
    AxisBins z;

    void build(const Sweep (&sweeps)[tubes])
    {
        static_assert(tubes <= 16 && sizeof(unsigned) == 4);
        for (int i = 0; i < tubes; ++i)
        {
            const auto &box = sweeps[i];
            x.insert(box.low.x, box.high.x, 1U << i);
            y.insert(box.low.y, box.high.y, 1U << i);
            z.insert(box.low.z, box.high.z, 1U << i);
        }
        x.close();
        y.close();
        z.close();
    }

    unsigned candidates(Vector a, Vector b) const
    {
        const auto hits = x.possible(a.x, b.x) & y.possible(a.y, b.y) & z.possible(a.z, b.z);
        return hits & (hits >> 16);
    }
};

struct CagePass
{
    Sweep sweeps[tubes];
    Envelope broad;

    CagePass(const Pattern &material, const Body &from, const Body &to)
    {
        for (int j = 0; j < tubes; ++j)
        {
            sweeps[j].build(from, to, material.cage[j], j);
        }
        broad.build(sweeps);
    }

    bool bind(Vector &x) const
    {
        for (int attempt = 0; attempt < 24; ++attempt)
        {
            bool adjusted = false;
            for (const auto &sweep : sweeps)
            {
                adjusted |= sweep.seed(x);
            }
            if (!adjusted)
            {
                return true;
            }
        }
        return false;
    }

    bool clear(Vector from, Vector to) const
    {
        for (const auto &sweep : sweeps)
        {
            if (!sweep.certified(from, to))
            {
                return false;
            }
        }
        return true;
    }

    bool resolve(Vector from, Vector preferred, Vector &result) const
    {
        if (clear(from, result))
        {
            return true;
        }
        // 近乎相向的法向会使逐平面投影震荡。只在此时于局部球壳查找有全时段分离证书的合法点。
        for (double length = .0005; length <= .6; length *= 2.)
        {
            for (int i = 0; i < 64; ++i)
            {
                const double z = (i - 31.5) / 32.;
                const double r = std::sqrt(1. - z * z);
                const double angle = i * 2.39996322972865332;
                const Vector direction{r * std::cos(angle), r * std::sin(angle), z};
                const Vector test = preferred + direction * length;
                if (clear(from, test))
                {
                    result = test;
                    return true;
                }
            }
        }
        return false;
    }

    bool constrain(State &state, const Nodes &from, int i) const
    {
        const auto preferred = state.x[i];
        for (int pass = 0; pass < 24; ++pass)
        {
            bool adjusted = false;
            unsigned candidates = broad.candidates(from[i], state.x[i]);
            while (candidates)
            {
                const auto j = std::countr_zero(candidates);
                candidates &= candidates - 1;
                if (sweeps[j].project(from[i], state.x[i], state.shift[i]))
                {
                    // 接触可将点推入尚未访问的另一包围盒；立即重算并保留原始遍历顺序。
                    adjusted = true;
                    candidates = broad.candidates(from[i], state.x[i]) & (~0U << (j + 1));
                }
            }
            if (!adjusted)
            {
                return true;
            }
            ++state.corrections;
            state.pins += anchor(i);
        }
        if (!resolve(from[i], preferred, state.x[i]))
        {
            return false;
        }
        state.shift[i] = (state.x[i] - from[i]) * .5;
        ++state.rescues;
        return true;
    }
};

inline void strain(const Pattern &material, const State &state, KpuFabricFrame &value)
{
    const auto &x = state.x;
    value.stretch = value.shear = value.bend = value.twist = 0;
    for (int i = 0; i < material.count; ++i)
    {
        const auto &edge = material.edges[i];
        const double strain = (x[edge.b] - x[edge.a]).norm() / edge.rest - 1.;
        value.stretch = std::max(value.stretch, std::abs(strain));
    }
    for (int i = 0; i < rods; ++i)
    {
        const auto current = state.frame[i];
        const int strand = i / pieces;
        const int index = panel + strand * knots + i % pieces;
        const double rest = material.segment[strand];
        const auto axis = current.apply({0, -1, 0});
        const auto shear = (x[index + 1] - x[index]) * (1. / rest) - axis;
        value.shear = std::max(value.shear, shear.norm());
        if (i % pieces)
        {
            const auto delta = logTurn(state.frame[i - 1].inverse() * current);
            value.bend = std::max(value.bend, std::hypot(delta.x, delta.z) / rest);
            value.twist = std::max(value.twist, std::abs(delta.y) / rest);
        }
    }
}

struct Garment
{
    Pattern material{};
    State now{};

    // 仅绑定时松弛径向初始投影造成的接缝应力；不增加时间、不切换休止度量。
    bool settle(const CagePass &cage)
    {
        for (int i = 0; i < 24; ++i)
        {
            ConstraintPass relax{now.x, now.frame};
            relax.solve(material);
            for (auto &p : now.x)
            {
                if (!cage.bind(p))
                {
                    return false;
                }
            }
        }
        now.previous = now.frame;
        return true;
    }

    bool bind(const KpuFabricPose &initial)
    {
        if (!now.body.fit(initial) || !material.measure(now.body, now.x))
        {
            return false;
        }
        const CagePass cage(material, now.body, now.body);
        for (auto &point : now.x)
        {
            if (!cage.bind(point))
            {
                return false;
            }
        }
        const auto root = physics::exponential({0, now.body.roll, 0});
        now.frame.fill(root);
        now.previous.fill(root);
        return settle(cage) && now.valid();
    }

    int micro(State &state, const KpuFabricPose &pose) const
    {
        Body next;
        if (!next.fit(pose))
        {
            return -1;
        }
        const Nodes from = state.x;
        const CagePass cage(material, state.body, next);
        state.inertia(material, next);
        ConstraintPass constraints{state.x, state.frame};
        for (int iteration = 0; iteration < 2; ++iteration)
        {
            const Nodes prior = state.x;
            constraints.solve(material);
            for (int i = 0; i < points; ++i)
            {
                state.shift[i] = state.shift[i] + (state.x[i] - prior[i]);
                if (!cage.constrain(state, from, i))
                {
                    return -2;
                }
            }
        }
        state.body = next;
        ++state.steps;
        return state.valid() ? 1 : -3;
    }

    int advance(const KpuFabricPose *samples, unsigned count)
    {
        if (!samples || !count || count > 8)
        {
            return -1;
        }
        State next = now;
        for (unsigned i = 0; i < count; ++i)
        {
            const int status = micro(next, samples[i]);
            if (status != 1)
            {
                return status;
            }
        }
        now = next;
        return 1;
    }

    void snapshot(KpuFabricFrame &out) const
    {
        out.tick = now.steps;
        out.corrections = now.corrections;
        out.anchor_adjustments = now.pins;
        out.recoveries = now.rescues;
        write(out.origin, now.body.origin);
        write(out.basis[0], now.body.right);
        write(out.basis[1], now.body.up);
        write(out.basis[2], now.body.front);
        for (int i = 0; i < tubes; ++i)
        {
            const auto line = Line::segment(now.body, i);
            write(out.tubes[i], line.a);
            write(out.tubes[i] + 3, line.b);
            write(out.tubes[i] + 6, material.cage[i].radius);
        }
        for (int i = 0; i < points; ++i)
        {
            write(out.xyz[i], now.body.world(now.x[i]));
        }
        for (int i = 0; i < rods; ++i)
        {
            out.directors[i][0] = now.frame[i].scalar;
            write(out.directors[i] + 1, now.frame[i].axis);
        }
        strain(material, now, out);
    }
};
} // namespace zenith::fabric
