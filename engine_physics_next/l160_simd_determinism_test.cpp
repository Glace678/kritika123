// 【模块职责】验证 kp_convex 在极端尺度、退化凸包与跨优化级别下的数值不变量与位级确定性。
// 【上游入口与下游输出】直接链接 convex.cpp 调用 kp_convex，向控制台输出通过计数与 FNV-1a 哈希。
// 【线程模型与不变量】单进程顺序夹具；所有命中结果必须满足有限单位法线与非负有限穿透深度。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改 convex.cpp 后分别以 -O0/-O2/-O3/-O3 -mfma 严格浮点编译运行并比对哈希。
#include "kritika_phys_next.h"
#include <array>
#include <bit>
#include <cassert>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <vector>

namespace
{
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
    assert(rc == 1);
    for (int i = 0; i < 4; ++i)
    {
        assert(std::isfinite(out[i]));
    }
    const float n2 = out[0] * out[0] + out[1] * out[1] + out[2] * out[2];
    assert(n2 >= 0.99f && n2 <= 1.01f);
    assert(out[3] >= 0.f);
    const float diff = std::abs(out[3] - expectedDepth);
    assert(diff <= expectedDepth * relTol + 1e-4f * expectedDepth);
}

void assertSentinelUnchanged(const float out[4])
{
    assert(out[0] == 1.25f && out[1] == -2.5f && out[2] == 3.75f && out[3] == 4.5f);
}

void testCubeScale(Hasher &hasher, float scale)
{
    const auto a = makeCube(0.5f * scale, 0.f, 0.f, 0.f);
    const auto bHit = makeCube(0.5f * scale, 0.4f * scale, 0.02f * scale, 0.03f * scale);
    float out[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcHit = kp_convex(a.data(), 8, bHit.data(), 8, out);
    assertValidHit(rcHit, out, 0.6f * scale, 1e-3f);
    assert(std::abs(std::abs(out[0]) - 1.f) < 1e-3f);
    hasher.record(rcHit, out);

    const auto bSep = makeCube(0.5f * scale, 1.4f * scale, 0.02f * scale, 0.03f * scale);
    float outSep[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcSep = kp_convex(a.data(), 8, bSep.data(), 8, outSep);
    assert(rcSep == 0);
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
    assert(rcSep == 0);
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
    assert(rcSep == 0);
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
    assert(rcFlat == -2);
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
    assert(rcTilt == -2);
    assertSentinelUnchanged(outTilt);
    hasher.record(rcTilt, outTilt);

    const std::array<float, 12> pointHull = {
        3.f, 4.f, 5.f, 3.f, 4.f, 5.f, 3.f, 4.f, 5.f, 3.f, 4.f, 5.f,
    };
    float outPoint[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcPoint = kp_convex(pointHull.data(), 4, pointHull.data(), 4, outPoint);
    assert(rcPoint == -2);
    assertSentinelUnchanged(outPoint);
    hasher.record(rcPoint, outPoint);
}

void testFarSeparationAndInvalid(Hasher &hasher)
{
    const auto aFar = makeCube(0.5f, 0.f, 0.f, 0.f);
    const auto bFar = makeCube(0.5f, 1e20f, 0.f, 0.f);
    float outFar[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcFar = kp_convex(aFar.data(), 8, bFar.data(), 8, outFar);
    assert(rcFar == 0);
    assertSentinelUnchanged(outFar);
    hasher.record(rcFar, outFar);

    const auto aHuge = makeCube(1e36f, -1e38f, 0.f, 0.f);
    const auto bHuge = makeCube(1e36f, 1e38f, 0.f, 0.f);
    float outHuge[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcHuge = kp_convex(aHuge.data(), 8, bHuge.data(), 8, outHuge);
    assert(rcHuge == 0);
    assertSentinelUnchanged(outHuge);
    hasher.record(rcHuge, outHuge);

    auto nanHull = makeCube(0.5f, 0.f, 0.f, 0.f);
    nanHull[5] = std::numeric_limits<float>::quiet_NaN();
    float outNan[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcNan = kp_convex(nanHull.data(), 8, aFar.data(), 8, outNan);
    assert(rcNan == -1);
    assertSentinelUnchanged(outNan);
    hasher.record(rcNan, outNan);

    auto infHull = makeCube(0.5f, 0.f, 0.f, 0.f);
    infHull[2] = std::numeric_limits<float>::infinity();
    float outInf[4] = {1.25f, -2.5f, 3.75f, 4.5f};
    const int rcInf = kp_convex(aFar.data(), 8, infHull.data(), 8, outInf);
    assert(rcInf == -1);
    assertSentinelUnchanged(outInf);
    hasher.record(rcInf, outInf);
}
} // namespace

int main()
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
    return 0;
}
