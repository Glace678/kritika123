// 【模块职责】以随机扫掠、独立多项式判界和原始边表核对合并桶、支撑法向及服饰小角近似。
// 【上游入口与下游输出】fabric_check 链接单独的连续性判定单元；每次用一万个种子输出原始命中与负对照数。
// 【线程模型与不变量】固定种子单线程顺序，穷举 14 个盒与 595 条材料边；随机方向网只给目标下界。
// 【安全修改指南（供人类与轻量 AI 阅读）】不要以射线端点代替全段；反向穿越、饱和桶和相切均须保留。
#include "fabric_solver.hpp"
#include <array>
#include <cmath>
#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <map>
#include <numbers>
#include <utility>

extern "C" int fabric_relative_check(const double *values);

namespace
{
using namespace zenith::fabric;

struct Counterexample
{
    double actual = 0.;
    double limit = 0.;
    Vector a{};
    Vector b{};
    int index = -1;
    bool hasMetric = false;
    bool hasVectors = false;
    bool hasIndex = false;

    static Counterexample metric(double measured, double bound)
    {
        Counterexample info{};
        info.actual = measured;
        info.limit = bound;
        info.hasMetric = true;
        return info;
    }

    static Counterexample vectors(Vector first, Vector second)
    {
        Counterexample info{};
        info.a = first;
        info.b = second;
        info.hasVectors = true;
        return info;
    }

