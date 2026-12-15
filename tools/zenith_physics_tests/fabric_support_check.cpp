// 【模块职责】以随机扫掠、独立多项式判界和原始边表核对合并桶、支撑法向及服饰小角近似。
// 【上游入口与下游输出】fabric_check 链接单独的连续性判定单元；每次用一万个种子输出原始命中与负对照数。
// 【线程模型与不变量】固定种子单线程顺序，穷举 14 个盒与 595 条材料边；随机方向网只给目标下界。
// 【安全修改指南（供人类与轻量 AI 阅读）】不要以射线端点代替全段；反向穿越、饱和桶和相切均须保留。
#include "fabric_solver.hpp"
#include <array>
#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <map>
#include <numbers>
#include <utility>

extern "C" int fabric_relative_check(const double *values);

namespace
{
using namespace zenith::fabric;

void check(bool ok, const char *reason, int seed)
{
    if (!ok)
    {
        std::fprintf(stderr, "%s seed=%d\n", reason, seed);
        std::exit(1);
    }
}

struct Random
{
    std::uint32_t bits;

    double next()
    {
        bits ^= bits << 13;
        bits ^= bits >> 17;
        bits ^= bits << 5;
        return bits / 4294967296.;
    }

    Vector point(double radius)
    {
        return Vector{next() - .5, next() - .5, next() - .5} * (2 * radius);
    }
};

struct Summary
{
    int boxes = 0;
    int retained = 0;
    int direct = 0;
    int adjusted = 0;
    int original = 0;
    int controls = 0;
    int candidates = 0;
    int better = 0;
    double angular = 0.;
    double surplus = 0.;

