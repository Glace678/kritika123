// 【模块职责】按局部平面拆分有向三角网格，共享交点和盖面，要求双侧水密、体积守恒。
// 【上游入口与下游输出】kpu_mesh_slice 传入当前姿态的闭合场景网格；输出两个独立顶点池和盖面范围。
// 【线程模型与不变量】一次求解私有工作区。失败不返回未封口的半成品；显式拒绝不支持的原始拓扑。
// 【安全修改指南（供人类与轻量 AI 阅读）】点位、半边和属性一同插值，切线正交化不得改变共享顶点的拓扑身份。
#pragma once
#include "../../engine_physics_next/zenith_bridge.h"
#include "mesh_section_policy.hpp"

namespace zenith::mesh
{
using Vertex = KpuSurfaceVertex;
using Face = KpuSurfaceFace;
using Vertices = std::vector<Vertex>;

inline Vector load(const double *data)
{
    return {data[0], data[1], data[2]};
}

inline void save(double *dst, Vector x)
{
    dst[0] = x.x;
    dst[1] = x.y;
    dst[2] = x.z;
}

inline Vector unitOrZero(Vector x)
{
    const double length = x.norm();
    return length > 1.e-14 ? x * (1.0 / length) : Vector{};
}

inline bool bounded(Vector value)
{
    return std::isfinite(value.dot(value)) && value.maxAbs() <= 1.e8;
}

inline bool valid(const Vertex &v)
{
    return bounded(load(v.xyz)) && bounded(load(v.normal)) && bounded(load(v.tangent))
        && std::abs(v.uv[0]) <= 1.e8 && std::abs(v.uv[1]) <= 1.e8;
}

inline Vertex mix(const Vertex &a, const Vertex &b, double t)
{
    Vertex point{};
    const Vector p = load(a.xyz) + (load(b.xyz) - load(a.xyz)) * t;
    const Vector n = unitOrZero(load(a.normal) * (1 - t) + load(b.normal) * t);
    const Vector tangent = load(a.tangent) * (1 - t) + load(b.tangent) * t;
    save(point.xyz, p);
    save(point.normal, n);
    save(point.tangent, unitOrZero(tangent - n * n.dot(tangent)));
    for (int i = 0; i < 2; ++i)
    {
        point.uv[i] = a.uv[i] * (1 - t) + b.uv[i] * t;
    }
    return point;
}

struct Audit
{
    std::vector<Edge> edges;
    Loop opposite;
    std::vector<Fan> stars;
    std::vector<EdgeRow> rows;

    double measure(std::span<const Vertex> points, std::span<const Face> faces)
    {
        edges.resize(faces.size() * 3);
        opposite.resize(edges.size());
        stars.resize(points.size());
        rows.resize(points.size());
        Scratch scratch{edges, opposite, stars, rows};
        auto point = [&](Index id) {
            return load(points[id].xyz);
        };
        auto face = [&](Index id) {
            const auto *v = faces[id].v;
            return Triangle{v[0], v[1], v[2]};
        };
        return scratch.volume(points.size(), faces.size(), point, face);
    }
};

struct Part
{
    Vertices points;
    std::vector<Face> triangles;
    Index capBegin = 0;
    double volume = 0;

    bool compact(const Vertices &pool, Audit &audit)
    {
        Loop indices(pool.size(), absent);
        points.reserve(std::min(pool.size(), triangles.size() + 2));
        for (auto &face : triangles)
        {
            for (Index &id : face.v)
            {
                if (indices[id] == absent)
                {
                    indices[id] = points.size();
                    points.push_back(pool[id]);
                }
                id = indices[id];
            }
        }
        volume = audit.measure(points, triangles);
        return volume > 0;
    }
};

struct Output
{
    Part sides[2];
    Vector normal{};
    Vector tangent{};
    Index loops = 0;
    Index holes = 0;
    Index perturbed = 0;
    double original = 0;
    double error = 0;

    KpuSliceView view(Index index) const
    {
        const auto &part = sides[index];
        KpuSliceView result{};
        result.vertices = part.points.data();
        result.triangles = part.triangles.data();
        result.vertex_count = part.points.size();
        result.triangle_count = part.triangles.size();
        result.cap_begin = part.capBegin;
        result.euler = int(result.vertex_count) - int(result.triangle_count / 2);
        result.loops = loops;
        result.holes = holes;
        result.perturbed = perturbed;
        save(result.cap_normal, index == 0 ? normal : normal * -1);
        save(result.cap_tangent, tangent);
        result.volume = part.volume;
        result.original_volume = original;
        result.relative_error = error;
        return result;
    }
};

struct Cutter
{
    Vertices pool;
    std::vector<double> distance;
    Loop shared;
    Loop next;
    Cover cover;
    Audit audit;
    Vector bitangent{};
    Vector origin{};
    Output &out;

    bool consistent;
    SectionRange range;

    explicit Cutter(Output &target, bool v2 = false) : out(target), consistent(v2)
    {
        out.perturbed = 0;
    }

