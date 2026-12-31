// 【模块职责】为两个自有场景凸块计算 GJK 距离上下界、最近支撑点和分离轴，供连续碰撞安全推进。
// 【上游入口与下游输出】每个时间切片给出不可变局部顶点与两组世界位姿，不读写图形或网络状态。
// 【线程模型与不变量】仅用四点固定单纯形；上界是当前凸组合，推进只能用支撑平面的保守下界。
// 【安全修改指南（供人类与轻量 AI 阅读）】退化单纯形降到低维子面处理，不能把迭代预算耗尽当成分离。
#pragma once
#include "vectors.hpp"
#include <array>
#include <limits>
#include <span>

namespace zenith::geometry
{
using physics::Vector;
using physics::Rotation;

struct Convex
{
    std::span<const Vector> points;
    Vector center;
    Rotation attitude;

    Vector support(Vector direction) const
    {
        const auto local = attitude.inverse().apply(direction);
        auto best = points.front();
        double largest = best.dot(local);
        for (auto point : points.subspan(1))
        {
            const double candidate = point.dot(local);
            if (candidate > largest)
            {
                best = point;
                largest = candidate;
            }
        }
        return center + attitude.apply(best);
    }
};

struct Pair
{
    Vector a;
    Vector b;
    Vector delta;

    static Pair along(const Convex &left, const Convex &right, Vector direction)
    {
        const Vector x = left.support(direction);
        const Vector y = right.support(direction * -1);
        return {x, y, x - y};
    }
};

using Weights = std::array<double, 4>;

struct Simplex
{
    std::array<Pair, 4> points{};
    unsigned count = 0;

    // 求选定仿射子面的正交投影。若权重落在子面外，该候选由更低维子面取代。
    bool candidate(unsigned mask, Weights &weights) const
    {
        unsigned ids[4]{};
        unsigned size = 0;
        for (unsigned i = 0; i < count; ++i)
        {
            if (mask & (1u << i))
            {
                ids[size++] = i;
            }
        }
        const Vector origin = points[ids[0]].delta;
        const Vector a = points[ids[1]].delta - origin;
        const Vector b = points[ids[2]].delta - origin;
        const Vector c = points[ids[3]].delta - origin;
        const Vector rhs = origin * -1.;
        if (size == 2)
        {
            const double denominator = a.dot(a);
            if (!(denominator > 0))
            {
                return false;
            }
            weights[ids[1]] = rhs.dot(a) / denominator;
        }
        if (size == 3)
        {
            const Vector n = a.cross(b);
            const double denominator = n.dot(n);
            if (!(denominator > 0))
            {
                return false;
            }
            weights[ids[1]] = rhs.cross(b).dot(n) / denominator;
            weights[ids[2]] = a.cross(rhs).dot(n) / denominator;
        }
        if (size == 4)
        {
            Vector result{};
            if (!physics::Columns{a, b, c}.solve(rhs, result))
            {
                return false;
            }
            weights[ids[1]] = result.x;
            weights[ids[2]] = result.y;
            weights[ids[3]] = result.z;
        }
        weights[ids[0]] = 1. - weights[0] - weights[1] - weights[2] - weights[3];
        return *std::min_element(weights.begin(), weights.end()) >= 0;
    }

    // 最近组合的微小向量会放大切向消去误差。三点近场直接用该面的叉积，
    // 两点近场则将组合向量重新投到连线的正交补，避免把 10⁻⁹ 米间距放大成切向假穿透。
    Vector axis(Vector closest) const
    {
        Vector direction = closest;
        if (count == 3)
        {
            const auto a = points[1].delta - points[0].delta;
            const auto b = points[2].delta - points[0].delta;
            direction = a.cross(b);
        }
        if (count == 2)
        {
            const auto segment = points[1].delta - points[0].delta;
            direction = segment.cross(closest).cross(segment);
        }
        const double length = direction.norm();
        if (!(length > 0))
        {
            return closest * (1. / closest.norm());
        }
        return direction * ((direction.dot(closest) < 0. ? -1. : 1.) / length);
    }

