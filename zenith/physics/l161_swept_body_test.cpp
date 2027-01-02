// 【模块职责】验证 Sweep::project() 在胶囊中心线、端点、零速度及退化球体上的除零守卫与有限性不变量。
// 【上游入口与下游输出】直接构造 Sweep 与 Relative 夹具，校验输出位置与速度均有限且位于胶囊外表面。
// 【线程模型与不变量】单线程确定性断言；非退化路径保持原语义，退化路径不产生 NaN/Inf 或反向穿透。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更 fallbackNormal 或 project 后须复跑本测试与 fabric_support_check。
#include "swept_body.hpp"
#include <cmath>
#include <cstdio>
#include <cstdlib>

namespace
{
using namespace zenith::fabric;

void require(bool condition, const char *label)
{
    if (!condition)
    {
        std::fprintf(stderr, "FAIL: %s\n", label);
        std::exit(1);
    }
}

bool finiteVec(Vector v)
{
    return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z);
}

Sweep makeCapsule(Vector startA, Vector startB, Vector finishA, Vector finishB, Vector radius)
{
    Sweep s{};
    s.start = {startA, startB};
    s.finish = {finishA, finishB};
    s.inverse = {1. / radius.x, 1. / radius.y, 1. / radius.z};
    const auto extra = radius * clearance;
    s.low = {
        std::min({startA.x, startB.x, finishA.x, finishB.x}) - extra.x,
        std::min({startA.y, startB.y, finishA.y, finishB.y}) - extra.y,
        std::min({startA.z, startB.z, finishA.z, finishB.z}) - extra.z,
    };
    s.high = {
        std::max({startA.x, startB.x, finishA.x, finishB.x}) + extra.x,
        std::max({startA.y, startB.y, finishA.y, finishB.y}) + extra.y,
        std::max({startA.z, startB.z, finishA.z, finishB.z}) + extra.z,
    };
    return s;
}

void verifyProjectedSurface(const Sweep &sweep, Vector to, Vector velocity, const char *label)
{
    require(finiteVec(to), label);
    require(finiteVec(velocity), label);
    const auto after = Relative::stretch(sweep.finish, to, sweep.inverse);
    const double dist = after.centerDelta().norm();
    require(std::isfinite(dist) && dist >= 1.0 && dist <= clearance + 1.e-6, label);
}

void testMidpointZeroVelocity()
{
    const auto sweep = makeCapsule({0., 0., 0.}, {0., 1., 0.}, {0., 0., 0.}, {0., 1., 0.}, {.2, .25, .3});
    const Vector from{0., .5, 0.};
    Vector to = from;
    Vector velocity{0., 0., 0.};
    require(sweep.project(from, to, velocity), "midpoint zero velocity should project");
    verifyProjectedSurface(sweep, to, velocity, "midpoint zero velocity surface");
}

void testMidpointOffAxisStepAndVelocity()
{
    const auto sweep = makeCapsule({0., 0., 0.}, {0., 1., 0.}, {0., 0., 0.}, {0., 1., 0.}, {.2, .2, .2});
    const Vector from{0., .5, 0.};
    Vector to{0., .5, .05};
    Vector velocity{0., .1, .05};
    require(sweep.project(from, to, velocity), "midpoint off-axis step should project");
    verifyProjectedSurface(sweep, to, velocity, "midpoint off-axis step surface");
    require(to.z > 0. && std::abs(to.x) < 1.e-12, "midpoint off-axis step should follow +z");

    Vector toSame = from;
    Vector velOffAxis{.08, .2, 0.};
    require(sweep.project(from, toSame, velOffAxis), "midpoint off-axis velocity should project");
    verifyProjectedSurface(sweep, toSame, velOffAxis, "midpoint off-axis velocity surface");
    require(toSame.x > 0. && std::abs(toSame.z) < 1.e-12, "midpoint off-axis velocity should follow +x");
}

void testEndpointsOnCenterline()
{
    const auto sweep = makeCapsule({0., 0., 0.}, {0., 1., 0.}, {0., 0., 0.}, {0., 1., 0.}, {.15, .2, .18});
    for (const Vector endpoint : {Vector{0., 0., 0.}, Vector{0., 1., 0.}})
    {
        Vector to = endpoint;
        Vector velocity{0., 0., 0.};
        require(sweep.project(endpoint, to, velocity), "endpoint zero velocity should project");
        verifyProjectedSurface(sweep, to, velocity, "endpoint zero velocity surface");
    }
}

void testDegenerateSphereCenter()
{
    const Vector center{.3, .4, -.2};
    const Vector radius{.21, .27, .23};
    const auto sweep = makeCapsule(center, center, center, center, radius);
    Vector to = center;
    Vector velocity{0., 0., 0.};
    require(sweep.project(center, to, velocity), "degenerate sphere center should project");
    verifyProjectedSurface(sweep, to, velocity, "degenerate sphere center surface");
    const double expectedX = center.x + radius.x * clearance;
    require(std::abs(to.x - expectedX) < 1.e-12, "degenerate sphere fallback normal should be +x");
    require(std::abs(to.y - center.y) < 1.e-12 && std::abs(to.z - center.z) < 1.e-12,
            "degenerate sphere fallback normal should have zero y/z");
}

