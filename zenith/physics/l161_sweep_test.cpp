// 【模块职责】验证 sweep() 的 skin>=0 硬守卫、旋转近掠保守角速度界与分离趋势早退，确保零穿墙漏检。
// 【上游入口与下游输出】直接调用 zenith/physics/sweep.hpp，以 10001 点加密采样真值交叉校验 500 组对抗轨迹。
// 【线程模型与不变量】单线程确定性种子执行，不读写仓库内文件，全部断言失败时非零退出。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改 sweep.hpp 后必须保持 500/500 近掠通过、负 skin 拦截与零漏检。
#include "sweep.hpp"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <random>
#include <span>

namespace
{
using namespace zenith::geometry;
using namespace zenith::physics;

constexpr int kDenseSamples = 10000;
constexpr double kDefaultSkin = 1.e-6;

void require(bool condition, const char *message)
{
    if (!condition)
    {
        std::fprintf(stderr, "FAIL: %s\n", message);
        std::exit(1);
    }
}

double minDenseDistance(const Travel &a, const Travel &b, int samples)
{
    double best = std::numeric_limits<double>::infinity();
    for (int i = 0; i <= samples; ++i)
    {
        const double t = static_cast<double>(i) / static_cast<double>(samples);
        const auto d = distance(a.at(t), b.at(t), 1.e-12);
        best = std::min(best, d.upper);
    }
    return best;
}

void checkInvalidSkinGuard()
{
    const auto boxA = boxVertices({0.1, 0.1, 0.1});
    const auto boxB = boxVertices({0.1, 1.0, 1.0});
    const Travel a{boxA, {-1.0, 0., 0.}, {2.0, 0., 0.}, {1., {0., 0., 0.}}, {0., 0., 0.}, 0.17320508};
    const Travel b{boxB, {0., 0., 0.}, {0., 0., 0.}, {1., {0., 0., 0.}}, {0., 0., 0.}, 1.41774469};
    const double badSkins[] = {
        -5.0,
        -1.e-9,
        -std::numeric_limits<double>::min(),
        -std::numeric_limits<double>::infinity(),
        std::numeric_limits<double>::infinity(),
        std::numeric_limits<double>::quiet_NaN(),
    };
    for (double skin : badSkins)
    {
        const auto s = sweep(a, b, skin);
        require(s.status == -1, "invalid or negative skin must return status == -1");
    }
    const auto validHit = sweep(a, b, 0.0);
    require(validHit.status == 1 && validHit.fraction > 0. && validHit.fraction < 1.,
            "valid skin == 0 head-on sweep must detect contact");
    const Travel emptyA{std::span<const Vector>{}, a.center, a.delta, a.start, a.turn, a.radius};
    require(sweep(emptyA, b, 0.0).status == -1, "empty hull must return status == -1");
}

void checkInv02TwoMillimeterFlyby()
{
    const auto rod = boxVertices({0.4, 0.04, 0.04});
    const auto wall = boxVertices({0.05, 2.0, 2.0});
    const double planarRadius = std::hypot(0.4, 0.04);
    const double fullRadius = Vector{0.4, 0.04, 0.04}.norm();
    const double wallRadius = Vector{0.05, 2.0, 2.0}.norm();
    const double clearance = 0.002;
    const Vector turns[3] = {{0., 0., 4.0}, {4.0, 0., 0.}, {2.5, 2.5, 3.0}};
    for (const Vector &turn : turns)
    {
        const double x = 0.05 + fullRadius + clearance;
        const Travel a{rod, {x, -1.0, 0.}, {0., 2.0, 0.}, {1., {0., 0., 0.}}, turn, fullRadius};
        const Travel b{wall, {0., 0., 0.}, {0., 0., 0.}, {1., {0., 0., 0.}}, {0., 0., 0.}, wallRadius};
        const double minDist = minDenseDistance(a, b, kDenseSamples);
        require(minDist >= clearance - 1.e-6, "INV-02 2mm fixture must remain separated");
        const auto s = sweep(a, b, kDefaultSkin);
        require(s.status == 0 && s.fraction == 1.0, "INV-02 2mm rotating flyby must return status == 0");
    }
    // 精确平面外接半径 + 2mm 净空的纯 Z 轴高速旋转近掠
    const Travel tightA{rod, {0.05 + planarRadius + clearance, -1.0, 0.}, {0., 2.0, 0.},
                        {1., {0., 0., 0.}}, {0., 0., 5.0}, fullRadius};
    const Travel wallB{wall, {0., 0., 0.}, {0., 0., 0.}, {1., {0., 0., 0.}}, {0., 0., 0.}, wallRadius};
    require(minDenseDistance(tightA, wallB, kDenseSamples) >= clearance - 1.e-6, "tight 2mm fixture invalid");
    const auto tight = sweep(tightA, wallB, kDefaultSkin);
    require(tight.status == 0 && tight.fraction == 1.0, "tight 2mm rotating flyby must return status == 0");
}

Vector pickTurnAxis(int index, double spin)
{
    switch (index % 5)
    {
    case 0:
        return {0., 0., spin};
    case 1:
        return {spin, 0., 0.};
    case 2:
        return {0.5 * spin, 0.5 * spin, 0.70710678 * spin};
    case 3:
        return {0., spin, 0.};
    default:
        return {0.3 * spin, -0.4 * spin, 0.8660254 * spin};
    }
}

void checkAdversarial500NearMisses()
{
    std::mt19937_64 rng(20260401ULL);
    std::uniform_real_distribution<double> uClear(0.0005, 0.005);
    std::uniform_real_distribution<double> uLen(0.12, 0.55);
    std::uniform_real_distribution<double> uThick(0.01, 0.06);
    std::uniform_real_distribution<double> uSpin(1.0, 8.0);
    std::uniform_real_distribution<double> uVel(0.5, 6.0);
    const auto wall = boxVertices({0.05, 3.0, 3.0});
    const auto pillar = boxVertices({0.2, 0.2, 1.0});
    const double wallRad = Vector{0.05, 3.0, 3.0}.norm();
    const double pillarRad = Vector{0.2, 0.2, 1.0}.norm();
    unsigned maxAdvances = 0;
    unsigned totalAdvances = 0;
    const auto t0 = std::chrono::steady_clock::now();

    for (int i = 0; i < 500; ++i)
    {
        const Vector half{uLen(rng), uThick(rng), uThick(rng)};
        const double clearance = uClear(rng);
        const double spin = uSpin(rng) * ((i % 2 == 0) ? 1.0 : -1.0);
        const double vy = uVel(rng);
        const auto rod = boxVertices(half);
        const double rad = half.norm();
        const bool useWall = (i % 3 == 0);
        const Vector turnB = (i % 7 == 0 && !useWall) ? Vector{0., 0., -0.5 * spin} : Vector{0., 0., 0.};
        const double extraPad = (turnB.norm() > 0.) ? (std::hypot(0.2, 0.2) - 0.2) : 0.;
        const double baseX = (useWall ? 0.05 : 0.2) + extraPad + rad + clearance;
        const Travel a{rod, {baseX, -0.5 * vy, 0.}, {0., vy, 0.}, {1., {0., 0., 0.}},
                       pickTurnAxis(i, spin), rad};
        const Travel b{useWall ? wall : pillar, {0., 0., 0.}, {0., 0., 0.}, {1., {0., 0., 0.}},
                       turnB, useWall ? wallRad : pillarRad};
        require(minDenseDistance(a, b, kDenseSamples) > kDefaultSkin, "near-miss fixture unexpectedly penetrated");
        const auto s = sweep(a, b, kDefaultSkin);
        require(s.status == 0 && s.fraction == 1.0, "adversarial rotating near-miss failed to return status == 0");
        require(s.advances <= 256, "advances exceeded 256 budget");
        maxAdvances = std::max(maxAdvances, s.advances);
        totalAdvances += s.advances;
    }

    const auto elapsedMs = std::chrono::duration<double, std::milli>(
        std::chrono::steady_clock::now() - t0).count();
    std::printf("L161 500 adversarial near-misses PASS: 500/500 status==0, max_advances=%u, avg_advances=%.2f, "
                "total_with_10001_dense_ms=%.1f\n",
                maxAdvances, static_cast<double>(totalAdvances) / 500.0, elapsedMs);
}

void checkTrueContactsNoTunneling()
{
    std::mt19937_64 rng(20260402ULL);
    std::uniform_real_distribution<double> uLen(0.15, 0.45);
    std::uniform_real_distribution<double> uThick(0.02, 0.06);
    std::uniform_real_distribution<double> uSpin(1.5, 6.0);
    std::uniform_real_distribution<double> uDepth(0.002, 0.08);
    const auto wall = boxVertices({0.05, 3.0, 3.0});
    const double wallRadius = Vector{0.05, 3.0, 3.0}.norm();
    int exactHits = 0;

    for (int i = 0; i < 200; ++i)
    {
        const Vector half{uLen(rng), uThick(rng), uThick(rng)};
        const double depth = uDepth(rng);
        const double spin = uSpin(rng) * ((i % 2 == 0) ? 1.0 : -1.0);
        const auto rod = boxVertices(half);
        const double rad = half.norm();
        const Travel a{rod, {0.05 + rad + 0.1, -0.5, 0.}, {-(0.1 + rad + depth), 1.0, 0.},
                       {1., {0., 0., 0.}}, pickTurnAxis(i, spin), rad};
        const Travel b{wall, {0., 0., 0.}, {0., 0., 0.}, {1., {0., 0., 0.}}, {0., 0., 0.}, wallRadius};
        require(minDenseDistance(a, b, kDenseSamples) <= kDefaultSkin, "true-contact fixture must contact");
        const auto s = sweep(a, b, kDefaultSkin);
        require(s.status != 0 && s.fraction > 0. && s.fraction < 1., "true rotating contact must never tunnel");
        const auto atHit = distance(a.at(s.fraction), b.at(s.fraction), 1.e-12);
        const double tol = (s.status == 1) ? 1.e-8 : 1.e-5;
        require(atHit.upper <= kDefaultSkin + tol, "TOI contact upper bound exceeded tolerance");
        if (s.status == 1)
        {
            ++exactHits;
        }
    }
    require(exactHits >= 195, "too many tangential contact stalls");
    std::printf("L161 200 true rotating contacts PASS: 200/200 zero tunneling (exact_hits=%d/200)\n", exactHits);
}

void checkWallSlideAndSeparationEarlyExit()
{
    const auto box = boxVertices({0.1, 0.1, 0.1});
    const auto wall = boxVertices({0.05, 5.0, 5.0});
    const double boxRad = Vector{0.1, 0.1, 0.1}.norm();
    const double wallRad = Vector{0.05, 5.0, 5.0}.norm();
    // 纯平移贴墙滑行（1mm 净空）应一步判分离
    const Travel slide{box, {0.151, -2.0, 0.}, {0., 4.0, 0.}, {1., {0., 0., 0.}}, {0., 0., 0.}, boxRad};
    const Travel wallB{wall, {0., 0., 0.}, {0., 0., 0.}, {1., {0., 0., 0.}}, {0., 0., 0.}, wallRad};
    const auto slideRes = sweep(slide, wallB, kDefaultSkin);
    require(slideRes.status == 0 && slideRes.fraction == 1.0 && slideRes.advances == 1,
            "pure translation wall slide must exit in 1 step");

    // 旋转同时法向加速分离：平动分离速率 > 法向旋转闭合界，应立即早退
    const Travel sep{box, {0.15 + boxRad + 0.001, 0., 0.}, {2.0, 1.0, 0.},
                     {1., {0., 0., 0.}}, {0., 0., 3.0}, boxRad};
    const auto sepRes = sweep(sep, wallB, kDefaultSkin);
    require(sepRes.status == 0 && sepRes.fraction == 1.0 && sepRes.advances == 1,
            "separating rotating body must early-exit in 1 step");
    std::printf("L161 wall slide & separation early-exit PASS\n");
}

double firstDenseContactTime(const Travel &a, const Travel &b, double skin, int samples)
{
    for (int i = 0; i <= samples; ++i)
    {
        const double t = static_cast<double>(i) / static_cast<double>(samples);
        if (distance(a.at(t), b.at(t), 1.e-12).upper <= skin)
        {
            return t;
        }
    }
    return 1.0;
}

void checkSingleStepConservativeToiPrecision()
{
    const auto box = boxVertices({0.1, 0.1, 0.1});
    const auto wall = boxVertices({0.05, 4.0, 4.0});
    const double boxRad = Vector{0.1, 0.1, 0.1}.norm();
    const double wallRad = Vector{0.05, 4.0, 4.0}.norm();
    const Travel wallB{wall, {0., 0., 0.}, {0., 0., 0.}, {1., {0., 0., 0.}}, {0., 0., 0.}, wallRad};

    // 静止物体 speed == 0 无除零且一步判分离
    const Travel still{box, {0.5, 0., 0.}, {0., 0., 0.}, {1., {0., 0., 0.}}, {0., 0., 0.}, boxRad};
    const auto stillRes = sweep(still, wallB, kDefaultSkin);
    require(stillRes.status == 0 && stillRes.fraction == 1.0 && stillRes.advances == 1,
            "static separated bodies must return status==0 without division by zero");

    // 高速直撞薄墙：若存在双重推进会直接跳过首次接触或穿墙，单一保守步进应精确命中小数点后 7 位内
    const Travel fastDash{box, {20.15, 0., 0.}, {-40.0, 0., 0.},
                          {1., {0., 0., 0.}}, {0., 0., 0.}, boxRad};
    const auto fastRes = sweep(fastDash, wallB, kDefaultSkin);
    const double expectedToi = (20.0 - kDefaultSkin) / 40.0;
    require(fastRes.status == 1 && std::abs(fastRes.fraction - expectedToi) < 1.e-7,
            "high-speed head-on dash must match analytical TOI without double-step overshoot");
    const auto atFast = distance(fastDash.at(fastRes.fraction), wallB.at(fastRes.fraction), 1.e-12);
    require(atFast.upper <= kDefaultSkin + 1.e-7 && atFast.lower >= 0.,
            "high-speed head-on contact must not penetrate wall");

    // 大角速度旋转近掠撞击：保守推进绝不晚于高密度采样真值首次接触时间
    const auto rod = boxVertices({0.4, 0.04, 0.04});
    const double rodRad = Vector{0.4, 0.04, 0.04}.norm();
    const Travel spinHit{rod, {0.65, -0.5, 0.}, {-0.35, 1.0, 0.},
                         {1., {0., 0., 0.}}, {0., 0., 10.0}, rodRad};
    const double denseFirst = firstDenseContactTime(spinHit, wallB, kDefaultSkin, 20000);
    require(denseFirst > 0. && denseFirst < 1., "high-spin fixture must hit inside (0, 1)");
    const auto spinRes = sweep(spinHit, wallB, kDefaultSkin);
    require(spinRes.status == 1 && spinRes.fraction <= denseFirst + 1.e-4 &&
            spinRes.fraction >= denseFirst - 2.e-4,
            "high-spin rotating contact must not overshoot first contact TOI");
    std::printf("L161 single-step conservative TOI precision PASS (fast=%.8f, spin=%.6f vs dense=%.6f)\n",
                fastRes.fraction, spinRes.fraction, denseFirst);
}
} // namespace

int main()
{
    checkInvalidSkinGuard();
    checkInv02TwoMillimeterFlyby();
    checkAdversarial500NearMisses();
    checkTrueContactsNoTunneling();
    checkWallSlideAndSeparationEarlyExit();
    checkSingleStepConservativeToiPrecision();
    std::printf("ALL L161 SWEEP TESTS PASSED\n");
    return 0;
}
