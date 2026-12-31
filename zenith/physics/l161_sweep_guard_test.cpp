// 【模块职责】验证 convex_distance.hpp 与 sweep.hpp 的有限性守卫及大坐标平方上溢保护。
// 【上游入口与下游输出】独立 C++20 回归入口，直接调用 geometry::distance 与 geometry::sweep 并返回进程码。
// 【线程模型与不变量】纯内存只读几何用例，无全局状态；任何非有限输入或平方上溢禁止误判为 t=0 命中。
// 【安全修改指南（供人类与轻量 AI 阅读）】新增守卫后保持 1e160 远离、NaN/Inf、真实重合与 1e8 合法坐标四类用例全部通过。
#include "sweep.hpp"
#include <cmath>
#include <cstdio>
#include <limits>

namespace
{
using zenith::geometry::Convex;
using zenith::geometry::Distance;
using zenith::geometry::Pair;
using zenith::geometry::Simplex;
using zenith::geometry::Sweep;
using zenith::geometry::Travel;
using zenith::geometry::boxVertices;
using zenith::geometry::distance;
using zenith::geometry::isValidDistance;
using zenith::geometry::sweep;
using zenith::physics::Rotation;
using zenith::physics::Vector;

int failures = 0;

void expect(bool condition, const char *label)
{
    if (!condition)
    {
        std::fprintf(stderr, "FAIL: %s\n", label);
        ++failures;
    }
}

Travel makeBoxTravel(std::span<const Vector> verts, Vector center, Vector delta,
                     Rotation start = {}, Vector turn = {})
{
    return {verts, center, delta, start, turn, verts.front().norm()};
}

void testFarApartOverflowInv01()
{
    const auto verts = boxVertices({0.5, 0.5, 0.5});
    const Convex a{verts, {0.0, 0.0, 0.0}, {}};
    const Convex b{verts, {1.e160, 0.0, 0.0}, {}};
    const Distance d = distance(a, b, 1.e-12);
    expect(!d.valid, "INV-01 distance 1e160 valid==false");
    expect(!isValidDistance(d), "INV-01 distance 1e160 isValidDistance==false");
    expect(!std::isfinite(d.upper), "INV-01 distance 1e160 upper non-finite");
    expect(!std::isfinite(d.lower), "INV-01 distance 1e160 lower non-finite");

    const Travel ta = makeBoxTravel(verts, {0.0, 0.0, 0.0}, {0.0, 0.0, 0.0});
    const Travel tb = makeBoxTravel(verts, {1.e160, 0.0, 0.0}, {0.0, 0.0, 0.0});
    const Sweep s = sweep(ta, tb, 0.0);
    expect(s.status == -1, "INV-01 sweep 1e160 status==-1");

    const Travel tc = makeBoxTravel(verts, {-1.e160, 0.0, 0.0}, {1.e160, 0.0, 0.0});
    const Sweep s2 = sweep(tc, tb, 0.0);
    expect(s2.status == -1, "INV-01 sweep 1e160 moving status==-1");
}

void testSimplexReduceOverflowAndNan()
{
    Simplex overflowSimplex;
    overflowSimplex.points[0] = {{0.0, 0.0, 0.0}, {1.e160, 0.0, 0.0}, {-1.e160, 0.0, 0.0}};
    overflowSimplex.count = 1;
    const Pair reduced = overflowSimplex.reduce();
    expect(overflowSimplex.count == 1, "reduce 1e160 keeps simplex vertex");
    expect(reduced.delta.x == -1.e160, "reduce 1e160 does not zero delta");

    Simplex nanSimplex;
    const double qnan = std::numeric_limits<double>::quiet_NaN();
    nanSimplex.points[0] = {{0.0, 0.0, 0.0}, {qnan, 0.0, 0.0}, {qnan, 0.0, 0.0}};
    nanSimplex.count = 1;
    (void)nanSimplex.reduce();
    expect(nanSimplex.count == 0, "reduce NaN clears simplex count");
}

void testNonFiniteInputs()
{
    const auto verts = boxVertices({0.5, 0.5, 0.5});
    const double qnan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();
    const Travel base = makeBoxTravel(verts, {0.0, 0.0, 0.0}, {0.0, 0.0, 0.0});
    const Travel other = makeBoxTravel(verts, {5.0, 0.0, 0.0}, {0.0, 0.0, 0.0});

    const Travel badCenterNan = makeBoxTravel(verts, {qnan, 0.0, 0.0}, {0.0, 0.0, 0.0});
    const Travel badCenterInf = makeBoxTravel(verts, {inf, 0.0, 0.0}, {0.0, 0.0, 0.0});
    const Travel badDeltaNan = makeBoxTravel(verts, {0.0, 0.0, 0.0}, {0.0, qnan, 0.0});
    const Travel badDeltaInf = makeBoxTravel(verts, {0.0, 0.0, 0.0}, {0.0, -inf, 0.0});
    const Travel badTurnInf = makeBoxTravel(verts, {0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}, {}, {inf, 0.0, 0.0});
    const Travel badQuatNan = makeBoxTravel(verts, {0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}, {qnan, {0, 0, 0}});
    const Travel zeroQuat = makeBoxTravel(verts, {0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}, {0.0, {0, 0, 0}});
    Travel badRadius = base;
    badRadius.radius = qnan;

    expect(sweep(badCenterNan, other, 0.0).status == -1, "sweep NaN center");
    expect(sweep(badCenterInf, other, 0.0).status == -1, "sweep Inf center");
    expect(sweep(badDeltaNan, other, 0.0).status == -1, "sweep NaN delta");
    expect(sweep(badDeltaInf, other, 0.0).status == -1, "sweep -Inf delta");
    expect(sweep(badTurnInf, other, 0.0).status == -1, "sweep Inf turn");
    expect(sweep(badQuatNan, other, 0.0).status == -1, "sweep NaN quaternion");
    expect(sweep(zeroQuat, other, 0.0).status == -1, "sweep zero quaternion");
    expect(sweep(badRadius, other, 0.0).status == -1, "sweep NaN radius");
    expect(sweep(base, other, qnan).status == -1, "sweep NaN skin");
    expect(sweep(base, other, inf).status == -1, "sweep Inf skin");
    expect(sweep(base, other, -0.01).status == -1, "sweep negative skin");

    auto nanVerts = verts;
    nanVerts[3].y = qnan;
    const Travel badVert = makeBoxTravel(nanVerts, {0.0, 0.0, 0.0}, {0.0, 0.0, 0.0});
    expect(sweep(badVert, other, 0.0).status == -1, "sweep NaN vertex");
    expect(!distance(Convex{nanVerts, {0, 0, 0}, {}}, Convex{verts, {5, 0, 0}, {}}, 1.e-12).valid,
           "distance NaN vertex");
}

void testExactOverlapControl()
{
    const auto verts = boxVertices({0.5, 0.5, 0.5});
    const Convex a{verts, {1.25, -2.5, 0.75}, {}};
    const Distance d = distance(a, a, 1.e-12);
    expect(isValidDistance(d), "exact overlap distance valid");
    expect(d.upper == 0.0 && d.lower == 0.0, "exact overlap distance == 0");

    const Travel ta = makeBoxTravel(verts, {1.25, -2.5, 0.75}, {0.0, 0.0, 0.0});
    const Sweep s = sweep(ta, ta, 0.0);
    expect(s.status == 1 && s.fraction == 0.0, "exact overlap sweep status==1 fraction==0");
}

void testLargeValidCoordinatesControl()
{
    const auto verts = boxVertices({0.5, 0.5, 0.5});
    const Convex a{verts, {1.e8, 0.0, 0.0}, {}};
    const Convex b{verts, {1.e8 + 5.0, 0.0, 0.0}, {}};
    const Distance d = distance(a, b, 1.e-6);
    expect(isValidDistance(d), "1e8 distance valid");
    expect(std::abs(d.upper - 4.0) < 1.e-5 && std::abs(d.lower - 4.0) < 1.e-5,
           "1e8 distance accurate");

    const Travel taSep = makeBoxTravel(verts, {1.e8, 0.0, 0.0}, {0.0, 0.0, 0.0});
    const Travel tbSep = makeBoxTravel(verts, {1.e8 + 5.0, 0.0, 0.0}, {0.0, 0.0, 0.0});
    const Sweep sSep = sweep(taSep, tbSep, 0.0);
    expect(sSep.status == 0 && sSep.fraction == 1.0, "1e8 separated sweep status==0");

    const Travel taHit = makeBoxTravel(verts, {1.e8, 0.0, 0.0}, {8.0, 0.0, 0.0});
    const Sweep sHit = sweep(taHit, tbSep, 0.0);
    expect(sHit.status == 1 && std::abs(sHit.fraction - 0.5) < 1.e-5,
           "1e8 colliding sweep status==1 fraction~=0.5");
}

void testStandardCollisionControls()
{
    const auto verts = boxVertices({0.5, 0.5, 0.5});
    const Travel aHit = makeBoxTravel(verts, {0.0, 0.0, 0.0}, {4.0, 0.0, 0.0});
    const Travel bFixed = makeBoxTravel(verts, {3.0, 0.0, 0.0}, {0.0, 0.0, 0.0});
    const Sweep hit = sweep(aHit, bFixed, 0.0);
    expect(hit.status == 1 && std::abs(hit.fraction - 0.5) < 1.e-9,
           "standard collision status==1 fraction==0.5");

    const Travel aMiss = makeBoxTravel(verts, {0.0, 0.0, 0.0}, {-2.0, 0.0, 0.0});
    const Sweep miss = sweep(aMiss, bFixed, 0.0);
    expect(miss.status == 0 && miss.fraction == 1.0, "standard separation status==0");
}
} // namespace

int main()
{
    testFarApartOverflowInv01();
    testSimplexReduceOverflowAndNan();
    testNonFiniteInputs();
    testExactOverlapControl();
    testLargeValidCoordinatesControl();
    testStandardCollisionControls();
    if (failures != 0)
    {
        std::fprintf(stderr, "l161_sweep_guard_test: %d failure(s)\n", failures);
        return 1;
    }
    std::printf("l161_sweep_guard_test: ALL PASS\n");
    return 0;
}
