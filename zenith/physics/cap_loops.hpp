// 【模块职责】在剖平面局部坐标中重建有向约当环，按包含关系分配孔并经可见桥和耳切法封口。
// 【上游入口与下游输出】输入半边交点编号和反向边界，输出面向正法线的公共盖面及其孔数。
// 【线程模型与不变量】每个交点必须恰有一个入边和出边；孔桥在最终三角网格中具有成对反向半边。
// 【安全修改指南（供人类与轻量 AI 阅读）】不能仅按极角排序凹截面。变更谓词后重跑带孔环、多环和过顶点负对照。
#pragma once
#include "manifold.hpp"
#include <algorithm>
#include <limits>
#include <vector>

namespace zenith::mesh
{
using Loop = std::vector<Index>;
using Faces = std::vector<Triangle>;
constexpr Index absent = std::numeric_limits<Index>::max();

struct Flat
{
    double u;
    double v;
};

inline long double turn(Flat a, Flat b, Flat c)
{
    const long double first = static_cast<long double>(b.u - a.u) * (c.v - a.v);
    const long double second = static_cast<long double>(b.v - a.v) * (c.u - a.u);
    // 近轴平行时叉积的两个乘积都很小，但投影相减的舍入误差由坐标本身决定。
    const double span = std::max({std::abs(a.u - b.u), std::abs(a.v - b.v),
                                 std::abs(c.u - a.u), std::abs(c.v - a.v)});
    const double scale = std::max({span, std::abs(a.u), std::abs(a.v)});
    const auto tolerance = 128 * std::numeric_limits<double>::epsilon() * scale * span;
    return std::abs(first - second) <= tolerance ? 0 : first - second;
}

inline bool crosses(Flat a, Flat b, Flat c, Flat d)
{
    if (std::max(a.u, b.u) < std::min(c.u, d.u) || std::max(c.u, d.u) < std::min(a.u, b.u))
    {
        return false;
    }
    if (std::max(a.v, b.v) < std::min(c.v, d.v) || std::max(c.v, d.v) < std::min(a.v, b.v))
    {
        return false;
    }
    return turn(a, b, c) * turn(a, b, d) <= 0 && turn(c, d, a) * turn(c, d, b) <= 0;
}

inline bool inSector(Flat prev, Flat vertex, Flat next, Flat target)
{
    const auto corner = turn(prev, vertex, next);
    const auto leftIn = turn(prev, vertex, target);
    const auto leftOut = turn(vertex, next, target);
    if (corner > 0)
    {
        return leftIn > 0 && leftOut > 0;
    }
    if (corner < 0)
    {
        return leftIn > 0 || leftOut > 0;
    }
    const double dot = (prev.u - vertex.u) * (next.u - vertex.u)
                     + (prev.v - vertex.v) * (next.v - vertex.v);
    if (dot > 0)
    {
        const double along = (prev.u - vertex.u) * (target.u - vertex.u)
                           + (prev.v - vertex.v) * (target.v - vertex.v);
        return leftIn != 0 || along < 0;
    }
    return leftIn > 0 && leftOut > 0;
}

struct Contour
{
    Loop ids;
    long double twiceArea = 0;
    std::vector<Index> holes;
};

struct Cover
{
    std::vector<Flat> xy;
    std::vector<Contour> contours;
    Faces caps;
    Index holes = 0;

    long double area(const Loop &ids) const
    {
        long double twice = 0;
        const Flat first = xy[ids.front()];
        for (Index i = 1; i + 1 < ids.size(); ++i)
        {
            twice += turn(first, xy[ids[i]], xy[ids[i + 1]]);
        }
        return twice;
    }

