// 【模块职责】把显式三角面和高度场小块纳入同一棵按表面积代价分割的静态包围树。
// 【上游入口与下游输出】加载时只复制已给世界坐标几何。运行时每条探针沿树近端优先访问真实三角面。
// 【线程模型与不变量】构建期可分配；所有查询复用只读树，不改网格，射线栈有严格深度界。
// 【安全修改指南（供人类与轻量 AI 阅读）】地形沿 (1,0) 至 (0,1) 对角线剖分。若实际渲染另有拓扑，应直接传面。
#pragma once
#include "lens_query.hpp"
#include "../../engine_physics_next/zenith_bridge.h"
#include <vector>

namespace zenith::cinema
{
constexpr Index block = 4;
constexpr int bands = 12;

struct Item
{
    Bounds limits;
    Index first;
    Index weight;
    bool patch;
};

struct Node
{
    Bounds limits{};
    Index begin = 0;
    Index end = 0;
    Index left = none;
    Index right = none;
};

struct Bucket
{
    Bounds limits{};
    Index weight = 0;
};

struct Split
{
    int axis = 0;
    double start = 0;
    double scale = 0;
    int boundary = -1;
    double cost = 1.e300;

    int band(const Item &item) const
    {
        const double center = component(item.limits.center(), axis);
        return std::clamp(int((center - start) * scale), 0, bands - 1);
    }

    void evaluate(const std::vector<Item> &items, const Node &node, Bounds centers, int d)
    {
        const double size = component(centers.high - centers.low, d);
        if (size <= 1.e-10)
        {
            return;
        }
        Split option{d, component(centers.low, d), bands / size};
        Bucket bins[bands]{};
        for (Index i = node.begin; i < node.end; ++i)
        {
            const auto &item = items[i];
            auto &bin = bins[option.band(item)];
            bin.limits.join(item.limits);
            bin.weight += item.weight;
        }
        Bucket back{};
        double suffix[bands]{};
        for (int i = bands - 1; i > 0; --i)
        {
            back.limits.join(bins[i].limits);
            back.weight += bins[i].weight;
            suffix[i] = back.limits.surface() * back.weight;
        }
        Bucket front{};
        for (int i = 0; i < bands - 1; ++i)
        {
            front.limits.join(bins[i].limits);
            front.weight += bins[i].weight;
            const double next = front.limits.surface() * front.weight + suffix[i + 1];
            if (next < cost)
            {
                option.cost = next;
                option.boundary = i;
                *this = option;
            }
        }
    }
};

struct Ground
{
    std::vector<float> height;
    Index width = 0;
    Index rows = 0;
    double dx = 0;
    double dz = 0;

    // 只有宿主明确宣告整幅网格是闭合地面域时，才使用其 X/Z 外边界。
    bool supports(Vector origin, double radius) const
    {
        return !height.empty() && origin.x >= radius && origin.z >= radius
            && origin.x <= (width - 1) * dx - radius && origin.z <= (rows - 1) * dz - radius;
    }

    static double edge(double at, double movement, double extent, double inset)
    {
        if (movement > 0.)
        {
            return (extent - inset - at) / movement;
        }
        if (movement < 0.)
        {
            return (inset - at) / movement;
        }
        return 1.;
    }

    double travel(Vector origin, Vector movement, double radius) const
    {
        const double x = edge(origin.x, movement.x, (width - 1) * dx, radius);
        const double z = edge(origin.z, movement.z, (rows - 1) * dz, radius);
        return std::clamp(std::min(x, z), 0., 1.);
    }

