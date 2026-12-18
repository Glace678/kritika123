// 【模块职责】独立标量对账，覆盖干湿阈值、符号零、舍入方向和向量尾段。
// 【上游入口与下游输出】由 make projection_check 调用，比较五个输出数组与湿格计数。
// 【线程模型与不变量】每个进程串行测试；作用域外输入和末端哨兵不得被写入。
// 【安全修改指南】保留强制标量路径；不要把双精度守恒量提前转换成单精度。
#include "../../zenith/physics/portable_bits.hpp"
#include "../../engine_physics_next/water_projection.hpp"
#include <array>
#include <cfenv>
#include <cstdio>
#include <cstring>
#include <limits>
#include <random>
#include <vector>

using Cell = KpuWaterCell;
namespace project = zenith::water::projection;
using Buffers = std::array<std::vector<float>, 5>;

static unsigned reference(const std::vector<Cell> &cells, Buffers &buf, int count, float scale)
{
    auto &[h, bed, u, v, foam] = buf;
    unsigned wet = 0;
    for (int k = 0; k < count; ++k)
    {
        const auto &cell = cells[k];
        const float surface = cell.h > zenith::water::dryDepth ? float(cell.h + cell.bed) : 0;
        const float motion = std::abs(surface - h[k]) * scale;
        foam[k] = std::max(0.f, std::max(foam[k] * .975f - .0001f, motion * 1.8f - .009f));
        h[k] = surface;
        bed[k] = float(cell.h);
        u[k] = float(cell.hu);
        v[k] = float(cell.hv);
        wet += cell.h > zenith::water::dryDepth;
    }
    return wet;
}

static bool compare(const std::vector<Cell> &cells, const Buffers &input, int count, int fixture)
{
    Buffers expected(input), actual(input);
    constexpr float scale = .05f / (1.f / 120.f);
    const unsigned a = reference(cells, expected, count, scale);
    const unsigned b = project::apply(cells.data(), {actual[0].data(), actual[1].data(),
                                      actual[2].data(), actual[3].data(), actual[4].data()}, count, scale);
    if (a == b && expected.size() == actual.size())
    {
        for (unsigned f = 0; f < actual.size(); ++f)
        {
            if (std::memcmp(expected[f].data(), actual[f].data(), sizeof(float) * actual[f].size()))
            {
                std::fprintf(stderr, "different field=%u fixture=%d count=%d mode=%d\n",
                             f, fixture, count, std::fegetround());
                return false;
            }
        }
        return true;
    }
    std::fprintf(stderr, "wet mismatch fixture=%d count=%d %u/%u\n", fixture, count, a, b);
    return false;
}

static void setHistory(Buffers &previous, unsigned i, int fixture, double random)
{
    const auto quiet = zenith::bits::copy<float>(UINT32_C(0x7fc12345));
    previous[0][i] = fixture == 2 && i % 5 == 0 ? quiet : float(.27 - random);
    previous[4][i] = float(.03 * random);
    if (fixture == 2 && i % 3 == 0)
    {
        previous[4][i] = quiet;
    }
    if (fixture == 1 && i % 2 != 0)
    {
        previous[4][i] = -0.f;
    }
    if (fixture == 5)
    {
        previous[4][i] = i % 7 ? std::numeric_limits<float>::denorm_min() : -0.f;
    }
    if (fixture == 6)
    {
        previous[0][i] = i % 3 ? -0.f : 0.f;
    }
}

static void setup(std::vector<Cell> &cells, Buffers &previous, int fixture, std::mt19937_64 &generator)
{
    constexpr double dry = zenith::water::dryDepth;
    const double thresholds[] = {0., -0., std::nextafter(dry, 0.), dry, std::nextafter(dry, 1.),
                                 .19, .07, .96, 1.e6};
    for (unsigned i = 0; i < cells.size(); ++i)
    {
        const double random = double(generator() >> 11) * 0x1.0p-53;
        cells[i] = {thresholds[i % 9], (i % 13) * .027 + random, -double(i % 19) * .07 - random,
                    i % 21 * .071 - .5};
        if (fixture == 0)
        {
            cells[i].h = .25 + random;
        }
        if (fixture == 3)
        {
            cells[i].hu = i % 2 ? -0. : 0.;
            cells[i].hv = i % 2 ? 0. : -0.;
        }
        if (fixture >= 4)
        {
            cells[i].h = i % 3 ? .17 : 0.;
            cells[i].bed = i % 3 ? -.17 : .55;
        }
        setHistory(previous, i, fixture, random);
    }
}

static bool runSizes(std::vector<Cell> &cells, Buffers &previous, int fixture, unsigned &pairs)
{
    const auto before = cells;
    for (int count : {0, 1, 7, 8, 9, 15, 255, 256, 257, 65536})
    {
        if (!compare(cells, previous, count, fixture))
        {
            return false;
        }
        ++pairs;
    }
    return std::memcmp(before.data(), cells.data(), cells.size() * sizeof(Cell)) == 0;
}

int main()
{
#ifdef ZENITH_WATER_X86
    std::printf("dense_lanes=%u popcnt=%d\n", zenith::water::denseLanes(), !!__builtin_cpu_supports("popcnt"));
#else
    std::puts("compiled scalar only");
#endif
    std::vector<Cell> cells(65536);
    Buffers previous;
    for (unsigned j = 0; j < previous.size(); ++j)
    {
        previous[j].resize(cells.size() + 9, 173.25f + 3.125f * j);
    }
    std::mt19937_64 generator(6326);
    unsigned pairs = 0;
    for (int mode : {FE_TONEAREST, FE_UPWARD, FE_DOWNWARD, FE_TOWARDZERO})
    {
        if (std::fesetround(mode))
        {
            return 2;
        }
        for (int fixture = 0; fixture < 7; ++fixture)
        {
            setup(cells, previous, fixture, generator);
            if (!runSizes(cells, previous, fixture, pairs))
            {
                return 3;
            }
        }
    }
    if (std::fesetround(FE_TONEAREST) || pairs != 280)
    {
        return 4;
    }
    std::printf("exact_compare_pairs=%u canary=pass\n", pairs);
}