    bool trace(Loop &next)
    {
        for (Index first = 0; first < next.size(); ++first)
        {
            if (next[first] == absent)
            {
                continue;
            }
            Loop ids;
            Index at = first;
            do
            {
                if (at >= next.size() || next[at] == absent || ids.size() >= next.size())
                {
                    return false;
                }
                ids.push_back(at);
                const auto successor = next[at];
                next[at] = absent;
                at = successor;
            } while (at != first);
            const long double twice = area(ids);
            if (ids.size() < 3 || twice == 0)
            {
                return false;
            }
            contours.push_back({std::move(ids), twice, {}});
        }
        return !contours.empty();
    }

    bool inside(Flat point, const Loop &ids) const
    {
        bool result = false;
        Flat a = xy[ids.back()];
        for (Index id : ids)
        {
            const Flat b = xy[id];
            if ((a.v > point.v) != (b.v > point.v))
            {
                const auto direction = turn(a, b, point);
                result ^= (b.v > a.v) == (direction > 0);
            }
            a = b;
        }
        return result;
    }

    bool assignHoles()
    {
        for (Index h = 0; h < contours.size(); ++h)
        {
            const auto &hole = contours[h];
            if (hole.twiceArea > 0)
            {
                continue;
            }
            Index owner = absent;
            long double smallest = std::numeric_limits<long double>::max();
            const Flat sample = xy[hole.ids.front()];
            for (Index i = 0; i < contours.size(); ++i)
            {
                const auto &outer = contours[i];
                if (outer.twiceArea > 0 && outer.twiceArea < smallest && inside(sample, outer.ids))
                {
                    smallest = outer.twiceArea;
                    owner = i;
                }
            }
            if (owner == absent)
            {
                return false;
            }
            contours[owner].holes.push_back(h);
            holes++;
        }
        return true;
    }

    bool clear(Index a, Index b, const Loop &border) const
    {
        Index last = border.back();
        for (Index at : border)
        {
            const bool shared = at == a || at == b || last == a || last == b;
            if (!shared && crosses(xy[a], xy[b], xy[last], xy[at]))
            {
                return false;
            }
            last = at;
        }
        return true;
    }

    bool visible(Index a, Index b, const Loop &merged, const Contour &domain) const
    {
        const Flat middle{(xy[a].u + xy[b].u) * .5, (xy[a].v + xy[b].v) * .5};
        if (!inside(middle, domain.ids) || !clear(a, b, merged))
        {
            return false;
        }
        for (Index h : domain.holes)
        {
            const auto &ids = contours[h].ids;
            if (inside(middle, ids) || !clear(a, b, ids))
            {
                return false;
            }
        }
        return true;
    }

    bool rightBefore(Index a, Index b) const
    {
        return xy[a].u < xy[b].u || (xy[a].u == xy[b].u && xy[a].v < xy[b].v);
    }

    Loop::const_iterator rightmost(const Loop &hole) const
    {
        return std::max_element(hole.begin(), hole.end(), [&](Index a, Index b) {
            return rightBefore(a, b);
        });
    }

    std::vector<Index> orderedHoles(const Contour &domain) const
    {
        struct HoleRight
        {
            Index hole;
            Index vertex;
        };
        std::vector<HoleRight> entries;
        entries.reserve(domain.holes.size());
        for (Index h : domain.holes)
        {
            entries.push_back({h, *rightmost(contours[h].ids)});
        }
        std::sort(entries.begin(), entries.end(), [&](HoleRight a, HoleRight b) {
            return rightBefore(b.vertex, a.vertex);
        });
        std::vector<Index> result;
        result.reserve(entries.size());
        for (const auto &entry : entries)
        {
            result.push_back(entry.hole);
        }
        return result;
    }

