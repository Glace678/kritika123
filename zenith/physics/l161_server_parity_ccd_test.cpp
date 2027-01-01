// 【模块职责】验证 l161_server_parity_ccd 的服务端等价性、45° 二面角、初始重叠、贴墙滑行与异常输入守卫。
// 【上游入口与下游输出】独立编译运行并支持导出 600 组高速突进轨迹供 Java 服务端 SweptColliderCCD 逐项对账。
// 【线程模型与不变量】确定性 PRNG 生成固定 600 组高速用例，零穿墙、零角落卡死、全量偏差 <= 1e-5 m。
// 【安全修改指南（供人类与轻量 AI 阅读）】扩展用例须保留既有断言，并同步复跑 Java 规范模型交叉验证。
#include "l161_server_parity_ccd.hpp"

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <limits>
#include <string>
#include <vector>

namespace
{
using namespace zenith::physics;
using namespace zenith::physics::l161;

struct SplitMix64
{
    uint64_t state;
    explicit SplitMix64(uint64_t seed) : state(seed) {}

    uint64_t nextU64()
    {
        uint64_t z = (state += 0x9e3779b97f4a7c15ULL);
        z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
        z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
        return z ^ (z >> 31);
    }

    double uniform(double lo, double hi)
    {
        const double u = static_cast<double>(nextU64() >> 11) * (1.0 / 9007199254740992.0);
        return lo + (hi - lo) * u;
    }
};

void require(bool condition, const char *message)
{
    if (!condition)
    {
        std::fprintf(stderr, "FAIL: %s\n", message);
        std::exit(1);
    }
}

bool nearEq(double a, double b, double eps = 1.0e-12)
{
    return std::abs(a - b) <= eps;
}

bool vecNear(Vector a, Vector b, double eps = 1.0e-12)
{
    return nearEq(a.x, b.x, eps) && nearEq(a.y, b.y, eps) && nearEq(a.z, b.z, eps);
}

bool isPenetratingAny(Vector pos, Vector half, std::span<const AabbObstacle> boxes)
{
    return detail::isStrictlyOverlappingAny(pos, half, boxes);
}

void testDihedralAxisPriority()
{
    const AabbObstacle cube{7, {10.0, 10.0, 10.0}, {12.0, 12.0, 12.0}};
    const std::array<AabbObstacle, 1> single{cube};
    const Vector half{0.2, 0.2, 0.2};
    const Vector origin{0.0, 0.0, 0.0};

    // 45-degree X==Y==Z corner hit: X > Y > Z axis priority must select (-1, 0, 0).
    const SweepResult xyz = sweepDelta(origin, {20.0, 20.0, 20.0}, half, single);
    require(xyz.status == QueryStatus::Ok && xyz.hit, "45deg XYZ should hit");
    require(vecNear(xyz.normal, {-1.0, 0.0, 0.0}, 0.0), "XYZ tie must pick X normal");

    // 45-degree Y==Z corner hit (X already inside): Y > Z must select (0, -1, 0).
    const SweepResult yz = sweepDelta({10.5, 0.0, 0.0}, {0.0, 20.0, 20.0}, half, single);
    require(yz.status == QueryStatus::Ok && yz.hit, "45deg YZ should hit");
    require(vecNear(yz.normal, {0.0, -1.0, 0.0}, 0.0), "YZ tie must pick Y normal");

    // Two distinct walls hit at identical t: smaller obstacle ID wins.
    const std::array<AabbObstacle, 2> walls{
        AabbObstacle{12, {10.0, -5.0, -5.0}, {12.0, 5.0, 12.0}},
        AabbObstacle{3, {-5.0, -5.0, 10.0}, {12.0, 5.0, 12.0}},
    };
    const SweepResult tie = sweepDelta({0.0, 0.0, 0.0}, {20.0, 0.0, 20.0}, half, walls);
    require(tie.hit && tie.hitId == 3, "Equal-t tie must pick smaller box id");
    require(vecNear(tie.normal, {0.0, 0.0, -1.0}, 0.0), "Smaller id Z wall normal");
}

void testInitialOverlapAndTouching()
{
    const std::array<AabbObstacle, 1> wall{
        AabbObstacle{1, {10.0, -5.0, -5.0}, {12.0, 5.0, 5.0}},
    };
    const Vector half = kServerActorHull;
    // 1e-12 m initial overlap inside Minkowski expanded box (face at x = 9.8).
    const Vector overlapped{9.8 + 1.0e-12, 0.0, 0.0};

    const SweepResult parityOut = sweepDelta(overlapped, {-10.0, 0.0, 5.0}, half, wall,
                                             SweepPolicy::ServerParityStop);
    require(parityOut.hit && parityOut.initialOverlap, "Parity must flag 1e-12 overlap");
    require(parityOut.fraction == 0.0, "Parity overlap fraction must be 0");
    require(vecNear(parityOut.normal, {-1.0, 0.0, 0.0}, 0.0), "Parity overlap mtvNormal (-1,0,0)");
    require(vecNear(parityOut.position, overlapped, 0.0), "Parity overlap must lock origin");

    const SweepResult paritySlideOut = sweepDelta(overlapped, {-10.0, 0.0, 5.0}, half, wall,
                                                  SweepPolicy::ServerParitySlide);
    require(paritySlideOut.hit && paritySlideOut.initialOverlap, "ParitySlide flags overlap");
    require(vecNear(paritySlideOut.normal, {-1.0, 0.0, 0.0}, 0.0), "ParitySlide overlap mtvNormal");
    require(vecNear(paritySlideOut.position, overlapped, 0.0), "ParitySlide overlap locks origin");

    const SweepResult slideOut = sweepDelta(overlapped, {-10.0, 0.0, 5.0}, half, wall,
                                            SweepPolicy::SlideProjected);
    require(slideOut.hit && slideOut.initialOverlap, "Slide must lock 1e-12 overlap");
    require(vecNear(slideOut.position, overlapped, 0.0), "Slide overlap must not escape");

    // Touching outer face (x = 9.8) moving strictly away must exit cleanly (exit == 0).
    const Vector touching{9.8, 0.0, 0.0};
    const SweepResult exitClean = sweepDelta(touching, {-5.0, 0.0, 0.0}, half, wall);
    require(exitClean.status == QueryStatus::Ok && !exitClean.hit, "Exit from face must pass");
    require(vecNear(exitClean.position, {4.8, 0.0, 0.0}), "Exit position exact");
}

void testGrazingParallelAndMtvNormal()
{
    // PR #875 grazing parallel slide: x = 1.2 touches max X face (1.0 + 0.2), delta = (0, 2, 0).
    const std::array<AabbObstacle, 1> pillar{
        AabbObstacle{5, {0.0, 0.0, 0.0}, {1.0, 5.0, 1.0}},
    };
    const HitResult grazeMax = firstHit({1.2, 0.0, 0.5}, {0.0, 2.0, 0.0}, kServerActorHull, pillar);
    require(grazeMax.status == QueryStatus::Ok && !grazeMax.hit, "Max-face grazing must not hit");
    const SweepResult grazeSweep = sweepDelta({1.2, 0.0, 0.5}, {0.0, 2.0, 0.0}, kServerActorHull,
                                              pillar, SweepPolicy::ServerParitySlide);
    require(!grazeSweep.hit && vecNear(grazeSweep.position, {1.2, 2.0, 0.5}), "Graze moves freely");
    const HitResult grazeMin = firstHit({-0.2, 0.0, 0.5}, {0.0, 2.0, 0.0}, kServerActorHull, pillar);
    require(grazeMin.status == QueryStatus::Ok && !grazeMin.hit, "Min-face grazing must not hit");

    // PR #875 mtvNormal: zero displacement inside box and axis/sign tie-breaking (X > Y > Z, -1).
    const std::array<AabbObstacle, 1> cube{
        AabbObstacle{6, {0.0, 0.0, 0.0}, {2.0, 2.0, 2.0}},
    };
    const Vector unitHalf{0.5, 0.5, 0.5};
    const HitResult centerTie = firstHit({1.0, 1.0, 1.0}, {0.0, 0.0, 0.0}, unitHalf, cube);
    require(centerTie.hit && centerTie.fraction == 0.0, "Zero-delta center overlap hits at t=0");
    require(vecNear(centerTie.normal, {-1.0, 0.0, 0.0}, 0.0), "Center tie picks -X");

    const HitResult nearPosZ = firstHit({1.0, 1.0, 2.4}, {0.0, 0.0, 0.0}, unitHalf, cube);
    require(nearPosZ.hit && vecNear(nearPosZ.normal, {0.0, 0.0, 1.0}, 0.0), "Near +Z picks +Z");

    const HitResult nearNegY = firstHit({1.0, -0.4, 1.0}, {1.0, 0.0, 0.0}, unitHalf, cube);
    require(nearNegY.hit && vecNear(nearNegY.normal, {0.0, -1.0, 0.0}, 0.0), "Near -Y picks -Y");

    // Large-coordinate 0.25 scaling prevents overflow in mtvNormal.
    const std::array<AabbObstacle, 1> huge{
        AabbObstacle{8, {-1.0e308, -1.0e308, -1.0e308}, {1.0e308, 1.0e308, 1.0e308}},
    };
    const HitResult hugeHit = firstHit({0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}, unitHalf, huge);
    require(hugeHit.hit && vecNear(hugeHit.normal, {-1.0, 0.0, 0.0}, 0.0), "Huge mtvNormal valid");
}

void testSlideProjectionAndCornerStability()
{
    const std::array<AabbObstacle, 1> singleWall{
        AabbObstacle{1, {10.0, -5.0, -60.0}, {12.0, 5.0, 60.0}},
    };
    const Vector half = kServerActorHull;
    const SweepResult slide = sweepDelta({0.0, 0.0, 0.0}, {20.0, 0.0, 30.0}, half, singleWall,
                                         SweepPolicy::SlideProjected);
    require(slide.status == QueryStatus::Ok && slide.hit, "Oblique wall dash should hit");
    require(vecNear(slide.normal, {-1.0, 0.0, 0.0}, 0.0), "Slide first normal matches server");
    require(!isPenetratingAny(slide.position, half, singleWall), "Slide must not penetrate");
    require(slide.position.x < 9.8 && slide.position.x > 9.799, "Slide keeps wall backoff");
    require(nearEq(slide.position.z, 30.0, 1.0e-4), "Slide preserves full tangential travel");
    require(slide.iterations <= kDefaultMaxSlideIterations, "Slide iterations bounded");

    // 90-degree dihedral corner: must stop cleanly with 0 penetration and 0 oscillation.
    const std::array<AabbObstacle, 2> corner{
        AabbObstacle{1, {10.0, -5.0, -5.0}, {12.0, 5.0, 12.0}},
        AabbObstacle{2, {-5.0, -5.0, 10.0}, {12.0, 5.0, 12.0}},
    };
    const SweepResult cornerRes = sweepDelta({0.0, 0.0, 0.0}, {25.0, 0.0, 25.0}, half, corner,
                                             SweepPolicy::SlideProjected);
    require(cornerRes.status == QueryStatus::Ok && cornerRes.hit, "Corner dash should hit");
    require(!isPenetratingAny(cornerRes.position, half, corner), "Corner must not penetrate");
    require(cornerRes.position.x < 9.8 && cornerRes.position.z < 9.8, "Corner stays outside");
    require(cornerRes.iterations <= 3, "Corner converges without oscillation");

    // PR #887 ServerParitySlide: oblique wall, 90-degree corner, and 3-wall tight pocket.
    const SweepResult pSlide = sweepDelta({0.0, 0.0, 0.0}, {20.0, 0.0, 30.0}, half, singleWall,
                                          SweepPolicy::ServerParitySlide);
    require(pSlide.hit && vecNear(pSlide.normal, {-1.0, 0.0, 0.0}, 0.0), "ServerSlide hits wall");
    require(!isPenetratingAny(pSlide.position, half, singleWall), "ServerSlide zero penetration");
    require(pSlide.position.x < 9.8 && pSlide.position.x > 9.799, "ServerSlide SKIN_EPS backoff");
    require(nearEq(pSlide.position.z, 30.0, 1.0e-4), "ServerSlide preserves tangential travel");
    require(pSlide.iterations <= kServerMaxSlideIterations, "ServerSlide <= 4 iters");

    const SweepResult pCorner = sweepDelta({0.0, 0.0, 0.0}, {25.0, 0.0, 25.0}, half, corner,
                                           SweepPolicy::ServerParitySlide);
    require(pCorner.hit && !isPenetratingAny(pCorner.position, half, corner), "ServerCorner safe");
    require(pCorner.position.x < 9.8 && pCorner.position.z < 9.8, "ServerCorner outside both");
    require(pCorner.iterations <= kServerMaxSlideIterations, "ServerCorner <= 4 iters");

    const std::array<AabbObstacle, 3> pocket{
        AabbObstacle{1, {10.0, -5.0, -5.0}, {12.0, 5.0, 12.0}},
        AabbObstacle{2, {-5.0, -5.0, 10.0}, {12.0, 5.0, 12.0}},
        AabbObstacle{3, {-5.0, 4.0, -5.0}, {12.0, 6.0, 12.0}},
    };
    const SweepResult pPocket = sweepDelta({0.0, 0.0, 0.0}, {20.0, 10.0, 20.0}, half, pocket,
                                           SweepPolicy::ServerParitySlide);
    require(pPocket.hit && !isPenetratingAny(pPocket.position, half, pocket), "3-wall pocket safe");
    require(pPocket.iterations <= kServerMaxSlideIterations, "3-wall pocket <= 4 iters");
}

void testInvalidInputGuards()
{
    const double qnan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();
    const std::array<AabbObstacle, 1> okWall{
        AabbObstacle{1, {5.0, -5.0, -5.0}, {6.0, 5.0, 5.0}},
    };
    const std::array<AabbObstacle, 1> badWall{
        AabbObstacle{2, {6.0, -5.0, -5.0}, {5.0, 5.0, 5.0}},
    };

    require(sweepDelta({qnan, 0.0, 0.0}, {1.0, 0.0, 0.0}, kServerActorHull, okWall).status
                == QueryStatus::InvalidInput,
            "NaN origin rejected");
    require(sweepDelta({0.0, 0.0, 0.0}, {inf, 0.0, 0.0}, kServerActorHull, okWall).status
                == QueryStatus::InvalidInput,
            "Inf delta rejected");
    require(sweepDelta({0.0, 0.0, 0.0}, {1.0, 0.0, 0.0}, {-0.1, 0.2, 0.2}, okWall).status
                == QueryStatus::InvalidInput,
            "Negative half extent rejected");
    require(sweepDelta({0.0, 0.0, 0.0}, {1.0, 0.0, 0.0}, kServerActorHull, badWall).status
                == QueryStatus::InvalidInput,
            "Inverted obstacle bounds rejected");
    require(firstHit({0.0, 0.0, 0.0}, {1.0, 0.0, 0.0}, {0.2, qnan, 0.2}, okWall).status
                == QueryStatus::InvalidInput,
            "firstHit NaN half rejected");
}

struct BenchmarkCase
{
    Vector origin;
    Vector target;
    Vector half;
    std::vector<AabbObstacle> boxes;
};

std::vector<BenchmarkCase> generate600HighSpeedCases()
{
    SplitMix64 rng(0x4C313631ULL);
    std::vector<BenchmarkCase> cases;
    cases.reserve(600);
    for (int idx = 0; idx < 600; ++idx)
    {
        const double dist = 5.0 + 120.0 * (static_cast<double>(idx) / 599.0);
        const double yaw = rng.uniform(-3.141592653589793, 3.141592653589793);
        const double pitch = rng.uniform(-0.35, 0.35);
        const Vector dir{std::cos(pitch) * std::cos(yaw), std::sin(pitch),
                         std::cos(pitch) * std::sin(yaw)};
        const Vector origin{rng.uniform(-4.0, 4.0), rng.uniform(0.0, 2.0), rng.uniform(-4.0, 4.0)};
        const Vector target = origin + dir * dist;
        std::vector<AabbObstacle> boxes;
        const int count = 3 + (idx % 4);
        for (int b = 0; b < count; ++b)
        {
            const double along = rng.uniform(0.15, 0.85) * dist;
            const Vector center = origin + dir * along
                                  + Vector{rng.uniform(-1.2, 1.2), rng.uniform(-0.6, 0.6),
                                           rng.uniform(-1.2, 1.2)};
            const Vector ext{rng.uniform(0.4, 2.5), rng.uniform(0.8, 3.0), rng.uniform(0.4, 2.5)};
            boxes.push_back({b + 1, center - ext, center + ext});
        }
        cases.push_back({origin, target, kServerActorHull, std::move(boxes)});
    }
    return cases;
}

void run600SelfConsistencyCheck(bool emitTsv)
{
    const auto cases = generate600HighSpeedCases();
    unsigned hits = 0;
    unsigned tunnels = 0;
    if (emitTsv)
    {
        std::cout << std::setprecision(17);
    }
    for (size_t i = 0; i < cases.size(); ++i)
    {
        const auto &c = cases[i];
        const SweepResult stopRes = sweepToTarget(c.origin, c.target, c.half, c.boxes,
                                                  SweepPolicy::ServerParityStop);
        const SweepResult parityRes = sweepToTarget(c.origin, c.target, c.half, c.boxes,
                                                    SweepPolicy::ServerParitySlide);
        const SweepResult slideRes = sweepToTarget(c.origin, c.target, c.half, c.boxes,
                                                   SweepPolicy::SlideProjected);
        require(stopRes.status == QueryStatus::Ok, "600-case stop ok");
        require(parityRes.status == QueryStatus::Ok, "600-case parity slide ok");
        require(slideRes.status == QueryStatus::Ok, "600-case slide ok");
        if (parityRes.hit) { ++hits; }
        if (!stopRes.initialOverlap && isPenetratingAny(stopRes.position, c.half, c.boxes)) { ++tunnels; }
        if (!parityRes.initialOverlap && isPenetratingAny(parityRes.position, c.half, c.boxes)) { ++tunnels; }
        if (!slideRes.initialOverlap && isPenetratingAny(slideRes.position, c.half, c.boxes)) { ++tunnels; }
        if (emitTsv)
        {
            std::cout << "CASE\t" << i << "\t" << c.origin.x << "\t" << c.origin.y << "\t"
                      << c.origin.z << "\t" << c.target.x << "\t" << c.target.y << "\t"
                      << c.target.z << "\t" << c.half.x << "\t" << c.half.y << "\t" << c.half.z
                      << "\t" << c.boxes.size() << "\t" << (parityRes.hit ? 1 : 0) << "\t"
                      << parityRes.hitId << "\t" << parityRes.fraction << "\t"
                      << parityRes.normal.x << "\t" << parityRes.normal.y << "\t"
                      << parityRes.normal.z << "\t" << parityRes.position.x << "\t"
                      << parityRes.position.y << "\t" << parityRes.position.z;
            for (const auto &b : c.boxes)
            {
                std::cout << "\t" << b.id << "\t" << b.min.x << "\t" << b.min.y << "\t" << b.min.z
                          << "\t" << b.max.x << "\t" << b.max.y << "\t" << b.max.z;
            }
            std::cout << "\n";
        }
    }
    require(tunnels == 0, "Zero tunneling events across all 600 cases");
    require(hits > 300, "600-case suite should exercise substantial collision traffic");
}
void testDegeneratePlaneAndExtremeSplit()
{
    // Degenerate zero-thickness slab with half=0 starting right on plane (enter==0, exit==0).
    const std::array<AabbObstacle, 1> plane{
        AabbObstacle{9, {5.0, -2.0, -2.0}, {5.0, 2.0, 2.0}},
    };
    const SweepResult deg = sweepDelta({5.0, 0.0, 0.0}, {10.0, 0.0, 0.0}, {0.0, 0.0, 0.0}, plane);
    require(deg.status == QueryStatus::Ok && deg.hit && deg.fraction == 0.0,
            "Degenerate plane at t=0 must hit");

    // 50m high-speed dash exact PR #887 world-space SKIN_EPS backoff verification.
    const std::array<AabbObstacle, 1> wall{
        AabbObstacle{4, {25.0, -5.0, -5.0}, {26.0, 5.0, 5.0}},
    };
    const SweepResult dash50 = sweepDelta({0.0, 0.0, 0.0}, {50.0, 0.0, 0.0}, kServerActorHull,
                                          wall, SweepPolicy::ServerParityStop);
    const double expectedT = (25.0 - kServerActorHull.x) / 50.0;
    const double expectedSafeT = detail::safeAdvanceFraction(expectedT, 50.0);
    const double expectedX = 50.0 * expectedSafeT;
    require(dash50.hit && nearEq(dash50.fraction, expectedT, 0.0), "50m dash exact fraction");
    require(nearEq(dash50.position.x, expectedX, 0.0), "50m dash exact SKIN_EPS backoff position");
    require(detail::safeAdvanceFraction(1.0e-12, 1.0e100) < 1.0e-12, "nextafter strict backoff");

    // Extreme coordinate midpoint split without delta overflow.
    const SweepResult extreme = sweepToTarget({-1.0e308, 0.0, 0.0}, {1.0e308, 0.0, 0.0},
                                              kServerActorHull, wall);
    require(extreme.status == QueryStatus::Ok && extreme.hit && extreme.hitId == 4,
            "Extreme midpoint split should hit obstacle cleanly");
}
} // namespace

int main(int argc, char **argv)
{
    const bool emitTsv = argc > 1 && std::string(argv[1]) == "--emit-oracle";
    testDihedralAxisPriority();
    testInitialOverlapAndTouching();
    testGrazingParallelAndMtvNormal();
    testSlideProjectionAndCornerStability();
    testInvalidInputGuards();
    testDegeneratePlaneAndExtremeSplit();
    run600SelfConsistencyCheck(emitTsv);
    if (!emitTsv)
    {
        std::printf("l161_server_parity_ccd_test: ALL PASSED (600/600 high-speed cases, 0 tunnels)\n");
    }
    return 0;
}
