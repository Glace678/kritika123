// 【模块职责】为轻型披风、发束和非交互服饰垂带生成静止度量与 XPBD 约束，保留杆的完整材质标架。
// 【上游入口与下游输出】绑定阶段生成弹性网和标架；每个 240Hz 步执行伸长、剪切、Darboux 弯扭约束。
// 【线程模型与不变量】柔度除以步长平方；每个子步清乘子，迭代内累加。位置和四元数使用双精度。
// 【安全修改指南（供人类与轻量 AI 阅读）】这是自有轻型网格，不将其与旧房间的 1024 点全量布料混算性能。
#pragma once
#include "swept_body.hpp"
#include "sweep.hpp"
#if defined(__x86_64__) && defined(__SSE2__) && !defined(ZENITH_FORCE_SCALAR)
#include <immintrin.h>
#define ZENITH_FABRIC_SSE2 1
#endif
// The GNU AVX2 rod path faults across ordinary Windows host layouts. Keep SSE2 edges and the
// existing double-precision rod solve on Windows; do not change materials or simulation steps.
#if defined(ZENITH_FABRIC_SSE2) && defined(__GNUC__) && !defined(__clang__) && !defined(_WIN32)
#define ZENITH_ROD_LANES 1
#endif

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

// 边长的平方是三个平方和加正的 epsilon；与标量 sqrt 同样舍入，无需 libm 的负输入路径。
inline double positiveLengthRoot(double square)
{
#ifdef ZENITH_FABRIC_SSE2
    return _mm_cvtsd_f64(_mm_sqrt_sd(_mm_setzero_pd(), _mm_set_sd(square)));
#else
    return std::sqrt(square);
#endif
}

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
        const double length = positiveLengthRoot(d.dot(d) + 1.e-24);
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

#ifdef ZENITH_ROD_LANES
// 只打包原顺序的四条互不接触的边，不移动任何依赖边。未知形状按标量求解。
struct EdgeQuad
{
    std::array<double, 4> rest;
    std::array<double, 4> alpha;
    std::array<double, 4> inverse;
    bool eligible = false;

    void compile(const Edge *edges)
    {
        eligible = false;
        for (int lane = 0; lane < 4; ++lane)
        {
            const auto &e = edges[lane];
            for (int prior = 0; prior < lane; ++prior)
            {
                const auto &older = edges[prior];
                if (e.a == older.a || e.a == older.b || e.b == older.a || e.b == older.b)
                {
                    return;
                }
            }
            rest[lane] = e.rest;
            alpha[lane] = e.alpha;
            inverse[lane] = e.inverse;
        }
        eligible = true;
    }

    __attribute__((target("avx2")))
    void enforce(const Edge *edges, Nodes &positions, double *tension) const
    {
        const Vector v0 = positions[edges[0].b] - positions[edges[0].a];
        const Vector v1 = positions[edges[1].b] - positions[edges[1].a];
        const Vector v2 = positions[edges[2].b] - positions[edges[2].a];
        const Vector v3 = positions[edges[3].b] - positions[edges[3].a];
        const auto x = _mm256_setr_pd(v0.x, v1.x, v2.x, v3.x);
        const auto y = _mm256_setr_pd(v0.y, v1.y, v2.y, v3.y);
        const auto z = _mm256_setr_pd(v0.z, v1.z, v2.z, v3.z);
        const auto xy = _mm256_add_pd(_mm256_mul_pd(x, x), _mm256_mul_pd(y, y));
        const auto squared = _mm256_add_pd(xy, _mm256_mul_pd(z, z));
        const auto length = _mm256_sqrt_pd(_mm256_add_pd(squared, _mm256_set1_pd(1.e-24)));
        const auto multiplier = _mm256_loadu_pd(tension);
        const auto stretch = _mm256_sub_pd(_mm256_loadu_pd(rest.data()), length);
        const auto loss = _mm256_mul_pd(_mm256_loadu_pd(alpha.data()), multiplier);
        const auto correction =
            _mm256_mul_pd(_mm256_sub_pd(stretch, loss), _mm256_loadu_pd(inverse.data()));
        _mm256_storeu_pd(tension, _mm256_add_pd(multiplier, correction));
        std::array<double, 4> scale;
        _mm256_storeu_pd(scale.data(), _mm256_div_pd(correction, length));
        const Vector directions[]{v0, v1, v2, v3};
        for (int lane = 0; lane < 4; ++lane)
        {
            const auto &e = edges[lane];
            const auto change = directions[lane] * scale[lane];
            if (e.a >= columns)
            {
                positions[e.a] = positions[e.a] - change;
            }
            if (e.b >= columns)
            {
                positions[e.b] = positions[e.b] + change;
            }
        }
    }
};
#endif

struct Pattern
{
    std::array<Shape, tubes> cage;
    std::array<Edge, links> edges;
#ifdef ZENITH_ROD_LANES
    std::array<EdgeQuad, links / 4> quads;
#endif
    std::array<double, strands> segment;
    int count = 0;
    double width = 0;
    double height = 0;
    double length = 0;

