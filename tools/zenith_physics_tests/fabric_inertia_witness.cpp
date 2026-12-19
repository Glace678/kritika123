// 【模块职责】逐位核对衣物标架惯性中的向量限幅、正负零和非平凡旋转。
// 【上游入口与下游输出】读取现有 State/Program；输出每个合法台架输入的逐位对照总数。
// 【线程模型与不变量】只在明确支持 AVX2 的主机执行；非本平台回报不支持而非通过。
// 【安全修改指南】保留精确 sqrt 与原限幅边界；测试不替代原生衣物几何或时延验证。
#include "../../zenith/physics/fabric_solver.hpp"
#include <bit>
#include <cmath>
#include <cstdint>
#include <iostream>

namespace fabric = zenith::fabric;
namespace dynamics = zenith::physics;

#ifdef ZENITH_ROD_LANES
static bool same(double a, double b)
{
    return std::bit_cast<std::uint64_t>(a) == std::bit_cast<std::uint64_t>(b);
}

static bool same(fabric::Vector a, fabric::Vector b)
{
    return same(a.x, b.x) && same(a.y, b.y) && same(a.z, b.z);
}

static bool same(fabric::Rotation a, fabric::Rotation b)
{
    return same(a.scalar, b.scalar) && same(a.axis, b.axis);
}

__attribute__((target("avx2")))
static bool clampPair()
{
    using V = fabric::Vector;
    const std::array<V, 4> boundary{
        V{-0., 0., -0.}, V{std::nextafter(.3, 0.), -0., 0.},
        V{-.3, 0., -0.}, V{std::nextafter(.3, 1.), -0., 0.}};
    const std::array<V, 4> general{
        V{.01, -.01, 0.}, V{-.03, .01, -.02}, V{-.19, .20, -.13}, V{1., -.7, 7.}};
    for (const auto &choices : {boundary, general})
    {
        const auto actual = fabric::lanes::clampInertia(fabric::lanes::Triple::read(choices));
        for (unsigned lane = 0; lane < choices.size(); ++lane)
        {
            if (!same(actual.lane(lane), fabric::clampLength(choices[lane], .3)))
            {
                return false;
            }
        }
    }
    return true;
}

static fabric::State fixture(int kind)
{
    fabric::State initial;
    for (int rod = 0; rod < fabric::rods; ++rod)
    {
        const double phase = .10 + .02 * rod;
        initial.frame[rod] = dynamics::exponential({phase, .029 * kind, .008});
        initial.previous[rod] = dynamics::exponential({phase, .029 * kind + .001, .009});
        if (kind == 2)
        {
            initial.previous[rod] = dynamics::exponential({-.6, .34, phase});
        }
        if (kind == 3)
        {
            initial.previous[rod] = dynamics::exponential({phase * 3.13, .34, .32});
        }
    }
    return initial;
}

__attribute__((target("avx2")))
static bool directorPair(int kind)
{
    auto original = fixture(kind);
    auto scalar = original;
    auto parallel = original.frame;
    fabric::Body body;
    body.roll = .03 * kind - .06;
    scalar.inertiaDirectors(body);
    fabric::Pattern pattern;
    pattern.segment.fill(.041);
    fabric::lanes::Program solver;
    const auto root = dynamics::exponential({0., body.roll, 0.});
    solver.prepareInertia(original.frame, original.previous, pattern, root);
    solver.store(parallel);
    for (int rod = 0; rod < fabric::rods; ++rod)
    {
        if (!same(scalar.frame[rod], parallel[rod]) || !same(scalar.previous[rod], original.previous[rod]))
        {
            return false;
        }
    }
    return true;
}

static int compare()
{
    if (!clampPair())
    {
        return 1;
    }
    for (int kind = 0; kind < 4; ++kind)
    {
        if (!directorPair(kind))
        {
            return 2;
        }
    }
    std::cout << "clamp_cases=8 signed_zero=true director_frames=" << 4 * fabric::rods
              << " previous_frames=" << 4 * fabric::rods << " same_bits=true\n";
    return 0;
}
#endif

int main()
{
#ifdef ZENITH_ROD_LANES
    if (__builtin_cpu_supports("avx2"))
    {
        return compare();
    }
#endif
    std::cout << "SKIP: requires exact AVX2 runner\n";
    return 77;
}