    Vector point(Index x, Index z) const
    {
        return {double(x) * dx, height[x + z * width], double(z) * dz};
    }
    bool above(Vector origin) const
    {
        if (height.empty() || origin.x < 0 || origin.z < 0)
        {
            return true;
        }
        const double u = origin.x / dx;
        const double v = origin.z / dz;
        if (u > width - 1 || v > rows - 1)
        {
            return true;
        }
        const auto x = std::min(Index(u), width - 2);
        const auto z = std::min(Index(v), rows - 2);
        const double s = u - x;
        const double t = v - z;
        const double b = point(x + 1, z).y;
        const double c = point(x, z + 1).y;
        // 这里的高度网格明确定义为实心下界；洞穴或双面薄片必须提供独立三角形。
        const double floor = s + t <= 1. ? (1 - s - t) * point(x, z).y + s * b + t * c
            : (s + t - 1) * point(x + 1, z + 1).y + (1 - t) * b + (1 - s) * c;
        return origin.y >= floor;
    }

    bool copy(const KpuCameraGeometry &input, std::vector<Item> &items)
    {
        width = input.width;
        rows = input.height;
        dx = input.dx;
        dz = input.dz;
        if (!width && !rows)
        {
            return !input.heights;
        }
        if (!input.heights || width < 2 || rows < 2 || width > 4096 || rows > 4096 || width * rows > 4194304)
        {
            return false;
        }
        if (!(dx >= 1.e-5 && dz >= 1.e-5 && width * dx <= 1.e6 && rows * dz <= 1.e6))
        {
            return false;
        }
        height.assign(input.heights, input.heights + width * rows);
        for (auto value : height)
        {
            if (!(std::abs(value) <= 1.e6))
            {
                return false;
            }
        }
        for (Index z = 0; z + 1 < rows; z += block)
        {
            for (Index x = 0; x + 1 < width; x += block)
            {
                append(items, x, z);
            }
        }
        return true;
    }
    void append(std::vector<Item> &items, Index x, Index z) const
    {
        const Index right = std::min(x + block, width - 1);
        const Index bottom = std::min(z + block, rows - 1);
        Bounds bounds{};
        for (Index v = z; v <= bottom; ++v)
        {
            for (Index u = x; u <= right; ++u)
            {
                bounds.add(point(u, v));
            }
        }
        items.push_back({bounds, x + z * width, 2 * (right - x) * (bottom - z), true});
    }
    void query(Index first, Index offset, const Lens &lens, Hit &hit) const
    {
        const Index left = first % width;
        const Index top = first / width;
        const Index right = std::min(left + block, width - 1);
        const Index bottom = std::min(top + block, rows - 1);
        for (Index z = top; z < bottom; ++z)
        {
            for (Index x = left; x < right; ++x)
            {
                const Vector a = point(x, z);
                const Vector b = point(x + 1, z);
                const Vector c = point(x, z + 1);
                const Vector d = point(x + 1, z + 1);
                const double low = std::min({a.y, b.y, c.y, d.y});
                const double high = std::max({a.y, b.y, c.y, d.y});
                if (lens.entry({{a.x, low, a.z}, {d.x, high, d.z}}, hit.t) <= hit.t)
                {
                    const Index id = offset + 2 * (x + z * (width - 1));
                    lens.triangle(a, c, b, id, hit);
                    lens.triangle(b, c, d, id + 1, hit);
                }
            }
        }
    }
};

class Tree
{
    using Triangle = std::array<Vector, 3>;
    std::vector<Triangle> geometry;
    Ground ground;
    std::vector<Item> items;
    std::vector<Node> nodes;

    Index build(Index begin, Index end, int depth)
    {
        const Index current = static_cast<Index>(nodes.size());
        nodes.emplace_back();
        Node node{};
        node.begin = begin;
        node.end = end;
        Bounds centers{};
        Index weight = 0;
        for (Index i = begin; i < end; ++i)
        {
            node.limits.join(items[i].limits);
            centers.add(items[i].limits.center());
            weight += items[i].weight;
        }
        if (end > begin + 1 && depth < 40)
        {
            Split choice;
            choice.cost = node.limits.surface() * weight;
            for (int axis = 0; axis < 3; ++axis)
            {
                choice.evaluate(items, node, centers, axis);
            }
            if (choice.boundary >= 0)
            {
                const auto middle = std::partition(items.begin() + begin, items.begin() + end,
                    [&](const Item &item) {
                        return choice.band(item) <= choice.boundary;
                    });
                const Index cut = static_cast<Index>(middle - items.begin());
                if (cut > begin && cut < end)
                {
                    node.left = build(begin, cut, depth + 1);
                    node.right = build(cut, end, depth + 1);
                }
            }
        }
        nodes[current] = node;
        return current;
    }

