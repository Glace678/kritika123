// 【模块职责】为轻型披风、发束和非交互服饰垂带生成静止度量与 XPBD 约束，保留杆的完整材质标架。
// 【上游入口与下游输出】绑定阶段生成弹性网和标架；每个 240Hz 步执行伸长、剪切、Darboux 弯扭约束。
// 【线程模型与不变量】柔度除以步长平方；每个子步清乘子，迭代内累加。位置和四元数使用双精度。
// 【安全修改指南（供人类与轻量 AI 阅读）】这是自有轻型网格，不将其与旧房间的 1024 点全量布料混算性能。
#pragma once
#include "swept_body.hpp"
#include "sweep.hpp"

namespace zenith::fabric
{
using physics::Rotation;
using geometry::logTurn;
constexpr int panel = KPU_FABRIC_PANEL;
constexpr int points = KPU_FABRIC_NODES;
constexpr int columns = 10;
constexpr int rows = panel / columns;
constexpr int strands = 6;
constexpr int knots = 8;
constexpr int pieces = knots - 1;
constexpr int rods = KPU_FABRIC_RODS;
constexpr int links = 6 * panel;
static_assert(points == panel + strands * knots && rods == strands * pieces);

inline bool anchor(int index)
{
    return index < columns || (index >= panel && (index - panel) % knots == 0);
}

using Nodes = std::array<Vector, points>;
using Frames = std::array<Rotation, rods>;

struct Edge
{
    int a;
    int b;
    double rest;
    double alpha;
    double inverse;

    void enforce(Nodes &p, double &lambda) const
    {
        const Vector d = p[b] - p[a];
        const double length = std::sqrt(d.dot(d) + 1.e-24);
        const double correction = (rest - length - alpha * lambda) * inverse;
        const auto change = d * (correction / length);
        lambda += correction;
        if (a >= columns)
        {
            p[a] = p[a] - change;
        }
        if (b >= columns)
        {
            p[b] = p[b] + change;
        }
    }
};

struct Pattern
{
    std::array<Shape, tubes> cage;
    std::array<Edge, links> edges;
    std::array<double, strands> segment;
    int count = 0;
    double width = 0;
    double height = 0;
    double length = 0;

    void add(const Nodes &rest, int a, int b, double compliance)
    {
        const double alpha = compliance / (tick * tick);
        const double effective = 1. / ((a >= columns) + (b >= columns) + alpha);
        edges[count++] = {a, b, (rest[b] - rest[a]).norm(), alpha, effective};
    }

    Vector pin(const Body &pose, int id) const
    {
        if (id < columns)
        {
            const double side = 2. * id / (columns - 1) - 1.;
            return pose.marker[4] + Vector{width * .59 * side, -.15 * height, -.29 * height};
        }
        const int index = (id - panel) / knots;
        if (index < 4)
        {
            const double offset = (index - 1.5) * .095;
            return pose.marker[5] + Vector{height * offset, height * .08, -height * .29};
        }
        const double side = index == 4 ? -1. : 1.;
        return pose.marker[index == 4 ? 14 : 17] + Vector{height * .17 * side, 0, -height * .22};
    }

    bool measure(const Body &pose, Nodes &rest)
    {
        for (int i = 0; i < tubes; ++i)
        {
            if (!cage[i].measure(pose, i))
            {
                return false;
            }
        }
        height = pose.marker[4].y;
        width = (pose.marker[11] - pose.marker[7]).norm();
        const double leg = (pose.marker[14] - pose.marker[15]).norm();
        length = .88 * height + .55 * leg;
        for (int i = 0; i < panel; ++i)
        {
            const int y = i / columns;
            const double span = y / double(rows - 1);
            rest[i] = pin(pose, i % columns) + Vector{0, -length, -height * .22} * span;
        }
        for (int strand = 0; strand < strands; ++strand)
        {
            const int first = panel + strand * knots;
            segment[strand] = (strand < 4 ? 1.1 : .76) * height / pieces;
            for (int k = 0; k < knots; ++k)
            {
                rest[first + k] = pin(pose, first) + Vector{0, -k * segment[strand], 0};
            }
        }
        connect(rest);
        return count <= links;
    }

    void connect(const Nodes &rest)
    {
        for (int i = columns; i < panel; ++i)
        {
            add(rest, i - columns, i, 1.5e-7);
            if (i % columns)
            {
                add(rest, i - 1, i, 2.7e-7);
                add(rest, i - 1 - columns, i, 3.e-6);
                add(rest, i - columns, i - 1, 3.e-6);
            }
            if (i % columns > 1)
            {
                add(rest, i - 2, i, 8.e-6);
            }
            if (i >= 2 * columns)
            {
                add(rest, i - 2 * columns, i, 8.e-6);
            }
        }
    }
};

inline Rotation update(Rotation q, Vector local)
{
    // 二阶 Cayley 回缩，保持单位范数且无需每个约束反复计算三角函数。
    return (q * Rotation{1., local * .5}).normalized();
}

struct ConstraintPass
{
    Nodes &x;
    Frames &rot;
    double tension[links]{};
    Vector transverse[rods]{};
    Vector darboux[rods]{};

    void shear(int vertex, int rod, double length, bool first)
    {
        const Vector direction = rot[rod].apply({0, -1, 0});
        const Vector error = x[vertex + 1] - x[vertex] - direction * length;
        constexpr double alpha = 9.e-8 / (tick * tick);
        const Vector rhs = error + transverse[rod] * alpha;
        const Vector along = direction * rhs.dot(direction);
        const double linear = first ? 1. : 2.;
        const double angular = first ? 0. : 2.;
        const Vector delta = along * (-1. / (linear + alpha))
            + (rhs - along) * (-1. / (linear + angular + alpha));
        transverse[rod] = transverse[rod] + delta;
        x[vertex + 1] = x[vertex + 1] + delta;
        if (!first)
        {
            x[vertex] = x[vertex] - delta;
            const Vector world = direction.cross(delta) * (-angular / length);
            rot[rod] = update(rot[rod], rot[rod].inverse().apply(world));
        }
    }

    void curvature(int id, bool fixed)
    {
        const auto previous = rot[id - 1];
        const auto current = rot[id];
        const Vector error = logTurn(previous.inverse() * current);
        // 休止 Darboux 向量为零，局部 Y 轴为扭转分量，X/Z 为两个弯曲分量。
        constexpr double flex = 6.e-5 / (tick * tick);
        constexpr double spin = 3.e-5 / (tick * tick);
        const double w = fixed ? 1. : 2.;
        const auto residual = error + darboux[id].scaled({flex, spin, flex});
        const auto correction = residual.scaled({-1. / (w + flex), -1. / (w + spin), -1. / (w + flex)});
        darboux[id] = darboux[id] + correction;
        if (!fixed)
        {
            rot[id - 1] = update(previous, correction * -1.);
        }
        const auto local = current.inverse().apply(previous.apply(correction));
        rot[id] = update(current, local);
    }

    void solve(const Pattern &material)
    {
        for (int i = 0; i < material.count; ++i)
        {
            material.edges[i].enforce(x, tension[i]);
        }
        for (int strand = 0; strand < strands; ++strand)
        {
            const int first = strand * pieces;
            const int base = panel + strand * knots;
            for (int k = 0; k < pieces; ++k)
            {
                shear(base + k, first + k, material.segment[strand], k == 0);
            }
            for (int k = 1; k < pieces; ++k)
            {
                curvature(first + k, k == 1);
            }
        }
    }
};
} // namespace zenith::fabric