    Pair reduce()
    {
        Weights accepted{};
        double best = std::numeric_limits<double>::infinity();
        for (unsigned mask = 1; mask < (1u << count); ++mask)
        {
            Weights weights{};
            if (!candidate(mask, weights))
            {
                continue;
            }
            Vector point{};
            for (unsigned k = 0; k < count; ++k)
            {
                point = point + points[k].delta * weights[k];
            }
            const double squared = point.dot(point);
            if (squared < best)
            {
                best = squared;
                accepted = weights;
            }
        }
        Pair closest{};
        unsigned kept = 0;
        for (unsigned k = 0; k < count; ++k)
        {
            if (accepted[k] > 0)
            {
                const auto &item = points[k];
                closest.a = closest.a + item.a * accepted[k];
                closest.b = closest.b + item.b * accepted[k];
                closest.delta = closest.delta + item.delta * accepted[k];
                points[kept++] = item;
            }
        }
        count = kept;
        return closest;
    }
};

namespace detail
{
constexpr unsigned kMaxEpaIterations = 24;
constexpr unsigned kMaxEpaVertices = 4 + kMaxEpaIterations;
constexpr unsigned kMaxEpaFaces = 128;
constexpr unsigned kMaxEpaEdges = 96;

struct EpaFace { unsigned i[3]{}; Vector normal{}; double dist = 0; bool alive = false; };
struct EpaEdge { unsigned a = 0; unsigned b = 0; };

inline bool makeEpaFace(const std::array<Vector, kMaxEpaVertices> &verts, unsigned a, unsigned b,
                        unsigned c, Vector inside, EpaFace &out)
{
    Vector n = (verts[b] - verts[a]).cross(verts[c] - verts[a]);
    const double len = n.norm();
    if (!(len > 1.e-14))
        return false;
    n = n * (1. / len);
    if (n.dot(verts[a] - inside) < 0.)
    {
        std::swap(b, c);
        n = n * -1.;
    }
    out = {{a, b, c}, n, n.dot(verts[a]), true};
    return std::isfinite(out.dist);
}

inline bool addHorizonEdge(std::array<EpaEdge, kMaxEpaEdges> &edges, unsigned &count,
                           unsigned a, unsigned b)
{
    for (unsigned k = 0; k < count; ++k)
    {
        if (edges[k].a == b && edges[k].b == a)
        {
            edges[k] = edges[--count];
            return true;
        }
    }
    if (count >= kMaxEpaEdges)
        return false;
    edges[count++] = {a, b};
    return true;
}

inline bool expandToSegment(const Convex &a, const Convex &b,
                            std::array<Vector, kMaxEpaVertices> &verts, unsigned &count)
{
    double best = 0;
    Vector chosen{};
    for (Vector dir : {Vector{1, 0, 0}, {-1, 0, 0}, {0, 1, 0}, {0, -1, 0}, {0, 0, 1}, {0, 0, -1}})
    {
        const Vector p = Pair::along(a, b, dir).delta;
        const double d2 = (p - verts[0]).dot(p - verts[0]);
        if (d2 > best) { best = d2; chosen = p; }
    }
    if (!(best > 1.e-24))
        return false;
    verts[count++] = chosen;
    return true;
}

inline bool expandToTriangle(const Convex &a, const Convex &b,
                             std::array<Vector, kMaxEpaVertices> &verts, unsigned &count)
{
    const Vector seg = verts[1] - verts[0];
    if (!(seg.norm() > 1.e-12))
        return false;
    Vector u = seg.cross(std::abs(seg.x) < std::abs(seg.y) ? Vector{1, 0, 0} : Vector{0, 1, 0});
    if (!(u.norm() > 1.e-14))
        u = seg.cross({0, 0, 1});
    u = u * (1. / u.norm());
    Vector w = seg.cross(u);
    w = w * (1. / w.norm());
    double best = 0;
    Vector chosen{};
    for (Vector dir : {u, u * -1., w, w * -1.})
    {
        const Vector p = Pair::along(a, b, dir).delta;
        const Vector c = seg.cross(p - verts[0]);
        if (c.dot(c) > best) { best = c.dot(c); chosen = p; }
    }
    if (!(best > 1.e-24))
        return false;
    verts[count++] = chosen;
    return true;
}

inline bool buildTetrahedron(const Convex &a, const Convex &b, const Simplex &simplex,
                             std::array<Vector, kMaxEpaVertices> &verts)
{
    unsigned count = simplex.count;
    for (unsigned k = 0; k < count; ++k)
        verts[k] = simplex.points[k].delta;
    if ((count == 1 && !expandToSegment(a, b, verts, count)) ||
        (count == 2 && !expandToTriangle(a, b, verts, count)))
        return false;
    if (count == 3)
    {
        Vector n = (verts[1] - verts[0]).cross(verts[2] - verts[0]);
        if (!(n.norm() > 1.e-14))
            return false;
        n = n * (1. / n.norm());
        const Vector pos = Pair::along(a, b, n).delta;
        const Vector neg = Pair::along(a, b, n * -1.).delta;
        const double dPos = std::abs((pos - verts[0]).dot(n));
        const double dNeg = std::abs((neg - verts[0]).dot(n));
        if (!(std::max(dPos, dNeg) > 1.e-12))
            return false;
        verts[count++] = dPos >= dNeg ? pos : neg;
    }
    if (count != 4)
        return false;
    const double vol = (verts[1] - verts[0]).cross(verts[2] - verts[0]).dot(verts[3] - verts[0]);
    return std::isfinite(vol) && std::abs(vol) > 1.e-18;
}

inline Vector fallbackOverlapNormal(const Convex &a, const Convex &b, Vector fallback)
{
    const auto mA = a.attitude.matrix();
    const auto mB = b.attitude.matrix();
    const Vector axes[10]{
        fallback * -1., {1, 0, 0}, {0, 1, 0}, {0, 0, 1},
        mA.first, mA.second, mA.third, mB.first, mB.second, mB.third,
    };
    double bestDepth = std::numeric_limits<double>::infinity();
    Vector bestOutward = fallback * -1.;
    for (Vector base : axes)
    {
        const double len = base.norm();
        if (!(len > 1.e-12))
            continue;
        const Vector unit = base * (1. / len);
        for (double sign : {1., -1.})
        {
            const Vector dir = unit * sign;
            const double depth = Pair::along(a, b, dir).delta.dot(dir);
            if (depth >= -1.e-12 && depth < bestDepth) { bestDepth = depth; bestOutward = dir; }
        }
    }
    const Vector sep = bestOutward * -1.;
    return std::isfinite(sep.norm()) && sep.norm() > .5 ? sep * (1. / sep.norm()) : fallback;
}

inline unsigned closestFace(const std::array<EpaFace, kMaxEpaFaces> &faces, unsigned faceCount)
{
    unsigned bestIdx = faceCount;
    double bestDist = std::numeric_limits<double>::infinity();
    for (unsigned f = 0; f < faceCount; ++f)
    {
        if (faces[f].alive && faces[f].dist < bestDist) { bestDist = faces[f].dist; bestIdx = f; }
    }
    return bestIdx;
}

inline bool expandPolytope(std::array<Vector, kMaxEpaVertices> &verts, unsigned &vertCount,
                           std::array<EpaFace, kMaxEpaFaces> &faces, unsigned &faceCount,
                           Vector inside, Vector p)
{
    std::array<EpaEdge, kMaxEpaEdges> edges{};
    unsigned edgeCount = 0;
    for (unsigned f = 0; f < faceCount; ++f)
    {
        if (!faces[f].alive || faces[f].normal.dot(p - verts[faces[f].i[0]]) <= 0.)
            continue;
        faces[f].alive = false;
        const bool ok = addHorizonEdge(edges, edgeCount, faces[f].i[0], faces[f].i[1]) &&
                        addHorizonEdge(edges, edgeCount, faces[f].i[1], faces[f].i[2]) &&
                        addHorizonEdge(edges, edgeCount, faces[f].i[2], faces[f].i[0]);
        if (!ok)
            return false;
    }
    if (edgeCount == 0 || vertCount >= kMaxEpaVertices)
        return false;
    const unsigned newIdx = vertCount++;
    verts[newIdx] = p;
    for (unsigned e = 0; e < edgeCount; ++e)
    {
        if (faceCount >= kMaxEpaFaces)
            return false;
        EpaFace created{};
        if (makeEpaFace(verts, edges[e].a, edges[e].b, newIdx, inside, created))
            faces[faceCount++] = created;
    }
    return true;
}

inline Vector overlapNormal(const Convex &a, const Convex &b, const Simplex &simplex,
                            Vector fallback)
{
    std::array<Vector, kMaxEpaVertices> verts{};
    if (!buildTetrahedron(a, b, simplex, verts))
        return fallbackOverlapNormal(a, b, fallback);
    const Vector inside = (verts[0] + verts[1] + verts[2] + verts[3]) * .25;
    std::array<EpaFace, kMaxEpaFaces> faces{};
    constexpr unsigned tris[4][3]{{0, 1, 2}, {0, 2, 3}, {0, 3, 1}, {1, 3, 2}};
    unsigned faceCount = 0;
    for (const auto &tri : tris)
    {
        if (!makeEpaFace(verts, tri[0], tri[1], tri[2], inside, faces[faceCount++]))
            return fallbackOverlapNormal(a, b, fallback);
    }
    unsigned vertCount = 4;
    Vector bestOutward = fallback * -1.;
    for (unsigned iter = 0; iter < kMaxEpaIterations; ++iter)
    {
        const unsigned bestIdx = closestFace(faces, faceCount);
        if (bestIdx == faceCount)
            break;
        bestOutward = faces[bestIdx].normal;
        const double bestDist = faces[bestIdx].dist;
        const Vector p = Pair::along(a, b, bestOutward).delta;
        if (p.dot(bestOutward) - bestDist <= 1.e-9 * (1. + std::abs(bestDist)))
            break;
        if (!expandPolytope(verts, vertCount, faces, faceCount, inside, p))
            break;
    }
    const Vector sep = bestOutward * -1.;
    return std::isfinite(sep.norm()) && sep.norm() > .5 ? sep * (1. / sep.norm()) : fallback;
}
} // namespace detail

struct Distance
{
    double lower = 0;
    double upper = 0;
    Vector normal{};
    Vector point{};
    unsigned iterations = 0;
};

inline Distance distance(const Convex &a, const Convex &b, double tolerance)
{
    Vector axis = a.center - b.center;
    if (axis.dot(axis) < 1.e-26)
    {
        axis = {1, 0, 0};
    }
    Simplex simplex;
    simplex.points[simplex.count++] = Pair::along(a, b, axis * -1);
    Distance result{};
    result.normal = axis * (1. / axis.norm());
    result.lower = std::max(0., simplex.points[0].delta.dot(result.normal));
    for (unsigned iteration = 1; iteration <= 48; ++iteration)
    {
        const auto current = simplex.reduce();
        result.iterations = iteration;
        result.point = (current.a + current.b) * .5;
        result.upper = current.delta.norm();
        if (result.upper <= tolerance)
        {
            result.lower = 0;
            const Vector fallback = axis * (1. / axis.norm());
            result.normal = detail::overlapNormal(a, b, simplex, fallback);
            return result;
        }
        const Vector normal = simplex.axis(current.delta);
        const auto next = Pair::along(a, b, normal * -1.);
        const double lower = next.delta.dot(normal);
        if (lower > result.lower)
        {
            result.lower = std::max(0., lower);
            result.normal = normal;
        }
        if (result.upper - result.lower <= tolerance || simplex.count >= 4)
        {
            return result;
        }
        simplex.points[simplex.count++] = next;
    }
    return result;
}
} // namespace zenith::geometry