    bool classifyV1(std::span<const Vertex> points, double offset)
    {
        for (const auto &point : points)
        {
            if (!valid(point))
            {
                return false;
            }
            const double delta = out.normal.dot(load(point.xyz)) - offset;
            range.positive |= delta > 0;
            range.negative |= delta < 0;
            distance.push_back(delta);
        }
        if (range.positive && range.negative)
        {
            for (double &delta : distance)
            {
                if (std::abs(delta) < 1.e-6)
                {
                    delta = 1.e-6;
                    out.perturbed++;
                }
            }
        }
        return true;
    }

    bool classify(std::span<const Vertex> points, const double *plane)
    {
        if (points.empty())
        {
            return false;
        }
        const Vector normal = load(plane);
        if (!bounded(normal) || normal.norm() < 1.e-12 || !(std::abs(plane[3]) <= 1.e12))
        {
            return false;
        }
        out.normal = unitOrZero(normal);
        const Vector axis = std::abs(out.normal.x) < .8 ? Vector{1, 0, 0} : Vector{0, 1, 0};
        out.tangent = unitOrZero(out.normal.cross(axis));
        bitangent = out.normal.cross(out.tangent);
        const double offset = plane[3] / normal.norm();
        origin = load(points[0].xyz);
        distance.reserve(points.size());
        range = {};
        if (consistent)
        {
            return range.classify(points, plane, distance, out.perturbed, valid);
        }
        return classifyV1(points, offset);
    }

    Index intersection(Index a, Index b, Index edge)
    {
        const Index key = std::min(edge, audit.opposite[edge]);
        if (shared[key] != absent)
        {
            return shared[key];
        }
        const double alpha = distance[a] / (distance[a] - distance[b]);
        const auto point = mix(pool[a], pool[b], alpha);
        const Vector local = load(point.xyz) - origin;
        cover.xy.push_back({local.dot(out.tangent), local.dot(bitangent)});
        shared[key] = pool.size();
        next.push_back(absent);
        pool.push_back(point);
        return shared[key];
    }

    bool markRim(const Index *polygon, Index count)
    {
        for (Index j = 0; j < count; ++j)
        {
            const Index a = polygon[j];
            const Index b = polygon[(j + 1) % count];
            if (a >= distance.size() && b >= distance.size())
            {
                if (next[b] != absent)
                {
                    return false;
                }
                next[b] = a;
                return true;
            }
        }
        return false;
    }

    bool divide(const Face &face, Index id)
    {
        Index polygon[2][4]{};
        Index length[2]{};
        for (Index k = 0; k < 3; ++k)
        {
            const Index a = face.v[k];
            const Index b = face.v[(k + 1) % 3];
            const int side = distance[a] > 0;
            polygon[side][length[side]++] = a;
            if ((distance[b] > 0) != side)
            {
                const Index cross = intersection(a, b, 3 * id + k);
                polygon[0][length[0]++] = cross;
                polygon[1][length[1]++] = cross;
            }
        }
        if (length[0] && length[1] && !markRim(polygon[0], length[0]))
        {
            return false;
        }
        for (int side = 0; side < 2; ++side)
        {
            const auto *p = polygon[side];
            for (Index i = 1; i + 1 < length[side]; ++i)
            {
                out.sides[side].triangles.push_back({{p[0], p[i], p[i + 1]}});
            }
        }
        return true;
    }

    bool seal()
    {
        if (!cover.close(next, [&](const Loop &rim) { return consistent && convexFan(cover, rim, pool); }))
        {
            return false;
        }
        out.loops = cover.contours.size();
        out.holes = cover.holes;
        for (auto &side : out.sides)
        {
            side.capBegin = side.triangles.size();
        }
        for (const auto &tri : cover.caps)
        {
            out.sides[0].triangles.push_back({{tri[0], tri[1], tri[2]}});
            out.sides[1].triangles.push_back({{tri[2], tri[1], tri[0]}});
        }
        return out.sides[0].compact(pool, audit) && out.sides[1].compact(pool, audit);
    }

    int cut(std::span<const Vertex> points, std::span<const Face> faces, const double *plane)
    {
        if (!classify(points, plane))
        {
            return 0;
        }
        out.original = audit.measure(points, faces);
        if (!(out.original > 0))
        {
            return -1;
        }
        if (!(range.positive && range.negative))
        {
            return -2;
        }
        const auto hint = points.size() + std::min(points.size(), faces.size());
        pool.reserve(hint);
        next.reserve(hint);
        cover.xy.reserve(hint);
        for (auto &part : out.sides)
        {
            part.triangles.reserve(faces.size());
        }
        pool.assign(points.begin(), points.end());
        next.assign(points.size(), absent);
        shared.assign(3 * faces.size(), absent);
        cover.xy.resize(points.size());
        for (Index i = 0; i < faces.size(); ++i)
        {
            if (!divide(faces[i], i))
            {
                return -3;
            }
        }
        if (pool.size() == points.size())
        {
            return -2;
        }
        if (!seal())
        {
            return -3;
        }
        const double volume = out.sides[0].volume + out.sides[1].volume;
        out.error = std::abs(volume - out.original) / out.original;
        return out.error < 1.e-6 ? 1 : -4;
    }
};
} // namespace zenith::mesh