    void visit(const Node &node, const Lens &lens, Hit &hit) const
    {
        for (Index i = node.begin; i < node.end; ++i)
        {
            const auto &item = items[i];
            // A single item has exactly the bounds already tested for its leaf.
            if (node.end != node.begin + 1 && lens.entry(item.limits, hit.t) > hit.t)
            {
                continue;
            }
            if (item.patch)
            {
                ground.query(item.first, static_cast<Index>(geometry.size()), lens, hit);
            }
            else
            {
                const auto &tri = geometry[item.first];
                lens.triangle(tri[0], tri[1], tri[2], item.first, hit);
            }
        }
    }

    bool append(const KpuCameraGeometry &input, Index id)
    {
        Bounds bounds;
        Triangle tri;
        for (int k = 0; k < 3; ++k)
        {
            const auto index = input.triangles[3 * id + k];
            if (index >= input.vertex_count)
            {
                return false;
            }
            tri[k] = read(input.xyz + 3 * index);
            if (!valid(tri[k]))
            {
                return false;
            }
            bounds.add(tri[k]);
        }
        if ((tri[1] - tri[0]).cross(tri[2] - tri[0]).norm() <= 1.e-16)
        {
            return false;
        }
        geometry.push_back(tri);
        items.push_back({bounds, id, 1, false});
        return true;
    }

  public:
    bool load(const KpuCameraGeometry &input)
    {
        if (input.face_count > 524288 || input.vertex_count > 1048576)
        {
            return false;
        }
        if ((input.face_count == 0) != (input.vertex_count == 0))
        {
            return false;
        }
        if (input.face_count && (!input.xyz || !input.triangles))
        {
            return false;
        }
        geometry.reserve(input.face_count);
        items.reserve(input.face_count);
        for (Index i = 0; i < input.face_count; ++i)
        {
            if (!append(input, i))
            {
                return false;
            }
        }
        if (!ground.copy(input, items))
        {
            return false;
        }
        if (!items.empty())
        {
            nodes.reserve(items.size() * 2);
            build(0, static_cast<Index>(items.size()), 0);
        }
        return true;
    }

    bool aboveGround(Vector origin) const
    {
        return ground.above(origin);
    }

    bool groundSupports(Vector origin, double radius) const
    {
        return ground.supports(origin, radius);
    }

    double groundTravel(Vector origin, Vector movement, double radius) const
    {
        return ground.travel(origin, movement, radius);
    }

    Hit cast(const Lens &lens) const
    {
        Hit hit{};
        if (nodes.empty())
        {
            return hit;
        }
        struct Pending { Index id; double entry; };
        Pending stack[48]; // Tree construction caps depth at 40.
        stack[0] = {0, lens.entry(nodes[0].limits, hit.t)};
        int count = 1;
        while (count)
        {
            const Pending next = stack[--count];
            if (next.entry > hit.t)
            {
                continue;
            }
            const Node &node = nodes[next.id];
            if (node.left == none)
            {
                visit(node, lens, hit);
                continue;
            }
            Pending far{node.left, lens.entry(nodes[node.left].limits, hit.t)};
            Pending near{node.right, lens.entry(nodes[node.right].limits, hit.t)};
            if (far.entry < near.entry)
            {
                std::swap(far, near);
            }
            if (far.entry <= hit.t)
            {
                stack[count++] = far;
            }
            if (near.entry <= hit.t)
            {
                stack[count++] = near;
            }
        }
        return hit;
    }
};
} // namespace zenith::cinema