    void print() const
    {
        std::printf("{\"seeds\":10000,\"collapses\":20000,\"links\":595,");
        std::printf("\"boxes\":%d,\"retained\":%d,\"direct\":%d,", boxes, retained, direct);
        std::printf("\"adjusted\":%d,\"original_overlap\":%d,\"negative\":%d,\"feasible\":%d,",
                    adjusted, original, controls, candidates);
        std::printf("\"improved\":%d,\"angle_error\":%.17g,\"sample_surplus\":%.17g}\n",
                    better, angular, surplus);
    }
};

void bins(Random &rng, int seed, Summary &report)
{
    Sweep bounds[tubes]{};
    for (auto &box : bounds)
    {
        const auto center = rng.point(1.7);
        const auto radius = Vector{rng.next(), rng.next(), rng.next()} * .3;
        box.low = center - radius;
        box.high = center + radius;
    }
    Vector a = rng.point(3.);
    Vector b = rng.point(seed % 2 ? 12. : 1.);
    if (seed % 3 == 0)
    {
        b = bounds[seed % tubes].low;
    }
    if (seed % 5 == 0)
    {
        const double z = (seed % 65 - 32) / 32.;
        bounds[0].low = bounds[0].high = {z, z, z};
        a = bounds[0].high;
    }
    Envelope envelope{};
    envelope.build(bounds);
    const unsigned mask = envelope.candidates(a, b);
    check(mask == envelope.candidates(b, a), "asymmetric interval", seed);
    for (int i = 0; i < tubes; ++i)
    {
        const bool direct = !bounds[i].outside(a, b);
        const bool selected = mask & (1U << i);
        check(!direct || selected, "lost candidate", seed);
        report.direct += direct;
        report.retained += selected;
        ++report.boxes;
    }
}

int classify(Relative before, Relative after)
{
    double values[12];
    write(values, before.a);
    write(values + 3, before.b);
    write(values + 6, after.a);
    write(values + 9, after.b);
    return fabric_relative_check(values);
}

using Directions = std::array<Vector, 512>;

Directions directions()
{
    Directions grid{};
    for (int i = 0; i < 512; ++i)
    {
        const double x = (i / 16 + .5) / 32.;
        const double r = std::sqrt(1. - x * x);
        const double theta = (i % 16) * std::numbers::pi / 8.;
        grid[i] = {x, r * std::cos(theta), r * std::sin(theta)};
    }
    return grid;
}

void benchmark(const Directions &grid, Relative before, Relative after, int seed, Summary &report)
{
    const Vector start{1., 0., 0.};
    const double previous = after.minimum(start);
    Support support{before, after, start, previous};
    const auto endpoint = after.centerDelta();
    if (endpoint.norm() > 1.e-10)
    {
        support.candidate(endpoint * (1. / endpoint.norm()));
    }
    support.improve();
    const auto n = support.normal;
    check(std::abs(n.norm() - 1.) < 1.e-10 && before.minimum(n) > 1., "unsafe witness", seed);
    check(support.margin >= previous && support.margin == after.minimum(n), "worsened plane", seed);
    report.better += support.margin > previous + 1.e-9;
    for (auto trial : grid)
    {
        if (std::min(before.a.dot(trial), before.b.dot(trial)) >= Support::safe)
        {
            const double value = std::min(after.a.dot(trial), after.b.dot(trial));
            report.surplus = std::max(report.surplus, value - support.margin);
            check(value <= support.margin + 1.e-9, "lost support candidate", seed);
            ++report.candidates;
        }
    }
}

void sweepTrial(Random &rng, const Directions &grid, int seed, Summary &report)
{
    const double d = seed % 11 ? 1.00001 + rng.next() * 2. : 1.000003;
    Relative before{{d, -rng.next() * 4., 0.}, {d, rng.next() * 4., 0.}};
    Relative after{rng.point(5.), rng.point(5.)};
    if (seed % 5 == 0)
    {
        before.a = before.b = {d, 0., 0.};
        after.b = after.a;
    }
    if (seed % 7 == 0)
    {
        after = {before.a * -1., before.b * -1.};
    }
    benchmark(grid, before, after, seed, report);
    check(classify(before, {before.a * -1., before.b * -1.}) == 0, "missed crossing", seed);
    ++report.controls;
    report.original += classify(before, after) == 0;
    Sweep test{};
    const Vector radius{.03 + rng.next(), .03 + rng.next(), .03 + rng.next()};
    test.inverse = {1. / radius.x, 1. / radius.y, 1. / radius.z};
    test.start = {before.a.scaled(radius) * -1., before.b.scaled(radius) * -1.};
    test.finish = {after.a.scaled(radius) * -1., after.b.scaled(radius) * -1.};
    test.low = {-9., -9., -9.};
    test.high = {9., 9., 9.};
    Vector result{};
    Vector speed = rng.point(.4);
    report.adjusted += test.project({}, result, speed);
    const auto correction = result.scaled(test.inverse);
    const Relative solved{after.a + correction, after.b + correction};
    check(classify(before, solved) == 1 && std::isfinite(speed.norm()), "unsafe path", seed);
}

void collapsingAxis(int seed)
{
    const double z = 2. + seed / 10000.;
    for (const auto sign : {-1., 1.})
    {
        const double x = 1. + sign * 2.e-7;
        const Relative before{{x, .7, -z}, {x, -.7, -z}};
        const Relative after{{x, -.7, z}, {x, .7, z}};
        check(classify(before, after) == int(sign > 0), "collapsed capsule boundary", seed);
    }
}

void smallAngle(Random &rng, int seed, Summary &report)
{
    auto axis = rng.point(1.);
    const double sine = seed % 2 ? rng.next() * .05 : .05 + ((seed % 9) - 4) * 1.e-15;
    axis = axis * (sine / axis.norm());
    const auto q = Rotation{(seed % 3 ? 1. : -1.) * std::sqrt(1. - sine * sine), axis}.normalized();
    const auto error = (materialTurn(q) - logTurn(q)).norm();
    check(error <= 2.e-15, "rotation series", seed);
    report.angular = std::max(report.angular, error);
}

void topology()
{
    Nodes rest{};
    std::map<std::pair<int, int>, double> expected;
    for (int i = 0; i < panel; ++i)
    {
        rest[i] = {i % 10 * .03, i / 10 * .07, i * .001};
        if (i < 10)
        {
            continue;
        }
        expected[{i - 10, i}] = 1.5e-7;
        if (i % 10)
        {
            expected[{i - 1, i}] = 2.7e-7;
            expected[{i - 11, i}] = 3.e-6;
            expected[{i - 10, i - 1}] = 3.e-6;
        }
        if (i % 10 > 1)
        {
            expected[{i - 2, i}] = 8.e-6;
        }
        if (i >= 20)
        {
            expected[{i - 20, i}] = 8.e-6;
        }
    }
    Pattern pattern{};
    pattern.connect(rest);
    check(pattern.count == 595 && expected.size() == 595, "constraint count", 0);
    for (int i = 0; i < pattern.count; ++i)
    {
        const auto &e = pattern.edges[i];
        const auto j = expected.find({e.a, e.b});
        check(j != expected.end(), "missing or duplicate spring", i);
        check(e.alpha == j->second / (tick * tick), "incorrect compliance", i);
        check(e.rest == (rest[e.a] - rest[e.b]).norm(), "incorrect rest length", i);
        expected.erase(j);
    }
    check(expected.empty(), "unknown spring", 0);
}
} // namespace

int main()
{
    topology();
    Summary report{};
    const auto grid = directions();
    for (int seed = 1; seed <= 10000; ++seed)
    {
        Random rng{static_cast<std::uint32_t>(seed) * 0x9e3779b9U};
        bins(rng, seed, report);
        sweepTrial(rng, grid, seed, report);
        collapsingAxis(seed);
        smallAngle(rng, seed, report);
    }
    report.print();
}