    static Counterexample atIndex(int id, double measured = 0., double bound = 0., bool withMetric = false)
    {
        Counterexample info{};
        info.index = id;
        info.actual = measured;
        info.limit = bound;
        info.hasIndex = true;
        info.hasMetric = withMetric;
        return info;
    }
};

void printJsonNumber(double value)
{
    if (std::isfinite(value))
    {
        std::fprintf(stderr, "%.17g", value);
        return;
    }
    if (std::isnan(value))
    {
        std::fprintf(stderr, std::signbit(value) ? "\"-nan\"" : "\"nan\"");
        return;
    }
    std::fprintf(stderr, std::signbit(value) ? "\"-inf\"" : "\"inf\"");
}

void printJsonVector(const char *name, Vector v)
{
    std::fprintf(stderr, ",\"%s\":[", name);
    printJsonNumber(v.x);
    std::fputc(',', stderr);
    printJsonNumber(v.y);
    std::fputc(',', stderr);
    printJsonNumber(v.z);
    std::fputc(']', stderr);
}

void check(bool ok, const char *reason, int seed, const char *stage, const Counterexample &info = {})
{
    if (ok)
    {
        return;
    }
    std::fprintf(stderr, "{\"reason\":\"%s\",\"seed\":%d,\"stage\":\"%s\"", reason, seed, stage);
    if (info.hasIndex)
    {
        std::fprintf(stderr, ",\"index\":%d", info.index);
    }
    if (info.hasMetric)
    {
        std::fprintf(stderr, ",\"actual\":");
        printJsonNumber(info.actual);
        std::fprintf(stderr, ",\"limit\":");
        printJsonNumber(info.limit);
    }
    if (info.hasVectors)
    {
        printJsonVector("a", info.a);
        printJsonVector("b", info.b);
    }
    std::fprintf(stderr, "}\n");
    std::exit(1);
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
    int seeds = 0;
    int collapses = 0;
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
    bool zeroHitWitnessOk = false;

    double prunedRatio() const
    {
        return boxes > 0 ? 1.0 - static_cast<double>(retained) / static_cast<double>(boxes) : 0.0;
    }

    void print() const
    {
        std::printf("{\"seeds\":%d,\"collapses\":%d,\"links\":595,", seeds, collapses);
        std::printf("\"boxes\":%d,\"retained\":%d,\"direct\":%d,", boxes, retained, direct);
        std::printf("\"pruned_ratio\":%.17g,\"zero_hit_witness_ok\":%s,",
                    prunedRatio(), zeroHitWitnessOk ? "true" : "false");
        std::printf("\"adjusted\":%d,\"original_overlap\":%d,\"negative\":%d,\"feasible\":%d,",
                    adjusted, original, controls, candidates);
        std::printf("\"improved\":%d,\"angle_error\":%.17g,\"sample_surplus\":%.17g}\n",
                    better, angular, surplus);
    }
};

void zeroHitWitness(Summary &report)
{
    // 所有 14 个包围盒严格位于 [-2, 2]^3 且低于 AxisBins 饱和上限 31/32，远端查询须返回零掩码。
    Sweep bounds[tubes]{};
    for (int i = 0; i < tubes; ++i)
    {
        const double shift = -0.8 + 0.05 * i;
        bounds[i].low = {shift, -0.8, -0.8};
        bounds[i].high = {shift + 0.4, 0.8, 0.8};
    }
    Envelope envelope{};
    envelope.build(bounds);
    const Vector a{10., 10., 10.};
    const Vector b{11., 11., 11.};
    const unsigned mask = envelope.candidates(envelope.endpoint(a), b);
    check(mask == 0U, "broadphase zero-hit witness failed", 0, "zeroHitWitness",
          Counterexample::metric(static_cast<double>(mask), 0.));
    report.zeroHitWitnessOk = true;
}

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
    const unsigned mask = envelope.candidates(envelope.endpoint(a), b);
    check(mask == envelope.candidates(envelope.endpoint(b), a), "asymmetric interval", seed, "bins",
          Counterexample::vectors(a, b));
    for (int i = 0; i < tubes; ++i)
    {
        const bool direct = !bounds[i].outside(a, b);
        const bool selected = mask & (1U << i);
        check(!direct || selected, "lost candidate", seed, "bins", Counterexample::atIndex(i));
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
    check(std::abs(n.norm() - 1.) < 1.e-10 && before.minimum(n) > 1., "unsafe witness", seed, "benchmark",
          Counterexample::metric(before.minimum(n), 1.));
    check(support.margin >= previous && support.margin == after.minimum(n), "worsened plane", seed, "benchmark",
          Counterexample::metric(support.margin, previous));
    report.better += support.margin > previous + 1.e-9;
    for (auto trial : grid)
    {
        if (std::min(before.a.dot(trial), before.b.dot(trial)) >= Support::safe)
        {
            const double value = std::min(after.a.dot(trial), after.b.dot(trial));
            const double delta = value - support.margin;
            report.surplus = std::max(report.surplus, delta);
            check(value <= support.margin + 1.e-12, "lost support candidate", seed, "benchmark",
                  Counterexample::metric(delta, 1.e-12));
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
    check(classify(before, {before.a * -1., before.b * -1.}) == 0, "missed crossing", seed, "sweepTrial",
          Counterexample::vectors(before.a, before.b));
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
    check(classify(before, solved) == 1 && std::isfinite(speed.norm()), "unsafe path", seed, "sweepTrial",
          Counterexample::vectors(solved.a, solved.b));
}

void collapsingAxis(int seed, Summary &report)
{
    const double z = 2. + seed / 10000.;
    for (const auto sign : {-1., 1.})
    {
        const double x = 1. + sign * 2.e-7;
        const Relative before{{x, .7, -z}, {x, -.7, -z}};
        const Relative after{{x, -.7, z}, {x, .7, z}};
        const int actual = classify(before, after);
        const int expected = int(sign > 0);
        check(actual == expected, "collapsed capsule boundary", seed, "collapsingAxis",
              Counterexample::metric(actual, expected));
        ++report.collapses;
    }
}

void smallAngle(Random &rng, int seed, Summary &report)
{
    auto axis = rng.point(1.);
    const double sine = seed % 2 ? rng.next() * .05 : .05 + ((seed % 9) - 4) * 1.e-15;
    axis = axis * (sine / axis.norm());
    const auto q = Rotation{(seed % 3 ? 1. : -1.) * std::sqrt(1. - sine * sine), axis}.normalized();
    const auto error = (materialTurn(q) - logTurn(q)).norm();
    check(error <= 2.e-16, "rotation series", seed, "smallAngle", Counterexample::metric(error, 2.e-16));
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
    check(pattern.count == 595 && expected.size() == 595, "constraint count", 0, "topology",
          Counterexample::metric(pattern.count, 595.));
    for (int i = 0; i < pattern.count; ++i)
    {
        const auto &e = pattern.edges[i];
        const auto j = expected.find({e.a, e.b});
        check(j != expected.end(), "missing or duplicate spring", i, "topology", Counterexample::atIndex(i));
        check(e.alpha == j->second / (tick * tick), "incorrect compliance", i, "topology",
              Counterexample::atIndex(i, e.alpha, j->second / (tick * tick), true));
        check(e.rest == (rest[e.a] - rest[e.b]).norm(), "incorrect rest length", i, "topology",
              Counterexample::atIndex(i, e.rest, (rest[e.a] - rest[e.b]).norm(), true));
        expected.erase(j);
    }
    check(expected.empty(), "unknown spring", 0, "topology", Counterexample::metric(expected.size(), 0.));
}

void runSeed(int seed, const Directions &grid, Summary &report)
{
    Random rng{static_cast<std::uint32_t>(seed) * 0x9e3779b9U};
    bins(rng, seed, report);
    sweepTrial(rng, grid, seed, report);
    collapsingAxis(seed, report);
    smallAngle(rng, seed, report);
    ++report.seeds;
}

int parseSeed(int argc, char **argv)
{
    if (argc == 1)
    {
        return 0;
    }
    if (argc == 3 && std::strcmp(argv[1], "--seed") == 0)
    {
        char *end = nullptr;
        const long parsed = std::strtol(argv[2], &end, 10);
        if (end && *end == '\0' && parsed >= 1 && parsed <= 100000000)
        {
            return static_cast<int>(parsed);
        }
    }
    check(false, "invalid arguments", 0, "cli");
    return 0;
}
} // namespace

int main(int argc, char **argv)
{
    const int singleSeed = parseSeed(argc, argv);
    topology();
    Summary report{};
    zeroHitWitness(report);
    const auto grid = directions();
    if (singleSeed > 0)
    {
        runSeed(singleSeed, grid, report);
    }
    else
    {
        for (int seed = 1; seed <= 10000; ++seed)
        {
            runSeed(seed, grid, report);
        }
        check(report.retained < report.boxes, "broadphase retained all boxes", 0, "broadphase",
              Counterexample::metric(static_cast<double>(report.retained), static_cast<double>(report.boxes - 1)));
        const double ratio = report.prunedRatio();
        check(ratio >= 0.30, "broadphase pruning ratio too low", 0, "broadphase",
              Counterexample::metric(ratio, 0.30));
    }
    report.print();
}
