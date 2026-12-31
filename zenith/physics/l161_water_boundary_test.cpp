// 【模块职责】验证浅水求解器的亚干动量拦截（INV-09）、mask==0 空洞隔离与 DBL_MAX 有限性一致性。
// 【上游入口与下游输出】直接调用 zenith/physics/shallow_water.hpp 与 water_wide.hpp，输出断言结果并返回退出码。
// 【线程模型与不变量】单线程独立回归；不依赖外部文件，非法输入必须被拒绝且空洞内容不可污染有效流场。
// 【安全修改指南（供人类与轻量 AI 阅读）】用 g++ -std=c++20 -O3 -Wall -Wextra -Werror 分别编默认与 ZENITH_FORCE_SCALAR 运行。
#include "shallow_water.hpp"
#include "wading_force.hpp"
#include <array>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <vector>

namespace
{
using zenith::water::advance;
using zenith::water::dryDepth;
using zenith::water::gravity;
using zenith::water::maxWave;
using zenith::water::Row;

void require(bool condition, const char *message)
{
    if (!condition)
    {
        throw std::runtime_error(message);
    }
}

void testSubDryGhostMomentum()
{
    std::array<KpuWaterCell, 16> grid{};
    for (auto &cell : grid)
    {
        cell = {0.5, 0.0, 0.0, 0.0};
    }

    // INV-09: 0 < h <= dryDepth 携带非零动量必须被 maxWave 与 advance 直接拒绝。
    auto ghost = grid;
    ghost[5] = {0.5 * dryDepth, 1.0, 0.0, 0.0};
    require(maxWave(ghost.data(), int(ghost.size())) < 0.0, "INV-09: sub-dry hu must be rejected by maxWave");
    require(!advance(ghost.data(), 4, 4, 0.1, 0.01), "INV-09: sub-dry hu must be rejected by advance");

    auto ghostAtBoundary = grid;
    ghostAtBoundary[9] = {dryDepth, 0.0, -1.e-15, 0.0};
    require(maxWave(ghostAtBoundary.data(), int(ghostAtBoundary.size())) < 0.0,
            "INV-09: h == dryDepth with non-zero hv must be rejected");
    require(!advance(ghostAtBoundary.data(), 4, 4, 0.1, 0.01),
            "INV-09: h == dryDepth with non-zero hv must fail advance");

    // 合法亚干单元（前一步已清零动量）与刚超过 dryDepth 的湿单元必须被接受。
    auto cleanSubDry = grid;
    cleanSubDry[5] = {0.5 * dryDepth, 0.0, 0.0, 0.0};
    cleanSubDry[9] = {dryDepth, 0.0, 0.0, 0.0};
    require(maxWave(cleanSubDry.data(), int(cleanSubDry.size())) >= 0.0,
            "clean sub-dry cells with zero momentum must be accepted");
    require(advance(cleanSubDry.data(), 4, 4, 0.1, 0.01), "clean sub-dry grid must advance");

    const double justWet = std::nextafter(dryDepth, 1.0);
    KpuWaterCell wetCell{justWet, 0.5 * justWet, 0.0, 0.0};
    const double expected = 0.5 + std::sqrt(gravity * justWet);
    const double actual = maxWave(&wetCell, 1);
    require(actual >= 0.0 && std::abs(actual - expected) <= 1.e-12, "just-wet cell wave speed mismatch");
}

void testMaskHoleIsolation()
{
    constexpr int width = 5;
    constexpr int height = 5;
    constexpr int count = width * height;
    const double nanValue = std::numeric_limits<double>::quiet_NaN();
    const double infValue = std::numeric_limits<double>::infinity();

    std::vector<KpuWaterCell> grid(count, {0.4, 0.0, 0.0, 0.1});
    std::vector<uint8_t> mask(count, 1);

    // 在不同位置放入 mask==0 空洞（覆盖 8 路向量块与标量尾部），注入 NaN/Inf/负深/亚干鬼魅动量。
    const int holes[] = {0, 6, 12, 24};
    for (int index : holes)
    {
        mask[index] = 0;
    }
    grid[0] = {nanValue, nanValue, nanValue, nanValue};
    grid[6] = {infValue, -infValue, 0.0, 1.e9};
    grid[12] = {-1.0, 0.0, 0.0, 0.0};
    grid[24] = {0.5 * dryDepth, 1.e6, -1.e6, 0.0};

    require(maxWave(grid.data(), count) < 0.0, "unmasked maxWave must still reject holes with NaN");
    const double expectedWave = std::sqrt(gravity * 0.4);
    const double maskedWave = maxWave(grid.data(), count, mask.data());
    require(std::abs(maskedWave - expectedWave) <= 1.e-12, "masked maxWave must ignore mask==0 holes");

    require(advance(grid.data(), width, height, 0.1, 0.01, mask.data()),
            "masked advance must succeed despite NaN/invalid values in mask==0 holes");
    require(std::isnan(grid[0].h) && std::isinf(grid[6].h) && grid[12].h == -1.0,
            "mask==0 hole cells must remain untouched");

    // 有效区（mask==1）出现 NaN 或亚干动量时，仍必须被拒绝。
    auto brokenActive = grid;
    brokenActive[7].h = nanValue;
    require(maxWave(brokenActive.data(), count, mask.data()) < 0.0,
            "masked maxWave must reject NaN inside active mask==1 cell");
    require(!advance(brokenActive.data(), width, height, 0.1, 0.01, mask.data()),
            "masked advance must reject NaN inside active mask==1 cell");

    // 涉水 WaveBound::pick 回退路径也必须遵循 mask。
    zenith::water::wading::Layer lake{grid.data(), mask.data(), width, height, 0.1, 0.01};
    zenith::water::wading::WaveBound bound{std::numeric_limits<double>::infinity()};
    const double picked = bound.pick(lake);
    require(std::abs(picked - expectedWave) <= 1.e-12, "wading WaveBound::pick must honor lake.mask");
}

void testDblMaxFinitenessConsistency()
{
    constexpr double dblMax = std::numeric_limits<double>::max();
    constexpr double infValue = std::numeric_limits<double>::infinity();
    const double nanValue = std::numeric_limits<double>::quiet_NaN();

    // 标量 Row::advance 在 h=0, hu=±DBL_MAX 时 combined==±DBL_MAX 应判定为有限并成功清零干区动量。
    Row row;
    KpuWaterCell posMax{0.0, dblMax, 0.0, 0.0};
    require(row.advance(&posMax, 1, 1, 0.01), "scalar Row::advance must accept +DBL_MAX as finite");
    require(posMax.hu == 0.0 && posMax.hv == 0.0, "scalar Row::advance must zero dry momentum");

    KpuWaterCell negMax{0.0, -dblMax, 0.0, 0.0};
    require(row.advance(&negMax, 1, 1, 0.01), "scalar Row::advance must accept -DBL_MAX as finite");
    require(negMax.hu == 0.0 && negMax.hv == 0.0, "scalar Row::advance must zero dry momentum");

    KpuWaterCell infCell{0.0, infValue, 0.0, 0.0};
    require(!row.advance(&infCell, 1, 1, 0.01), "scalar Row::advance must reject +inf");

    KpuWaterCell nanCell{0.0, nanValue, 0.0, 0.0};
    require(!row.advance(&nanCell, 1, 1, 0.01), "scalar Row::advance must reject NaN");

#ifdef ZENITH_WATER_X86
    // 在支持 AVX-512 的主机上直接对账 wide::maxWave 与 wide::sweep(wide::commit) 的等价行为。
    if (zenith::water::denseLanes() == 8)
    {
        std::array<KpuWaterCell, 8> wideMaxCells{};
        for (auto &cell : wideMaxCells)
        {
            cell = {0.0, dblMax, 0.0, 0.0};
        }
        require(zenith::water::wide::sweep(wideMaxCells.data(), 1, 8, 0.01, true),
                "wide::commit must accept +DBL_MAX identically to scalar std::isfinite");

        std::array<KpuWaterCell, 8> wideInfCells{};
        wideInfCells[3] = {0.0, infValue, 0.0, 0.0};
        require(!zenith::water::wide::sweep(wideInfCells.data(), 1, 8, 0.01, true),
                "wide::commit must reject +inf");

        std::array<KpuWaterCell, 8> wideMasked{};
        std::array<uint8_t, 8> wideMask{1, 0, 1, 1, 1, 1, 1, 1};
        for (auto &cell : wideMasked)
        {
            cell = {0.25, 0.0, 0.0, 0.0};
        }
        wideMasked[1] = {nanValue, nanValue, infValue, nanValue};
        const double widePeak = zenith::water::wide::maxWave(wideMasked.data(), 8, wideMask.data());
        require(std::abs(widePeak - std::sqrt(gravity * 0.25)) <= 1.e-12,
                "wide::maxWave must ignore mask==0 NaN lane");

        wideMasked[2] = {0.5 * dryDepth, 1.0, 0.0, 0.0};
        require(zenith::water::wide::maxWave(wideMasked.data(), 8, wideMask.data()) < 0.0,
                "wide::maxWave must reject active sub-dry ghost momentum");
    }
#endif
}
} // namespace

int main()
{
    testSubDryGhostMomentum();
    testMaskHoleIsolation();
    testDblMaxFinitenessConsistency();
    std::cout << "l161_water_boundary_test: PASS (dense_lanes=" << zenith::water::denseLanes() << ")\n";
    return 0;
}