void testInwardVelocityNoReversePenetration()
{
    const auto sweep = makeCapsule({0., 0., 0.}, {0., 1., 0.}, {0., 0., 0.}, {0., 1., 0.}, {.2, .2, .2});
    const Vector from{0., .5, 0.};
    Vector to{.05, .5, 0.};
    Vector velocity{-.5, .2, .1};
    require(sweep.project(from, to, velocity), "inward velocity should project");
    verifyProjectedSurface(sweep, to, velocity, "inward velocity surface");
    require(velocity.x >= 0., "inward normal velocity must be clamped to >= 0");
}

void testNonDegenerateBaseline()
{
    const auto sweep = makeCapsule({0., 0., 0.}, {0., 1., 0.}, {0., 0., 0.}, {0., 1., 0.}, {.2, .2, .2});
    const Vector from{.25, .5, 0.};
    Vector to{.1, .5, 0.};
    Vector velocity{-.2, .1, 0.};
    require(sweep.project(from, to, velocity), "non-degenerate penetration should project");
    verifyProjectedSurface(sweep, to, velocity, "non-degenerate surface");
    require(std::abs(to.x - .2 * clearance) < 1.e-12 && velocity.x >= 0., "non-degenerate normal & velocity");
}

KpuFabricPose makeScaledPose(double height)
{
    KpuFabricPose pose{};
    const double span = std::max(.04, height * .3);
    auto set = [&](int i, double x, double y, double z)
    {
        pose.landmarks[i][0] = x;
        pose.landmarks[i][1] = y;
        pose.landmarks[i][2] = z;
    };
    set(0, 0., 0., 0.);
    set(1, 0., height * .18, 0.);
    set(2, 0., height * .35, 0.);
    set(3, 0., height * .68, 0.);
    set(4, 0., height, 0.);
    set(5, 0., height * 1.2, 0.);
    set(6, -span * .5, height * .8, 0.);
    set(7, -span, height * .8, 0.);
    set(8, -span - .02, height * .8, 0.);
    set(9, -span - .22, height * .8, 0.);
    set(10, span * .5, height * .8, 0.);
    set(11, span, height * .8, 0.);
    set(12, span + .2, height * .8, 0.);
    set(13, span + .4, height * .8, 0.);
    set(14, -span * .6, 0., 0.);
    set(15, -span * .6, -2., 0.);
    set(16, -span * .6, -2.2, 0.);
    set(17, span * .6, 0., 0.);
    set(18, span * .6, -.2, 0.);
    set(19, span * .6, -.4, 0.);
    return pose;
}

void testSmallHeightShapeMeasureClampBounds()
{
    for (const double height : {.051, .0535, .0536, 1.0})
    {
        const KpuFabricPose pose = makeScaledPose(height);
        Body body{};
        require(body.fit(pose), "scaled pose Body::fit should succeed");
        const double hi = height * .28;
        const double lo = std::min(.015, hi);
        for (int i = 0; i < tubes; ++i)
        {
            Shape shape{};
            require(shape.measure(body, i), "Shape::measure should succeed for all tubes");
            require(finiteVec(shape.radius) && shape.radius.x > 0. && shape.radius.y > 0. && shape.radius.z > 0.,
                    "Shape::measure radius must be finite and positive");
            require(finiteVec(shape.inverse) && shape.inverse.x > 0. && shape.inverse.y > 0. && shape.inverse.z > 0.,
                    "Shape::measure inverse must be finite and positive");
            if (i < 6)
            {
                continue;
            }
            require(shape.radius.x >= lo - 1.e-12 && shape.radius.x <= hi + 1.e-12,
                    "limb radius.x must stay within ordered clamp bounds");
            if (height < .0535714)
            {
                require(std::abs(shape.radius.x - hi) < 1.e-12,
                        "small-height limb radius.x must equal height * 0.28");
            }
        }
        if (height == 1.0)
        {
            Shape shortArm{};
            Shape longLeg{};
            require(shortArm.measure(body, 6) && std::abs(shortArm.radius.x - .015) < 1.e-12,
                    "normal-height short limb must hit 0.015 lower clamp bound");
            require(longLeg.measure(body, 10) && std::abs(longLeg.radius.x - .28) < 1.e-12,
                    "normal-height long limb must hit 0.28 upper clamp bound");
        }
    }
}
} // namespace

int main()
{
    testMidpointZeroVelocity();
    testMidpointOffAxisStepAndVelocity();
    testEndpointsOnCenterline();
    testDegenerateSphereCenter();
    testInwardVelocityNoReversePenetration();
    testNonDegenerateBaseline();
    testSmallHeightShapeMeasureClampBounds();
    std::printf("l161_swept_body_test: ALL 7 SUITES PASSED\n");
    return 0;
}