    bool join(Loop &merged, const Loop &hole, const Contour &domain) const
    {
        const auto right = rightmost(hole);
        const auto n = static_cast<Index>(merged.size());
        Index anchor = absent;
        double best = std::numeric_limits<double>::infinity();
        for (Index i = 0; i < n; ++i)
        {
            const Index prev = merged[(i + n - 1) % n];
            const Index id = merged[i];
            const Index next = merged[(i + 1) % n];
            const double u = xy[id].u - xy[*right].u;
            const double v = xy[id].v - xy[*right].v;
            const double distance = u * u + v * v;
            if (distance < best && distance > 0
                && inSector(xy[prev], xy[id], xy[next], xy[*right])
                && visible(id, *right, merged, domain))
            {
                anchor = i;
                best = distance;
            }
        }
        if (anchor == absent)
        {
            return false;
        }
        Loop bridge(right, hole.end());
        bridge.insert(bridge.end(), hole.begin(), right + 1);
        bridge.push_back(merged[anchor]);
        merged.insert(merged.begin() + anchor + 1, bridge.begin(), bridge.end());
        return true;
    }

    bool joinHoles(Loop &ring, const Contour &domain) const
    {
        if (domain.holes.empty())
        {
            return true;
        }
        for (Index h : orderedHoles(domain))
        {
            if (!join(ring, contours[h].ids, domain))
            {
                return false;
            }
        }
        return true;
    }

    // Only reject outside the same tolerance as turn(). The whole ring shares one conservative bound.
    double orientationGuard(const Loop &ring) const
    {
        double radius = 1;
        for (Index id : ring)
        {
            radius = std::max({radius, std::abs(xy[id].u), std::abs(xy[id].v)});
        }
        // span <= 2R, so turn()'s zero band <= 512 eps R^2. Allow a second margin for both products.
        return 2048 * std::numeric_limits<double>::epsilon() * radius * radius;
    }

    static bool outside(Flat a, Flat b, Flat point, double guard)
    {
        const double cross = (b.u - a.u) * (point.v - a.v) - (b.v - a.v) * (point.u - a.u);
        if (std::abs(cross) > guard)
        {
            return cross < 0;
        }
        return turn(a, b, point) < 0;
    }

    bool ear(Index a, Index b, Index c, const Loop &ring, double guard) const
    {
        if (turn(xy[a], xy[b], xy[c]) <= 0)
        {
            return false;
        }
        for (Index id : ring)
        {
            if (id == a || id == b || id == c)
            {
                continue;
            }
            const Flat point = xy[id];
            if (outside(xy[a], xy[b], point, guard) || outside(xy[b], xy[c], point, guard))
            {
                continue;
            }
            if (!outside(xy[c], xy[a], point, guard))
            {
                return false;
            }
        }
        return true;
    }

    bool triangulate(Loop ring)
    {
        const double guard = orientationGuard(ring);
        Index cursor = 0;
        Index misses = 0;
        while (ring.size() > 3)
        {
            const auto n = static_cast<Index>(ring.size());
            const Index a = ring[(cursor + n - 1) % n];
            const Index b = ring[cursor];
            const Index c = ring[(cursor + 1) % n];
            if (!ear(a, b, c, ring, guard))
            {
                cursor = (cursor + 1) % n;
                if (++misses >= n)
                {
                    return false;
                }
                continue;
            }
            caps.push_back({a, b, c});
            ring.erase(ring.begin() + cursor);
            cursor = (cursor + n - 2) % (n - 1);
            misses = 0;
        }
        if (ring.size() != 3 || turn(xy[ring[0]], xy[ring[1]], xy[ring[2]]) <= 0)
        {
            return false;
        }
        caps.push_back({ring[0], ring[1], ring[2]});
        return true;
    }

    template <class Convex>
    bool close(Loop &next, Convex convex)
    {
        if (!trace(next) || !assignHoles())
        {
            return false;
        }
        for (const auto &domain : contours)
        {
            if (domain.twiceArea < 0)
            {
                continue;
            }
            if (domain.holes.empty() && convex(domain.ids))
            {
                continue;
            }
            Loop ring = domain.ids;
            if (!joinHoles(ring, domain) || !triangulate(std::move(ring)))
            {
                return false;
            }
        }
        return !caps.empty();
    }
};
} // namespace zenith::mesh
