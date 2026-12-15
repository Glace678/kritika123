// 【模块职责】用静湖、激波前的解析简单波、随机干湿地形和错误河床负对照验证浅水桥。
// 【上游入口与下游输出】verify.py 经 v1 函数表调用真实求解器，输出步进误差与水量守恒 JSON。
// 【线程模型与不变量】单线程；禁止将低于零的结果截断后再统计，非法输入不改变持有者状态。
// 【安全修改指南（供人类与轻量 AI 阅读）】更改网格或步长后复核简单波的无交叉时间和墙面反射范围。
#include "zenith_bridge.h"
#include "../zenith/physics/shallow_water.hpp"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <numbers>
#include <random>
#include <stdexcept>
#include <vector>

namespace
{
using Grid = std::vector<KpuWaterCell>;
constexpr double gravity = 9.81;

void require(bool valid, const char *reason)
{
    if (!valid)
    {
        throw std::runtime_error(reason);
    }
}

long double water(const Grid &cells)
{
    long double total = 0;
    for (const auto &cell : cells)
    {
        total += cell.h;
    }
    return total;
}

double velocity(const Grid &cells)
{
    double peak = 0;
    for (const auto &cell : cells)
    {
        require(cell.h >= 0 && std::isfinite(cell.h + cell.hu + cell.hv), "non-physical state");
        if (cell.h == 0)
        {
            require(cell.hu == 0 && cell.hv == 0, "dry momentum");
        }
        else
        {
            peak = std::max(peak, std::hypot(cell.hu, cell.hv) / cell.h);
        }
    }
    return peak;
}

void move(const KpuPhysicsV1 &api, Grid &cells, Grid &scratch, int width, double dx, double seconds)
{
    const int height = int(cells.size()) / width;
    require(api.water(cells.data(), width, height, dx, seconds, scratch.data(), scratch.size()), "SWE failed");
}

Grid terrain(double surface)
{
    Grid cells(64 * 64);
    for (int row = 0; row < 64; ++row)
    {
        for (int column = 0; column < 64; ++column)
        {
            const double x = (column - 30.) / 32;
            const double z = (row - 31.) / 32;
            const double ridge = .16 * std::sin(6 * x) * std::cos(8 * z);
            const double island = .3 * std::exp(-40 * ((x - .15) * (x - .15) + z * z));
            const double bottom = surface - .27 + .31 * (x * x + z * z) + ridge + island;
            cells[row * 64 + column] = {std::max(0., surface - bottom), 0, 0, bottom};
        }
    }
    return cells;
}

void lake(const KpuPhysicsV1 &api, double surface, int steps, const char *name)
{
    auto cells = terrain(surface);
    Grid scratch(cells.size());
    const auto volume = water(cells);
    auto wrong = cells;
    int dry = 0;
    for (auto &cell : wrong)
    {
        dry += cell.h == 0;
        cell.bed = 0;
    }
    move(api, wrong, scratch, 64, .05, 1. / 120);
    const double wrongFlow = velocity(wrong);
    require(wrongFlow > .001 && dry > 0 && dry < 4096, "invalid lake control");
    double peak = 0;
    double lowest = 1.e9;
    std::cout << '"' << name << "\":{\"peak_each_100_steps\":[";
    for (int tick = 1; tick <= steps; ++tick)
    {
        move(api, cells, scratch, 64, .05, 1. / 120);
        peak = std::max(peak, velocity(cells));
        for (const auto &cell : cells)
        {
            lowest = std::min(lowest, cell.h);
        }
        if (tick % 100 == 0)
        {
            std::cout << (tick == 100 ? "" : ",") << peak;
        }
    }
    const double error = double(std::abs(water(cells) - volume) / volume);
    std::cout << "],\"dry\":" << dry << ",\"steps\":" << steps << ",\"min_h\":" << lowest;
    std::cout << ",\"peak_flow\":" << peak << ",\"wrong_bed_flow\":" << wrongFlow;
    std::cout << ",\"mass_relative_drift\":" << error << "},";
    require(error < 1.e-13 && peak < 1.e-13 && lowest >= 0, "lake imbalance");
}

// Riemann 不变量 u - 2c = -2c0，重力波速 c [m/s]。扰动之外水体静止。
double waveSpeed(double origin)
{
    if (origin < .18 || origin > .52)
    {
        return 1.4;
    }
    const double phase = std::numbers::pi * (origin - .18) / .34;
    return 1.4 + .05 * std::pow(std::sin(phase), 4);
}

// 独立特征线解 x = ξ + (3c(ξ) - 2c0)t。在测试终点前映射单调且波前未触边。
KpuWaterCell wave(double position, double elapsed)
{
    double low = position - .25;
    double high = position;
    for (int pass = 0; pass < 56; ++pass)
    {
        const double mid = .5 * (low + high);
        const double sample = mid + (3 * waveSpeed(mid) - 2.8) * elapsed;
        if (sample < position)
        {
            low = mid;
        }
        else
        {
            high = mid;
        }
    }
    const double speed = waveSpeed(.5 * (low + high));
    const double depth = speed * speed / gravity;
    return {depth, 2 * (speed - 1.4) * depth, 0, 0};
}

KpuWaterCell average(int cell, int count, double elapsed)
{
    constexpr double abscissa[]{-.8611363115940526, -.3399810435848563, .3399810435848563, .8611363115940526};
    constexpr double weight[]{.3478548451374539, .6521451548625461, .6521451548625461, .3478548451374539};
    KpuWaterCell result{};
    for (int point = 0; point < 4; ++point)
    {
        const double sample = (cell + .5 + .5 * abscissa[point]) / count;
        const auto exact = wave(sample, elapsed);
        result.h += .5 * weight[point] * exact.h;
        result.hu += .5 * weight[point] * exact.hu;
    }
    return result;
}

double waveError(const KpuPhysicsV1 &api, int count)
{
    Grid cells(2 * count);
    Grid scratch(cells.size());
    for (int index = 0; index < count; ++index)
    {
        cells[index] = average(index, count, 0);
        cells[index + count] = cells[index];
    }
    constexpr double duration = .075;
    const int steps = count / 2;
    for (int tick = 0; tick < steps; ++tick)
    {
        move(api, cells, scratch, count, 1. / count, duration / steps);
    }
    double error = 0;
    for (int index = 0; index < count; ++index)
    {
        const auto exact = average(index, count, duration);
        error += std::abs(cells[index].h - exact.h);
    }
    return error / count;
}

void randomFloods(const KpuPhysicsV1 &api)
{
    double peakFlow = 0;
    double peakDrift = 0;
    int advanced = 0;
    for (unsigned int seed = 1; seed <= 10000; ++seed)
    {
        std::mt19937_64 random(seed);
        std::uniform_real_distribution<double> draw(-1, 1);
        const unsigned width = 5 + seed % 4;
        Grid cells(width * 5);
        Grid scratch(cells.size());
        for (auto &cell : cells)
        {
            const double bottom = draw(random) * .6;
            const double depth = std::max(0., .2 - bottom + .15 * draw(random));
            cell = {depth, depth * draw(random), depth * draw(random), bottom};
        }
        const auto initial = water(cells);
        for (int pass = 0; pass < 4; ++pass)
        {
            move(api, cells, scratch, width, .1, .0125);
            peakFlow = std::max(peakFlow, velocity(cells));
        }
        const double drift = double(std::abs(initial - water(cells)) / initial);
        require(std::isfinite(drift), "invalid mass");
        peakDrift = std::max(peakDrift, drift);
        ++advanced;
    }
    std::cout << "\"seeds\":" << advanced << ",\"moving_peak_flow\":" << peakFlow;
    std::cout << ",\"moving_mass_drift\":" << peakDrift << ",";
    require(peakDrift < 1.e-13 && peakFlow > .1, "flood failure");
}

void manualStrips(Grid &cells)
{
    // 不经运行时分派。此组深度不超过 1，两个方向初速绝对值不超过 1，
    // 故 .01*(1+sqrt(9.81)) < .65*.08，一个 CFL 步足够。
    zenith::water::Row row;
    for (int stage = 0; stage < 3; ++stage)
    {
        const int stride = stage == 1 ? 8 : 1;
        const double lambda = stage == 1 ? .125 : .0625;
        for (int i = 0; i < 8; ++i)
        {
            KpuWaterCell *first = cells.data() + (stage == 1 ? i : i * 8);
            require(row.advance(first, 8, stride, lambda), "explicit reference failed");
        }
    }
}

void checkStrips(const KpuPhysicsV1 &api)
{
    std::array<uint8_t, 64> mask{};
    mask.fill(1);
    Grid dense(64), scratch(64);
    int matches = 0;
    for (unsigned int seed = 1; seed <= 10000; ++seed)
    {
        std::mt19937_64 random(seed);
        std::uniform_real_distribution<double> draw(-1, 1);
        for (auto &cell : dense)
        {
            const double bottom = draw(random) * .5;
            const double depth = std::max(0., .27 - bottom + .23 * draw(random));
            cell = {depth, depth * draw(random), depth * draw(random), bottom};
        }
        auto scalar = dense;
        auto segmented = dense;
        move(api, dense, scratch, 8, .08, .01);
        manualStrips(scalar);
        const int ok = kpu_water_region(segmented.data(), 8, 8, .08, .01, scratch.data(), 64, mask.data());
        require(ok, "masked split failed");
        const auto bytes = 64 * sizeof(KpuWaterCell);
        if (std::memcmp(dense.data(), scalar.data(), bytes)
            || std::memcmp(segmented.data(), scalar.data(), bytes))
        {
            std::cerr << "dense/segmented mismatch: " << seed << "\n";
            throw std::runtime_error("water strip mismatch");
        }
        ++matches;
    }
    std::cout << "\"dense_masked_matches\":" << matches << ",";
}

void invalid(const KpuPhysicsV1 &api)
{
    auto cells = terrain(.5);
    auto scratch = cells;
    const auto original = cells;
    auto *grid = cells.data();
    require(!api.water(grid, 64, 64, .05, .01, grid, 4096), "overlap");
    require(!api.water(grid, 64, 64, .05, .01, grid + 1, 4096), "partial overlap");
    require(!api.water(grid, 64, 64, .05, .01, scratch.data(), 4095), "short workspace");
    require(!api.water(grid, 64, 64, 0, .01, scratch.data(), 4096), "zero grid interval");
    require(!api.water(grid, 64, 64, .05, -1, scratch.data(), 4096), "negative time");
    require(!api.water(grid, 257, 64, .05, .01, scratch.data(), 4096), "bad dimensions");
    require(!api.water(nullptr, 64, 64, .05, .01, scratch.data(), 4096), "missing grid");
    require(std::memcmp(grid, original.data(), 4096 * sizeof(KpuWaterCell)) == 0, "partial write");
    grid[42].h = -1;
    require(!api.water(grid, 64, 64, .05, .01, scratch.data(), 4096), "negative depth");
    grid[42].h = std::numeric_limits<double>::quiet_NaN();
    require(!api.water(grid, 64, 64, .05, .01, scratch.data(), 4096), "nonfinite depth");
}
} // namespace

