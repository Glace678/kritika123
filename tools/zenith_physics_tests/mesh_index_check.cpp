// 【模块职责】逐个比较两种有向半边配对结果和带误差界的耳切方向谓词。
// 【上游入口与下游输出】由 slice_check.py 独立编译，输出种子数、符号比对数和最大半边数。
// 【线程模型与不变量】只分配本次校验的私有工作区。重复边、同向边、断配不得返回成功。
// 【安全修改指南（供人类与轻量 AI 阅读）】对照组保留原排序和原长双精度容差；禁止用同一快速路径自证。
#include "../../zenith/physics/cap_loops.hpp"
#include <iostream>
#include <random>
#include <stdexcept>
#include <utility>

namespace
{
using namespace zenith::mesh;
using Arc = std::pair<Index, Index>;
using Arcs = std::vector<Arc>;

void require(bool valid, const char *message)
{
    if (!valid)
    {
        throw std::runtime_error(message);
    }
}

void add(Arcs &list, Index a, Index b)
{
    list.emplace_back(a, b);
    list.emplace_back(b, a);
}

Arcs wheel(Index size)
{
    Arcs edges;
    for (Index i = 0; i < size; ++i)
    {
        add(edges, i, (i + 1) % size);
        if (i > 1 && i + 1 < size)
        {
            add(edges, 0, i);
        }
    }
    return edges;
}

struct Pairing
{
    std::vector<Edge> edges;
    Loop opposite;
    std::vector<Fan> fans;
    std::vector<EdgeRow> rows;

    bool evaluate(Index vertices, const Arcs &arcs, bool indexed)
    {
        edges.resize(arcs.size());
        opposite.assign(arcs.size(), absent);
        fans.assign(vertices, Fan{});
        rows.clear();
        if (indexed)
        {
            rows.resize(vertices, EdgeRow{13, 17});
        }
        Scratch scratch{edges, opposite, fans, rows};
        for (Index i = 0; i < arcs.size(); ++i)
        {
            const auto [a, b] = arcs[i];
            scratch.record(i, a, b);
        }
        return scratch.pairMesh(vertices, arcs.size());
    }
};

void compare(Index vertices, const Arcs &arcs, bool expected)
{
    Pairing original;
    Pairing indexed;
    require(original.evaluate(vertices, arcs, false) == expected, "legacy classification");
    require(indexed.evaluate(vertices, arcs, true) == expected, "row classification");
    if (!expected)
    {
        return;
    }
    require(indexed.opposite == original.opposite, "opposite ids");
    for (Index i = 0; i < arcs.size(); ++i)
    {
        Index mate = indexed.opposite.at(i);
        require(i != mate && indexed.opposite.at(mate) == i, "involution");
        require(arcs.at(mate) == Arc{arcs[i].second, arcs[i].first}, "direction");
    }
}

void topology(std::uint64_t seed)
{
    std::mt19937_64 generator(seed);
    const Index vertices = 4 + generator() % 61;
    auto arcs = wheel(vertices);
    std::shuffle(arcs.begin(), arcs.end(), generator);
    const Arc first = arcs.front();
    compare(vertices, arcs, true);
    arcs.front() = {first.second, first.first};
    compare(vertices, arcs, false);
    arcs.front() = {vertices, vertices + 1};
    compare(vertices + 2, arcs, false);
    arcs.front() = first;
    add(arcs, first.first, first.second);
    compare(vertices, arcs, false);
}

Index capacity()
{
    constexpr Index vertices = 65535;
    constexpr Index limit = 3 * 131072;
    Arcs edges;
    edges.reserve(limit);
    for (Index stride = 1; edges.size() < limit; ++stride)
    {
        for (Index i = 0; i < vertices && edges.size() < limit; ++i)
        {
            add(edges, i, (i + stride) % vertices);
        }
    }
    compare(vertices, edges, true);
    return edges.size();
}

double unit(std::mt19937_64 &generator)
{
    return std::ldexp(double(generator() >> 11), -52) - 1;
}

Index orientations(std::uint64_t seed)
{
    std::mt19937_64 generator(seed);
    const double size = std::ldexp(1.0, int(seed % 60) - 33);
    const Flat a{unit(generator) * size, unit(generator) * size};
    const Flat b{unit(generator) * size, unit(generator) * size};
    const double t = .5 + .5 * unit(generator);
    Flat middle{a.u + (b.u - a.u) * t, a.v + (b.v - a.v) * t};
    const Flat other{unit(generator) * size, unit(generator) * size};
    Cover source;
    source.xy = {a, b, middle, other};
    if (seed % 2 == 0)
    {
        source.xy[2].u = std::nextafter(middle.u, b.u);
    }
    const double guard = source.orientationGuard({0, 1, 2, 3});
    Index signs = 0;
    for (const auto point : source.xy)
    {
        require(Cover::outside(a, b, point, guard) == (turn(a, b, point) < 0), "forward sign");
        require(Cover::outside(b, a, point, guard) == (turn(b, a, point) < 0), "reverse sign");
        signs += 2;
    }
    return signs;
}
} // namespace

int main()
{
    unsigned completed = 0;
    unsigned signs = 0;
    for (std::uint64_t seed = 1; seed <= 10000; ++seed)
    {
        topology(seed);
        ++completed;
    }
    for (std::uint64_t seed = 1; seed <= 100000; ++seed)
    {
        signs += orientations(seed);
    }
    const auto maximum = capacity();
    std::cout << "{\"seeds\":" << completed << ",\"signs\":" << signs;
    std::cout << ",\"maximum_edges\":" << maximum << "}\n";
}
