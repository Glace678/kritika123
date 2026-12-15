// 【模块职责】验证有向三角网格成对半边和每点单一邻接扇，用近场坐标测有向体积。
// 【上游入口与下游输出】场景碎块与任意平面切割共用；传入点、面访问器与外部预分配的工作区。
// 【线程模型与不变量】不使用全局顶点表。不接受开边、同向双边、多个邻接扇共享顶点、零面积或反向整体。
// 【安全修改指南（供人类与轻量 AI 阅读）】调整容差必须同时复测极小切片和真实开口输入，不能只数无向边。
#pragma once
#include "vectors.hpp"
#include <array>
#include <cstdint>
#include <span>

namespace zenith::mesh
{
using physics::Vector;
using Index = std::uint32_t;
using Triangle = std::array<Index, 3>;

struct Edge
{
    std::uint64_t key;
    Index id;
    bool forward;
};

struct Fan
{
    Index start;
    Index degree;
};

struct Scratch
{
    std::span<Edge> edges;
    std::span<Index> opposite;
    std::span<Fan> stars;

    void record(Index id, Index a, Index b)
    {
        const auto key = (std::uint64_t(std::min(a, b)) << 32) | std::max(a, b);
        edges[id] = {key, id, a < b};
        stars[a].start = id;
        stars[a].degree++;
    }

    bool pair(Index length)
    {
        auto sorted = edges.first(length);
        std::sort(sorted.begin(), sorted.end(), [](Edge a, Edge b) {
            return a.key < b.key;
        });
        for (Index i = 0; i < length; i += 2)
        {
            const auto a = edges[i];
            const auto b = edges[i + 1];
            if (a.key != b.key || a.forward == b.forward || (i && edges[i - 1].key == a.key))
            {
                return false;
            }
            opposite[a.id] = b.id;
            opposite[b.id] = a.id;
        }
        return true;
    }

    bool singleFan(Fan fan) const
    {
        if (fan.degree < 3)
        {
            return false;
        }
        Index at = fan.start;
        for (Index step = 1; step <= fan.degree; ++step)
        {
            const Index reverse = opposite[at];
            at = reverse % 3 == 2 ? reverse - 2 : reverse + 1;
            if (at == fan.start)
            {
                return step == fan.degree;
            }
        }
        return false;
    }

    template <class Point, class Face>
    double volume(Index vertices, Index triangles, Point point, Face face)
    {
        if (vertices < 4 || triangles < 4 || triangles % 2 || vertices > stars.size())
        {
            return 0;
        }
        if (triangles > edges.size() / 3 || triangles > opposite.size() / 3)
        {
            return 0;
        }
        std::fill_n(stars.begin(), vertices, Fan{});
        const Vector origin = point(0);
        long double six = 0;
        for (Index i = 0; i < triangles; ++i)
        {
            const auto tri = face(i);
            if (std::max({tri[0], tri[1], tri[2]}) >= vertices)
            {
                return 0;
            }
            const Vector a = point(tri[0]);
            const Vector b = point(tri[1]);
            const Vector c = point(tri[2]);
            const Vector normal = (b - a).cross(c - a);
            if (!(normal.dot(normal) > 0))
            {
                return 0;
            }
            six += (a - origin).dot(normal);
            for (Index k = 0; k < 3; ++k)
            {
                record(3 * i + k, tri[k], tri[(k + 1) % 3]);
            }
        }
        if (!(six > 0) || !std::isfinite(six) || !pair(3 * triangles))
        {
            return 0;
        }
        for (const Fan fan : stars.first(vertices))
        {
            if (!singleFan(fan))
            {
                return 0;
            }
        }
        return static_cast<double>(six / 6);
    }
};
} // namespace zenith::mesh