int main()
{
    const auto *api = kpu_register_v1(1, sizeof(KpuPhysicsV1));
    require(api && api->water && api->contact && api->rotate, "registration failure");
    require(!kpu_register_v1(2, sizeof(KpuPhysicsV1)), "wrong version accepted");
    require(!kpu_register_v1(1, sizeof(KpuPhysicsV1) - 1), "wrong table length accepted");
    std::cout << std::setprecision(17) << "{";
    for (unsigned mask = 0; mask < 16; ++mask)
    {
        const unsigned width = zenith::water::lanesFor(mask & 1, mask & 2, mask & 4, mask & 8);
        require(width == (mask == 15 ? 8 : 1), "incomplete CPU feature set selected wide kernel");
    }
    invalid(*api);
    checkStrips(*api);
    randomFloods(*api);
    lake(*api, .5, 10000, "lake");
    lake(*api, .137, 10000, "nonbinary");
    const double low = waveError(*api, 64);
    const double medium = waveError(*api, 128);
    const double high = waveError(*api, 256);
    std::cout << "\"wave_l1\":[" << low << "," << medium << "," << high << "],";
    std::cout << "\"wave_orders\":[" << std::log2(low / medium) << "," << std::log2(medium / high) << "]}\n";
    require(std::min(low / medium, medium / high) > 3.2, "failed smooth-wave refinement");
}