    bool add(const Nodes &rest, int a, int b, double compliance)
    {
        if (count < 0 || count >= links)
        {
            return false;
        }
        const double alpha = compliance / (tick * tick);
        const double effective = 1. / ((a >= columns) + (b >= columns) + alpha);
        edges[count++] = {a, b, (rest[b] - rest[a]).norm(), alpha, effective};
        return true;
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
        count = 0;
#ifdef ZENITH_ROD_LANES
        quads.fill({});
#endif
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
        if (!connect(rest))
        {
            return false;
        }
#ifdef ZENITH_ROD_LANES
        for (int edge = 0; edge + 4 <= count; edge += 4)
        {
            quads[edge / 4].compile(edges.data() + edge);
        }
#endif
        return count >= 0 && count <= links;
    }

    bool strips(const Nodes &rest, int start, int first, int last, double compliance)
    {
        for (int group = 0; group < 2; ++group)
        {
            for (int y = 1 + group; y < rows; y += 2)
            {
                for (int i = y * columns + start; i < (y + 1) * columns; ++i)
                {
                    if (!add(rest, i - first, i - last, compliance))
                    {
                        return false;
                    }
                }
            }
        }
        return true;
    }

    bool sideways(const Nodes &rest, int span, int firstColor, double compliance)
    {
        for (int group = 0; group < 2; ++group)
        {
            for (int x = span; x < columns; ++x)
            {
                if ((x / span) % 2 != (firstColor + group) % 2)
                {
                    continue;
                }
                for (int i = columns + x; i < panel; i += columns)
                {
                    if (!add(rest, i - span, i, compliance))
                    {
                        return false;
                    }
                }
            }
        }
        return true;
    }

    bool connect(const Nodes &rest)
    {
        // 每族按相隔一条带的方式二着色；同色内端点互异，避免逐点递推等待。
        constexpr int structural = (2 * columns - 1) * (rows - 1);
        constexpr int diagonals = 2 * (columns - 1) * (rows - 1);
        constexpr int bending = (columns - 2) * (rows - 1) + (rows - 2) * columns;
        static_assert(structural + diagonals + bending <= links);
        if (!strips(rest, 0, columns, 0, 1.5e-7) ||
            !sideways(rest, 1, 1, 2.7e-7) ||
            !strips(rest, 1, columns + 1, 0, 3.e-6) ||
            !strips(rest, 1, columns, 1, 3.e-6) ||
            !sideways(rest, 2, 0, 8.e-6))
        {
            return false;
        }
        for (int group = 0; group < 2; ++group)
        {
            for (int y = 2; y < rows; ++y)
            {
                if ((y / 2) % 2 != group)
                {
                    continue;
                }
                for (int i = y * columns; i < (y + 1) * columns; ++i)
                {
                    if (!add(rest, i - 2 * columns, i, 8.e-6))
                    {
                        return false;
                    }
                }
            }
        }
        return true;
    }
};

inline Rotation update(Rotation q, Vector local)
{
    // 二阶 Cayley 回缩，保持单位范数且无需每个约束反复计算三角函数。
    return (q * Rotation{1., local * .5}).normalized();
}

inline Vector materialTurn(Rotation relative)
{
    const auto v = relative.axis * (relative.scalar < 0. ? -1. : 1.);
    const double x = v.dot(v);
    if (x < .0025)
    {
        // 对单位四元数，2 asin(s) / s 到 s¹⁰。s² < 1/400 时尾项小于 9e−18。
        double k = 63. / 2816.;
        k = 35. / 1152. + x * k;
        k = 5. / 112. + x * k;
        k = 3. / 40. + x * k;
        k = 1. / 6. + x * k;
        return v * (2. + x * (2. * k));
    }
    return logTurn(relative);
}

} // namespace zenith::fabric

#ifdef ZENITH_ROD_LANES
#include "fabric_rod_lanes.hpp"
#endif

namespace zenith::fabric
{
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
        // 非根段使用归一化转动逆质量；弯扭柔度在下列 Darboux 约束中给出。
        const double angular = first ? 0. : .7;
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
        const Vector error = materialTurn(previous.inverse() * current);
        // 休止 Darboux 向量为零，局部 Y 轴为扭转分量，X/Z 为两个弯曲分量。
        constexpr double flex = 1.7e-5 / (tick * tick);
        constexpr double spin = 7.e-6 / (tick * tick);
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

#ifdef ZENITH_ROD_LANES
    __attribute__((target("avx2")))
    int solveQuads(const Pattern &material)
    {
        int edge = 0;
        for (; edge + 4 <= material.count; edge += 4)
        {
            const auto &quad = material.quads[edge / 4];
            if (quad.eligible)
            {
                quad.enforce(material.edges.data() + edge, x, tension + edge);
                continue;
            }
            for (int lane = 0; lane < 4; ++lane)
            {
                material.edges[edge + lane].enforce(x, tension[edge + lane]);
            }
        }
        return edge;
    }
#endif

    void solveEdges(const Pattern &material)
    {
        int first = 0;
#ifdef ZENITH_ROD_LANES
        if (__builtin_cpu_supports("avx2"))
        {
            first = solveQuads(material);
        }
#endif
        for (int i = first; i < material.count; ++i)
        {
            material.edges[i].enforce(x, tension[i]);
        }
    }

    void solve(const Pattern &material)
    {
        solveEdges(material);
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
