// 【模块职责】验证接触坐标系与凸体求交在退化法线、极端尺度和正常滑动下的数值契约。
// 【上游入口与下游输出】与 convex.cpp 一起编译；输出各凸体结果的指纹及接触回归结果。
// 【线程模型与不变量】固定合成几何；失败始终报错，包括定义 NDEBUG 的发布构建。
// 【安全修改指南】保留几何精度、能量与正交断言，在 -O0/-O2/-O3/FMA 下对照结果。
#include "contact_frame.hpp"
#include "kritika_phys_next.h"
#include "l160_fabric_replay.hpp"
#include "l160_numeric_sweep.hpp"
#include <string_view>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <iostream>
#include <limits>
#include <source_location>
#include <stdexcept>
#include <string>
#include <vector>

namespace
{
void require(bool condition, const char *message = "convex geometry",
             std::source_location site = std::source_location::current())
{
    if (!condition)
    {
        throw std::runtime_error(std::string("Physics contract failed: ") + message + " at line " + std::to_string(site.line()));
    }
}

double energy2(V v)
{
    const double x = double(v.x);
    const double y = double(v.y);
    const double z = double(v.z);
    return x * x + y * y + z * z;
}

void verifyOrthonormalBasis(const body::ContactFrame &frame, V expectedNormal, const char *label)
{
    require(finite(frame.across) && finite(frame.alongPlane), label);
    const double lenAcross = std::sqrt(body::dotDouble(frame.across, frame.across));
    const double lenAlong = std::sqrt(body::dotDouble(frame.alongPlane, frame.alongPlane));
    const double ortho = std::abs(body::dotDouble(frame.across, frame.alongPlane));
    const double dotN1 = std::abs(body::dotDouble(expectedNormal, frame.across));
    const double dotN2 = std::abs(body::dotDouble(expectedNormal, frame.alongPlane));
    require(std::abs(lenAcross - 1.0) < 1e-5, label);
    require(std::abs(lenAlong - 1.0) < 1e-5, label);
    require(ortho < 1e-5, label);
    require(dotN1 < 1e-5 && dotN2 < 1e-5, label);
}

void testDegenerateNormals()
{
    const float nanVal = std::numeric_limits<float>::quiet_NaN();
    const float infVal = std::numeric_limits<float>::infinity();
    const V up{0.f, 1.f, 0.f};

    verifyOrthonormalBasis(body::ContactFrame::from({0.f, 0.f, 0.f}), up, "from(0,0,0)");
    verifyOrthonormalBasis(body::ContactFrame::from({0.f, 1e20f, 0.f}), up, "from(0,1e20,0)");
    verifyOrthonormalBasis(body::ContactFrame::from({0.f, 1e-20f, 0.f}), up, "from(0,1e-20,0)");
    verifyOrthonormalBasis(body::ContactFrame::from({nanVal, 0.f, 0.f}), up, "from(NaN,0,0)");
    verifyOrthonormalBasis(body::ContactFrame::from({infVal, -infVal, nanVal}), up, "from(Inf,-Inf,NaN)");

    const V diag = body::safeUnitNormal({3.f, 4.f, 12.f});
    verifyOrthonormalBasis(body::ContactFrame::from({3e20f, 4e20f, 12e20f}), diag, "from(scaled 1e20)");
    verifyOrthonormalBasis(body::ContactFrame::from({3e-20f, 4e-20f, 12e-20f}), diag, "from(scaled 1e-20)");
}

void testNanVelocityAndStateHealing()
{
    const float nanVal = std::numeric_limits<float>::quiet_NaN();
    const float infVal = std::numeric_limits<float>::infinity();
    const V normal{0.f, 1.f, 0.f};
    const auto frame = body::ContactFrame::from(normal);

    float compression = 1.5f;
    V shear{0.25f, 0.f, -0.5f};
    const V delta = frame.update(normal, {nanVal, -1.f, 0.f}, 1.0, compression, shear);
    require(finite(delta) && delta.x == 0.f && delta.y == 0.f && delta.z == 0.f, "NaN velocity zero delta");
    require(compression == 1.5f && shear.x == 0.25f && shear.z == -0.5f, "NaN velocity preserves valid history");

    float badComp = nanVal;
    V badShear{infVal, nanVal, -infVal};
    const V healDelta = frame.update(normal, {nanVal, 0.f, 0.f}, 1.0, badComp, badShear);
    require(finite(healDelta) && healDelta.x == 0.f && healDelta.y == 0.f && healDelta.z == 0.f, "heal delta zero");
    require(badComp == 0.f && badShear.x == 0.f && badShear.y == 0.f && badShear.z == 0.f, "polluted state healed");

    V v{2.f, -1.f, 0.f};
    const double eBefore = energy2(v);
    const V nextDelta = frame.update(normal, v, 1.0, badComp, badShear);
    v += nextDelta;
    require(finite(nextDelta) && finite(v) && std::isfinite(badComp) && finite(badShear), "recovery after healing");
    require(energy2(v) <= eBefore, "recovery must not gain energy");
}

void testTeleportVelocityClamp()
{
    const V normal{0.f, 1.f, 0.f};
    const auto frame = body::ContactFrame::from(normal);

    const V cases[] = {
        {1e38f, -1e38f, 1e38f},
        {0.f, -1e38f, 0.f},
        {3e38f, -3e38f, 0.f},
    };
    const double masses[] = {1.0, 10.0};

    for (V initial : cases)
    {
        for (double mass : masses)
        {
            float compression = 0.f;
            V shear{0.f, 0.f, 0.f};
            const V delta = frame.update(normal, initial, mass, compression, shear);
            require(finite(delta) && std::isfinite(compression) && finite(shear), "1e38f output finite");
            const V nextV = initial + delta;
            require(finite(nextV), "1e38f post-impulse velocity finite");
            require(energy2(nextV) <= energy2(initial), "1e38f must not gain kinetic energy");
        }
    }
}

void testNonPositiveStepMass()
{
    const V normal{0.f, 1.f, 0.f};
    const auto frame = body::ContactFrame::from(normal);
    const double badMasses[] = {
        -1.0,
        0.0,
        std::numeric_limits<double>::quiet_NaN(),
        std::numeric_limits<double>::infinity(),
        -std::numeric_limits<double>::infinity(),
    };

    for (double mass : badMasses)
    {
        V v{3.f, -2.f, 4.f};
        float compression = 0.75f;
        V shear{0.1f, 0.f, -0.2f};
        const double eBefore = energy2(v);
        const V delta = frame.update(normal, v, mass, compression, shear);
        v += delta;
        require(finite(delta) && delta.x == 0.f && delta.y == 0.f && delta.z == 0.f, "invalid stepMass zero delta");
        require(compression == 0.75f && shear.x == 0.1f && shear.z == -0.2f, "invalid stepMass preserves history");
        require(energy2(v) <= eBefore, "invalid stepMass must not gain kinetic energy");
    }
}

void testNormalSlidingRegression()
{
    const V normal{0.f, 1.f, 0.f};
    const auto frame = body::ContactFrame::from(normal);
    V velocity{6.125f, -9.81f / 120.f, 0.f};
    float compression = 0.f;
    V shear{0.f, 0.f, 0.f};
    const double eBefore = energy2(velocity);
    for (int pass = 0; pass < 8; ++pass)
    {
        velocity += frame.update(normal, velocity, 1.0, compression, shear);
    }
    require(finite(velocity) && std::isfinite(compression) && finite(shear), "normal slide finite");
    require(compression > 0.f, "normal slide positive compression");
    require(velocity.x > 0.f && velocity.x < 6.125f, "normal slide friction slows tangential speed");
    require(energy2(velocity) < eBefore, "normal slide dissipates energy");
}

struct Hasher
{
    std::uint64_t state = 1469598103934665603ULL;
    int cases = 0;
    void mixU32(std::uint32_t value)
    {
        state ^= value;
        state *= 1099511628211ULL;
    }
    void record(int rc, const float out[4])
    {
        ++cases;
        mixU32(static_cast<std::uint32_t>(rc));
        for (int i = 0; i < 4; ++i)
        {
            mixU32(std::bit_cast<std::uint32_t>(out[i]));
        }
    }
};

std::vector<float> makeCube(float halfExtent, float ox, float oy, float oz)
{
    std::vector<float> verts;
    verts.reserve(24);
    for (int i = 0; i < 8; ++i)
    {
        verts.push_back(((i & 1) ? halfExtent : -halfExtent) + ox);
        verts.push_back(((i & 2) ? halfExtent : -halfExtent) + oy);
        verts.push_back(((i & 4) ? halfExtent : -halfExtent) + oz);
    }
    return verts;
}

std::vector<float> makeOcta(float radius, float ox, float oy, float oz)
{
    return {
        radius + ox, oy, oz,
        -radius + ox, oy, oz,
        ox, radius + oy, oz,
        ox, -radius + oy, oz,
        ox, oy, radius + oz,
        ox, oy, -radius + oz,
    };
}

std::vector<float> makeSphere6x12(float radius, float ox, float oy, float oz)
{
    constexpr double kPi = 3.14159265358979323846;
    std::vector<float> verts;
    verts.reserve((6 * 12 + 2) * 3);
    verts.push_back(ox);
    verts.push_back(oy + radius);
    verts.push_back(oz);
    verts.push_back(ox);
    verts.push_back(oy - radius);
    verts.push_back(oz);
    for (int ring = 1; ring <= 6; ++ring)
    {
        const double theta = kPi * static_cast<double>(ring) / 7.0;
        const double sinT = std::sin(theta);
        const double cosT = std::cos(theta);
        for (int seg = 0; seg < 12; ++seg)
        {
            const double phi = 2.0 * kPi * static_cast<double>(seg) / 12.0;
            const float x = static_cast<float>(static_cast<double>(radius) * sinT * std::cos(phi));
            const float y = static_cast<float>(static_cast<double>(radius) * cosT);
            const float z = static_cast<float>(static_cast<double>(radius) * sinT * std::sin(phi));
            verts.push_back(x + ox);
            verts.push_back(y + oy);
            verts.push_back(z + oz);
        }
    }
    return verts;
}

void assertValidHit(int rc, const float out[4], float expectedDepth, float relTol)
{
    require(rc == 1);
    for (int i = 0; i < 4; ++i)
    {
        require(std::isfinite(out[i]));
    }
    const float n2 = out[0] * out[0] + out[1] * out[1] + out[2] * out[2];
    require(n2 >= 0.99f && n2 <= 1.01f);
    require(out[3] >= 0.f);
    const float diff = std::abs(out[3] - expectedDepth);
    require(diff <= expectedDepth * relTol + 1e-4f * expectedDepth);
}

void assertSentinelUnchanged(const float out[4])
{
    require(out[0] == 1.25f && out[1] == -2.5f && out[2] == 3.75f && out[3] == 4.5f);
}

void testCubeScale(Hasher &hasher, float scale)
{
    const auto a = makeCube(0.5f * scale, 0.f, 0.f, 0.f);
    const auto bHit = makeCube(0.5f * scale, 0.4f * scale, 0.02f * scale, 0.03f * scale);
    float out[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcHit = kp_convex(a.data(), 8, bHit.data(), 8, out);
    assertValidHit(rcHit, out, 0.6f * scale, 1e-3f);
    require(std::abs(std::abs(out[0]) - 1.f) < 1e-3f);
    hasher.record(rcHit, out);

    const auto bSep = makeCube(0.5f * scale, 1.4f * scale, 0.02f * scale, 0.03f * scale);
    float outSep[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcSep = kp_convex(a.data(), 8, bSep.data(), 8, outSep);
    require(rcSep == 0);
    assertSentinelUnchanged(outSep);
    hasher.record(rcSep, outSep);
}

void testOctaScale(Hasher &hasher, float scale)
{
    const auto a = makeOcta(scale, 0.f, 0.f, 0.f);
    const auto bHit = makeOcta(scale, 0.5f * scale, 0.f, 0.f);
    float out[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcHit = kp_convex(a.data(), 6, bHit.data(), 6, out);
    const float expected = 1.5f * scale / std::sqrt(3.f);
    assertValidHit(rcHit, out, expected, 1e-3f);
    hasher.record(rcHit, out);

    const auto bSep = makeOcta(scale, 2.5f * scale, 0.f, 0.f);
    float outSep[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcSep = kp_convex(a.data(), 6, bSep.data(), 6, outSep);
    require(rcSep == 0);
    assertSentinelUnchanged(outSep);
    hasher.record(rcSep, outSep);
}

void testSphereScale(Hasher &hasher, float scale)
{
    const auto a = makeSphere6x12(scale, 0.f, 0.f, 0.f);
    const auto bHit = makeSphere6x12(scale, 0.5f * scale, 0.05f * scale, 0.03f * scale);
    const int count = static_cast<int>(a.size() / 3);
    float out[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcHit = kp_convex(a.data(), count, bHit.data(), count, out);
    assertValidHit(rcHit, out, 1.45f * scale, 0.08f);
    hasher.record(rcHit, out);

    const auto bSep = makeSphere6x12(scale, 2.5f * scale, 0.f, 0.f);
    float outSep[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcSep = kp_convex(a.data(), count, bSep.data(), count, outSep);
    require(rcSep == 0);
    assertSentinelUnchanged(outSep);
    hasher.record(rcSep, outSep);
}

void testOffsetCentering(Hasher &hasher)
{
    const auto a = makeCube(0.5f, 1e6f, -5e5f, 2e5f);
    const auto b = makeCube(0.5f, 1e6f + 0.375f, -5e5f + 0.0625f, 2e5f + 0.0625f);
    float out[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rc = kp_convex(a.data(), 8, b.data(), 8, out);
    assertValidHit(rc, out, 0.625f, 1e-3f);
    hasher.record(rc, out);
}

void testDegenerateCoplanar(Hasher &hasher)
{
    const std::array<float, 12> flatA = {
        -1.f, -1.f, 0.f, 1.f, -1.f, 0.f, 1.f, 1.f, 0.f, -1.f, 1.f, 0.f,
    };
    const std::array<float, 12> flatB = {
        -0.5f, -0.5f, 0.f, 1.5f, -0.5f, 0.f, 1.5f, 1.5f, 0.f, -0.5f, 1.5f, 0.f,
    };
    float outFlat[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcFlat = kp_convex(flatA.data(), 4, flatB.data(), 4, outFlat);
    require(rcFlat == -2);
    assertSentinelUnchanged(outFlat);
    hasher.record(rcFlat, outFlat);

    const std::array<float, 12> tiltedA = {
        1.f, -1.f, 0.f, 0.f, 1.f, -1.f, -1.f, 0.f, 1.f, 0.5f, 0.5f, -1.f,
    };
    const std::array<float, 12> tiltedB = {
        0.5f, -0.5f, 0.f, 0.f, 0.5f, -0.5f, -0.5f, 0.f, 0.5f, 0.25f, 0.25f, -0.5f,
    };
    float outTilt[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcTilt = kp_convex(tiltedA.data(), 4, tiltedB.data(), 4, outTilt);
    require(rcTilt == -2);
    assertSentinelUnchanged(outTilt);
    hasher.record(rcTilt, outTilt);

    const std::array<float, 12> pointHull = {
        3.f, 4.f, 5.f, 3.f, 4.f, 5.f, 3.f, 4.f, 5.f, 3.f, 4.f, 5.f,
    };
    float outPoint[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcPoint = kp_convex(pointHull.data(), 4, pointHull.data(), 4, outPoint);
    require(rcPoint == -2);
    assertSentinelUnchanged(outPoint);
    hasher.record(rcPoint, outPoint);
}

void testFarSeparationAndInvalid(Hasher &hasher)
{
    const auto aFar = makeCube(0.5f, 0.f, 0.f, 0.f);
    const auto bFar = makeCube(0.5f, 1e20f, 0.f, 0.f);
    float outFar[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcFar = kp_convex(aFar.data(), 8, bFar.data(), 8, outFar);
    require(rcFar == 0);
    assertSentinelUnchanged(outFar);
    hasher.record(rcFar, outFar);

    const auto aHuge = makeCube(1e36f, -1e38f, 0.f, 0.f);
    const auto bHuge = makeCube(1e36f, 1e38f, 0.f, 0.f);
    float outHuge[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcHuge = kp_convex(aHuge.data(), 8, bHuge.data(), 8, outHuge);
    require(rcHuge == 0);
    assertSentinelUnchanged(outHuge);
    hasher.record(rcHuge, outHuge);

    auto nanHull = makeCube(0.5f, 0.f, 0.f, 0.f);
    nanHull[5] = std::numeric_limits<float>::quiet_NaN();
    float outNan[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcNan = kp_convex(nanHull.data(), 8, aFar.data(), 8, outNan);
    require(rcNan == -1);
    assertSentinelUnchanged(outNan);
    hasher.record(rcNan, outNan);

    auto infHull = makeCube(0.5f, 0.f, 0.f, 0.f);
    infHull[2] = std::numeric_limits<float>::infinity();
    float outInf[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcInf = kp_convex(aFar.data(), 8, infHull.data(), 8, outInf);
    require(rcInf == -1);
    assertSentinelUnchanged(outInf);
    hasher.record(rcInf, outInf);
}

void verifyConvexScales()
{
    Hasher hasher;
    testCubeScale(hasher, 1.f);
    testCubeScale(hasher, 1e10f);
    testOctaScale(hasher, 1e9f);
    testOctaScale(hasher, 1e10f);
    testOctaScale(hasher, 1e11f);
    testOctaScale(hasher, 1e12f);
    testSphereScale(hasher, 1e-5f);
    testSphereScale(hasher, 1e5f);
    testSphereScale(hasher, 1e10f);
    testOffsetCentering(hasher);
    testDegenerateCoplanar(hasher);
    testFarSeparationAndInvalid(hasher);
    std::printf("l160_convex_determinism PASS cases=%d hash=%016llx\n",
                hasher.cases, static_cast<unsigned long long>(hasher.state));
}
} // namespace

int main(int argc, char **argv)
{
    if (argc != 1)
    {
        if ((argc != 2 && argc != 4) || std::string_view(argv[1]) != "--matrix")
        {
            std::fprintf(stderr, "Usage: %s [--matrix [AVX2_MODULE SCALAR_MODULE]]\n", argv[0]);
            return 2;
        }
        if (!l160_numeric::check()) return 1;
        if (argc == 4 && !l160_fabric::check(argv)) return 1;
        return 0;
    }
    testDegenerateNormals();
    testNanVelocityAndStateHealing();
    testTeleportVelocityClamp();
    testNonPositiveStepMass();
    testNormalSlidingRegression();
    verifyConvexScales();
    std::cout << "l160_simd_determinism_test: PASS\n";
    return 0;
}
