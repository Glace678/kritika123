// 【模块职责】验证 Contact::radial() 在深浅交界薄水膜、全薄膜与反向高速流下的流速上限与不变量。
// 【上游入口与下游输出】直接调用 wading::drive 与 Contact::radial，独立编译运行并输出断言结果。
// 【线程模型与不变量】纯栈上单线程测试，核对波速上限、能量预算、非负阻力损耗及正常水深不变性。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更 radial 限幅阈值后须复跑本测试与 wading_oracle。
#include "wading_force.hpp"
#include <array>
#include <cmath>
#include <cstdio>
#include <cstdlib>

namespace
{
using namespace zenith::water;
using namespace zenith::water::wading;

void require(bool condition, const char *label)
{
    if (!condition)
    {
        std::fprintf(stderr, "FAIL: %s\n", label);
        std::exit(1);
    }
}

void checkReceiptInvariants(const KpuFootExchange &receipt, const char *label)
{
    require(std::isfinite(receipt.drag_loss) && receipt.drag_loss >= 0., label);
    require(std::isfinite(receipt.vertical_budget) && receipt.vertical_budget >= 0., label);
    require(std::isfinite(receipt.radial_work), label);
    require(receipt.radial_work <= receipt.vertical_budget + 1.e-12, label);
    require(std::isfinite(receipt.weber) && receipt.weber >= 0., label);
    require(std::isfinite(receipt.froude) && receipt.froude >= 0., label);
    require(std::isfinite(receipt.water_impulse[0]) && std::isfinite(receipt.water_impulse[1]), label);
    require(std::isfinite(receipt.body_impulse[0]) && std::isfinite(receipt.body_impulse[1]), label);
}

void checkGridWave(const KpuWaterCell *grid, int count, double maxAllowedWave, const char *label)
{
    const double peak = maxWave(grid, count);
    require(std::isfinite(peak) && peak >= 0. && peak <= maxAllowedWave, label);
    require(peak < 1.e5, label);
    for (int i = 0; i < count; ++i)
    {
        require(std::isfinite(grid[i].h) && grid[i].h >= 0., label);
        require(std::isfinite(grid[i].hu) && std::isfinite(grid[i].hv), label);
    }
}

// 1. 复现 probe_part_c.log Test D1：3x3 深水中心 + 极薄湿润邻格 (h = 2e-10 m, spacing = 0.01 m)
void testD1DeepThinFilmBoundary()
{
    std::array<KpuWaterCell, 9> grid{};
    std::array<uint8_t, 9> mask{1, 1, 1, 1, 1, 1, 1, 1, 1};
    for (auto &cell : grid)
    {
        cell = {0.2, 0., 0., -0.2};
    }
    grid[3] = {2.e-10, 0., 0., -2.e-10};

    const double spacing = 0.01;
    const double dt = 1. / 60.;
    const KpuFootPath path{{0.015, -0.02, 0.015}, {0.015, -0.18, 0.015}, 0.08, 4.0};
    KpuFootExchange receipt{};
    Layer lake{grid.data(), mask.data(), 3, 3, spacing, dt};

    require(drive(lake, &path, 1, &receipt), "testD1: drive() failed on deep/thin-film boundary");
    require(receipt.contacts > 0, "testD1: expected wet contact");
    checkReceiptInvariants(receipt, "testD1: receipt invariants");
    checkGridWave(grid.data(), 9, 1000., "testD1: grid wave exceeded safe bound");
}

// 2. 多组岸线梯度场景（含极端合法涉水参数：downward=100 m/s, radius=0.5 m, spacing=0.01 m, dt=1/15 s）
void testShorelineGradients()
{
    const double thinDepths[] = {1.01e-10, 2.e-10, 1.e-9, 1.e-7, 1.e-5, 5.e-4};
    const double spacings[] = {0.01, 0.05, 0.25};
    const double dts[] = {1. / 120., 1. / 60., 1. / 15.};

    for (double thin : thinDepths)
    {
        for (double spacing : spacings)
        {
            for (double dt : dts)
            {
                std::array<KpuWaterCell, 9> grid{};
                std::array<uint8_t, 9> mask{1, 1, 1, 1, 1, 1, 1, 1, 1};
                for (auto &cell : grid)
                {
                    cell = {0.3, 0., 0., -0.3};
                }
                grid[1] = {thin, 0., 0., -thin};
                grid[3] = {thin, 0., 0., -thin};

                const double center = 1.5 * spacing;
                const double drop = std::min(0.25, 100. * dt);
                const KpuFootPath path{{center, -0.01, center}, {center, -0.01 - drop, center}, 0.5, 10.};
                KpuFootExchange receipt{};
                Layer lake{grid.data(), mask.data(), 3, 3, spacing, dt};

                require(drive(lake, &path, 1, &receipt), "shoreline: drive() failed");
                checkReceiptInvariants(receipt, "shoreline: receipt invariants");
                checkGridWave(grid.data(), 9, 1000., "shoreline: grid wave exceeded safe bound");
            }
        }
    }
}

// 3. 边界情形：全部邻格均为极薄水膜，冲量平滑衰减至接近 0 且无除零/非有限值
void testAllThinFilmNeighbors()
{
    std::array<KpuWaterCell, 9> grid{};
    std::array<uint8_t, 9> mask{1, 1, 1, 1, 1, 1, 1, 1, 1};
    for (auto &cell : grid)
    {
        cell = {1.1e-10, 0., 0., -1.1e-10};
    }
    grid[4] = {0.15, 0., 0., -0.15};

    const double spacing = 0.05;
    const double dt = 1. / 60.;
    const KpuFootPath path{{0.075, -0.02, 0.075}, {0.075, -0.12, 0.075}, 0.08, 4.0};
    KpuFootExchange receipt{};
    Layer lake{grid.data(), mask.data(), 3, 3, spacing, dt};

    require(drive(lake, &path, 1, &receipt), "allThinFilm: drive() failed");
    require(receipt.vertical_budget > 0., "allThinFilm: expected positive vertical budget");
    require(receipt.radial_work >= 0. && receipt.radial_work < 1.e-5 * receipt.vertical_budget,
            "allThinFilm: radial work should decay smoothly near zero");
    checkReceiptInvariants(receipt, "allThinFilm: receipt invariants");
    checkGridWave(grid.data(), 9, 1000., "allThinFilm: grid wave exceeded safe bound");
}

// 4. 边界情形：邻格已有高速水流时按目标合速度限幅，不继续超界加速
void testPreExistingHighSpeedFlow()
{
    std::array<KpuWaterCell, 9> grid{};
    std::array<uint8_t, 9> mask{1, 1, 1, 1, 1, 1, 1, 1, 1};
    for (auto &cell : grid)
    {
        cell = {0.2, 0., 0., -0.2};
    }
    // 左侧薄膜已有 -500 m/s 外向流，右侧薄膜已有 +500 m/s 外向流
    const double thin = 2.e-10;
    grid[3] = {thin, -500. * thin, 0., -thin};
    grid[5] = {thin, 500. * thin, 0., -thin};

    KpuFootExchange receipt{};
    WaveBound bound{500.};
    Layer lake{grid.data(), mask.data(), 3, 3, 0.1, 1. / 60.};
    Contact contact{lake, {}, receipt, bound};
    contact.radial(4, 1, 100., 50., 10.);

    require(grid[3].hu == -500. * thin, "preExisting: left outward flow should not accelerate further");
    require(grid[5].hu == 500. * thin, "preExisting: right outward flow should not accelerate further");
    require(receipt.radial_work == 0., "preExisting: clamped radial work should be zero");

    // 邻格已有接近上限的 -75 m/s 外向流（downward=10 -> maxSpeed=80），合速度应被钳制在 -80 m/s
    grid[3] = {thin, -75. * thin, 0., -thin};
    grid[5] = {0.2, 0., 0., -0.2};
    contact.radial(4, 1, 100., 50., 10.);
    const double leftSpeedAfter = grid[3].hu / grid[3].h;
    require(leftSpeedAfter >= -80. - 1.e-9 && leftSpeedAfter < -75., "preExisting: combined velocity cap violated");
}

// 5. 正常水深（h >= 1e-3 m）行为完全不变：与无速度限幅解析解一致
void testNormalDepthUnchanged()
{
    const double depths[] = {1.e-3, 0.05, 0.2};
    for (double depth : depths)
    {
        std::array<KpuWaterCell, 9> grid{};
        std::array<uint8_t, 9> mask{1, 1, 1, 1, 1, 1, 1, 1, 1};
        for (auto &cell : grid)
        {
            cell = {depth, 0., 0., -depth};
        }

        const double spacing = 0.25;
        const double dt = 1. / 120.;
        const double downward = 3.0;
        const double scale = density * spacing * spacing;
        const double area = std::numbers::pi * 0.08 * 0.08;
        const double factor = 0.5 * density * area * dt;
        const double desired = 0.5 * factor * downward * downward;
        const double budget = desired * downward;
        const double inverse = (2. / depth) / scale;
        const double expectedCap = std::sqrt(2. * inverse * budget) / inverse;
        const double expectedForce = std::min(desired, expectedCap);

        KpuFootExchange receipt{};
        WaveBound bound{0.};
        Layer lake{grid.data(), mask.data(), 3, 3, spacing, dt};
        Contact contact{lake, {}, receipt, bound};
        contact.radial(4, 1, budget, desired, downward);

        const double actualForce = grid[5].hu * scale;
        require(std::abs(actualForce - expectedForce) <= 1.e-12 * std::max(1., expectedForce),
                "normalDepth: radial impulse changed at normal depth");
        require(std::abs(grid[3].hu + grid[5].hu) <= 1.e-15, "normalDepth: radial momentum not balanced");
    }
}
} // namespace

int main()
{
    testD1DeepThinFilmBoundary();
    testShorelineGradients();
    testAllThinFilmNeighbors();
    testPreExistingHighSpeedFlow();
    testNormalDepthUnchanged();
    std::printf("l161_wading_thinfilm_test: ALL PASSED\n");
    return 0;
}
